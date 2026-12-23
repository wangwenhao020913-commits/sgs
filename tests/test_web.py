"""M4 接入层的纯函数与机制单测（票 01 起；不 serve_forever、不连网；只有并发一节起线程）。

本文件刻意不住在 ``src/sgs/`` 的测试域里——它测的是 ``tools/sgs_web/``。
``sys.path`` 引导只做一次（见 :func:`_bootstrap`），让 ``sgs`` 与 ``sgs_web`` 都可导入。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from math import comb
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    """把 ``tools/`` 与 ``src/`` 放进 ``sys.path``（幂等）。"""
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.agents import RandomPlayer, TapePlayer  # noqa: E402
from sgs.data import (  # noqa: E402
    GlobalSkill,
    GlobalSkillGrant,
    GlobalSkillSide,
    Identity,
    Kingdom,
    Requirement,
    RuleConfig,
    Scale,
    Suit,
    load_content_pack,
    validate_rule_config,
)
from sgs.data import color_of_suit, enabled_hero_ids, hero_by_id  # noqa: E402
from sgs.engine import Engine, ai_stream, dump_journal  # noqa: E402
from sgs.resolution import Frame, ResolutionStack  # noqa: E402
from sgs.skills import FREE_SPLIT, RUNNING_SKILL_KEY, hero_card_zone_key  # noqa: E402
from sgs.state import (  # noqa: E402
    Action,
    ActivateSkill,
    ArrangeQuery,
    AskPolicy,
    DiscardCards,
    EndPhase,
    FrameKind,
    Pass,
    PeachQuery,
    Phase,
    PlayerPublic,
    PlayPhaseQuery,
    QueryKind,
    RespondQuery,
    RespondMode,
    SelectCards,
    SelectCardsQuery,
    SelectionSpec,
    SelectOption,
    SelectOptionQuery,
    SelectOptionsContext,
    SelectOptionsQuery,
    Slot,
    Step,
    StepPool,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
    project,
)
from sgs.timing import Timing  # noqa: E402
from sgs_web.display import (  # noqa: E402
    CARD_ATTRIBUTES,
    CARD_KINDS,
    SUIT_LABELS,
    card_display,
    global_skill_desc,
    prompt_display,
    suit_labels,
)
from sgs_web.descriptions import (  # noqa: E402
    SKILL_DESCRIPTIONS,
    skill_description,
    trimmed_description,
)
from sgs_web import projection as _projection  # noqa: E402
from sgs.skills.zhengsu import ZHENGSU_DESCRIPTIONS  # noqa: E402

from sgs_web.projection import (  # noqa: E402
    HARVEST_REQUIREMENT,
    build_skills,
    candidate_index,
    harvest_state,
    option_seats,
    pending_payload,
    query_actor_map,
    query_context,
    seat_hero_zones,
    seat_skill_display,
    visible_record,
    visible_snapshot,
)
from sgs_web.replay import list_runs, load_run, replay_journal, save_run  # noqa: E402
from sgs_web.session import Session, StaleAnswer  # noqa: E402
from sgs_web.timeout import fallback_action  # noqa: E402
from support.positions import (  # noqa: E402
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    run_until,
)
from support.scripts import PassPlayer, ran_timing, run_queries  # noqa: E402

TWO_PLAYERS = {"player_count": 2}
"""2 人局：无身份 1v1，跑得快，且足以覆盖"挂起 → 应答 → 续跑"的全部分支。"""


class _FirstChoice:
    """每次都取第一个候选——确定性的脚本参与者（**真正的参与者协议**，不是替身）。"""

    def respond(self, query) -> Action:  # noqa: ANN001 - 与 Participant 协议一致
        return query.legal_actions[0]


def _play_to_end(session: Session) -> int:
    """用 :class:`Session` 的挂起驱动把一局走完，返回应答次数。

    先 ``drive()`` 一次：经 ``GameRegistry.create`` 建的会话停在 L0 边界（票 14 的建局口径），
    人类第一问要驱动一下才出来；已经停在询问上的会话它是零动作。

    **五谷逐目标暂停（票 19）**：一次应答之后可能**没有 pending**（结算里每名目标取牌后都
    让出一次，中间状态交给视图）。真客户端这时再取一次增量，这里再 ``drive()`` 一次。
    """
    session.drive()
    answers = 0
    for _ in range(10_000):
        pending = session.pending
        if pending is None:
            if session.finished:
                return answers
            session.drive()
            continue
        session.submit_answer(pending.legal_actions[0])
        answers += 1
    raise AssertionError("挂起驱动没有把这一局走完（活锁）")


def _settle(registry, session: Session) -> dict:
    """建一局之后**取一次增量**，返回那时那份 ``after < 0`` 的视图（票 14）。

    建局响应止于 ``GAME_START``（L0 边界），人类第一问由下一次取增量驱动出来——真客户端
    走的是同一条路（``advance_clock`` → ``view``）。绝大多数断言要的是"开局已收口"那一份，
    它等价于本票之前建局响应里给的那一份。
    """
    registry.advance_clock(session)
    return registry.view(session, after=-1, logs_after=0)


# ---------------------------------------------------------------------------
# 1. 挂起驱动：可跑完、序号不重复、与"不挂起的一次性跑法"逐字节相同
# ---------------------------------------------------------------------------


def test_the_session_drives_a_whole_game_to_the_end() -> None:
    session = Session(seed=7, ai="random", timeout_seconds=None, **TWO_PLAYERS)

    assert session.pending is not None, "建局后应当立刻停在一个询问上（挂起驱动）"
    assert not session.finished

    answers = _play_to_end(session)

    assert session.finished, "挂起驱动必须能把一局走完"
    assert answers > 0
    assert session.pending is None


def test_no_query_is_ever_emitted_twice_across_suspend_and_resume() -> None:
    """挂起/续跑是**重新进入** ``run``；询问因此不得被重发（否则记录流会漂）。"""
    session = Session(seed=11, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    _play_to_end(session)

    queries = Counter(
        record.query.seq for record in session.records() if getattr(record, "kind", None) == "query"
    )
    duplicated = [seq for seq, count in queries.items() if count > 1]

    assert duplicated == [], f"这些询问序号被发了不止一次：{duplicated}"


@pytest.mark.parametrize("seed", [3, 101, 4096])
def test_the_halt_driven_journal_is_byte_identical_to_a_one_shot_run(seed: int) -> None:
    """M4 的机制判据：**挂起驱动不改变记录流**。

    对照跑法必须与 :class:`Session` **同配置**：AI 座位同样用 ``RandomPlayer``
    （它会消耗 ``ai`` 子流），人类座位用"每次都取第一个候选"的**真参与者**替代替身——
    唯一允许的差异是"人类座位是不是抛跳出信号"，其余一律相同。
    用不消耗随机数的脚本参与者当对照是**假对照**：那样两边连随机序列都不同。
    """
    session = Session(seed=seed, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    _play_to_end(session)
    halt_driven = dump_journal(session.records())

    straight = Engine.new_game(
        seed=seed,
        rule_config=validate_rule_config(TWO_PLAYERS),
        pack=session.pack,
        heroes=session.heroes,
        hero_pool=session.hero_pool,
        # 同一份询问策略（票 05）：缺省"引擎 OFF / 网页 ON"两档不同，不带上它这条对照就
        # 比的是两份不同的配置——而本判据要证的只是"挂起驱动不改变记录流"。
        ask_policy=session.ask_policy,
    )
    straight.run([_FirstChoice(), RandomPlayer(ai_stream(seed, 1))])

    assert halt_driven == dump_journal(straight.records)


def test_the_halt_driven_journal_replays_through_the_tape_player() -> None:
    """挂起驱动的产出必须仍是**合法回放输入**（``tape_from_journal`` + ``TapePlayer``）。"""
    from sgs.agents import tape_from_journal

    session = Session(seed=101, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    _play_to_end(session)
    seed, tape = tape_from_journal(session.records())

    replay = Engine.new_game(
        seed=seed,
        rule_config=session.rule_config,
        pack=session.pack,
        heroes=session.heroes,
        hero_pool=session.hero_pool,
        # 录像里的询问序列是**会话策略 ON** 下产出的（票 05）：回放引擎要同一份策略，
        # 否则它会问出录像里没有的空询问，磁带对不上。
        ask_policy=session.ask_policy,
    )
    replay.run([TapePlayer(tape)] * session.rule_config.player_count)

    assert dump_journal(replay.records) == dump_journal(session.records())


# ---------------------------------------------------------------------------
# 2. 过期应答：不写记录、不改状态（地图 D15）
# ---------------------------------------------------------------------------


def test_a_stale_answer_is_refused_without_touching_the_journal() -> None:
    session = Session(seed=5, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    pending = session.pending
    assert pending is not None
    before = dump_journal(session.records())

    stale = pending.legal_actions[0]
    session.submit_answer(stale)  # 先正常答一次，让那个 seq 过期
    after_first = dump_journal(session.records())
    assert after_first != before

    with pytest.raises(StaleAnswer):
        session.submit_answer(stale)  # 再把同一个应答重放一次

    assert dump_journal(session.records()) == after_first, "过期应答不得写记录、不得改状态"


def test_answering_when_nothing_is_pending_is_refused() -> None:
    session = Session(seed=13, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    stale = session.pending.legal_actions[0]  # type: ignore[union-attr]
    _play_to_end(session)

    with pytest.raises(StaleAnswer):
        session.submit_answer(stale)


# ---------------------------------------------------------------------------
# 3. 会话的只读面：游标、逐座位武将、侧车日志
# ---------------------------------------------------------------------------


def test_the_cursor_advances_to_the_last_sequence_number() -> None:
    session = Session(seed=17, ai="random", timeout_seconds=None, **TWO_PLAYERS)

    assert session.next_cursor(-1) >= 1
    assert session.records_after(-1)[0].kind == "header"

    cursor = session.records()[-1].seq
    assert session.records_after(cursor) == ()
    assert session.next_cursor(0) == cursor


def test_hero_assignments_are_read_from_the_engine_state() -> None:
    """武将不在记录流里（不是牌、没有 delta），故侧车数据的真源只能是引擎状态。"""
    session = Session(
        seed=23, ai="random", timeout_seconds=None, hero_pool=None, **TWO_PLAYERS
    )

    assert session.hero_assignments == (None,) * 2, "hero_pool=None 是无武将模式"


def test_a_session_can_take_a_ready_made_pve_rule_config() -> None:
    """M7 票 19：``Session(rule_config=)`` 接管一份**现成的** PvE 配置（含座位表）。

    「重打该场」要求同 ``PveConfig`` + 同 ``battle_seed`` 起同一局；``player_count`` 现算
    配置那条路给不出座位表（票 04 §8.1），故会话层要有这条入口。座位表与武将发放入口互斥
    （引擎同一判据），``player_count`` 被忽略。
    """
    from sgs.data import (
        Identity,
        Mode,
        PveConfig,
        PveSeat,
        PveVictory,
        PveVictoryKind,
    )
    from sgs_web.session import Session as WebSession

    pve = PveConfig(
        identities=(Identity.ALLY, Identity.ENEMY),
        principal=0,
        victory=PveVictory(kind=PveVictoryKind.ROUT),
        seats=(
            PveSeat(hero="jie_liubei", name="刘备", hp=4, hp_max=4),
            PveSeat(hero=None, name="黄巾力士", hp=3, hp_max=3),
        ),
    )
    rule = RuleConfig(player_count=2, mode=Mode.PVE, pve=pve)
    session = WebSession(seed=4242, rule_config=rule, timeout_seconds=None)

    assert session.rule_config is rule
    assert session.rule_config.mode is Mode.PVE
    assert session.rule_config.player_count == 2
    assert session.human_seat == 0
    assert session.hero_assignments == ("jie_liubei", None), "座位表定死谁坐哪"
    assert session.heroes == () and session.hero_pool is None, "没有武将发放"
    header = session.records()[0]
    assert header.rule_config.pve == pve, "整份 PvE 配置进 header（同一场可自证）"

    same = WebSession(seed=4242, rule_config=rule, player_count=8, timeout_seconds=None)
    assert same.rule_config.player_count == 2, "player_count 不参与现算配置"

    with pytest.raises(ValueError, match="互斥|座位表"):
        WebSession(
            seed=4242, rule_config=rule, my_hero="nengren", timeout_seconds=None
        )


def _pve_battle_rule_config():
    """一份 2v3 的剧本战斗配置（主角 + 1 名 AI 队友 vs 3 名模板敌人）。"""
    from sgs.data import (
        Identity,
        Mode,
        PveConfig,
        PveSeat,
        PveVictory,
        PveVictoryKind,
        SkillGrant,
    )

    pve = PveConfig(
        identities=(
            Identity.ALLY,
            Identity.ALLY,
            Identity.ENEMY,
            Identity.ENEMY,
            Identity.ENEMY,
        ),
        principal=0,
        protected_ally=1,
        victory=PveVictory(kind=PveVictoryKind.ROUT),
        seats=(
            PveSeat(hero="jie_liubei", hp=4, hp_max=4),
            PveSeat(hero=None, name="义勇弓手", hp=3, hp_max=3),
            PveSeat(hero=None, name="黄巾力士", hp=3, hp_max=3),
            PveSeat(
                hero=None,
                name="黄巾力士",
                hp=3,
                hp_max=3,
                hp_max_bonus=1,
                draw_bonus=1,
                slash_damage_bonus=2,
            ),
            PveSeat(
                hero=None,
                name="黄巾渠帅",
                hp=4,
                hp_max=4,
                hp_max_bonus=2,
                draw_bonus=0,
                slash_damage_bonus=1,
            ),
        ),
        grants=(
            SkillGrant(seat=0, kind="skill", id="hero.liubei.rende"),
            SkillGrant(seat=0, kind="relic", id="equip.crossbow"),
            SkillGrant(seat=0, kind="relic", id="relic.extra_draw"),
            SkillGrant(seat=1, kind="skill", id="hero.guanyu.wusheng"),
        ),
    )
    return RuleConfig(player_count=5, mode=Mode.PVE, pve=pve)


def test_a_pve_battle_payload_carries_the_three_displays_and_the_relic_list() -> None:
    """M7 票 23：剧本战斗就是现有身份局牌桌，**载荷**里多三处显示 + 一条只读遗物列表。

    三处显示都是展示层的**派生字段**（不进记录流、不是 delta、AI 读点不加行）：

    - 友 / 敌：``side`` + ``side_label``（PvE 开局身份即公开，票 01 §3）；
    - 敌人模板名：``template_name``——合成武将没有武将牌，名字只有 ``PveSeat.name``；
      ``hero_name`` 仍留空（"这张座位上没有武将牌"是引擎事实，界面按模板名兜底）；
    - 全局副本技能标签：``global_skill`` = 来源（``GLOBAL`` / 副本全局技能）+ ``side``
      （对谁生效）+ 三档**物化**数值（``hp_max`` / ``draw`` / ``slash``）。

    遗物列表住快照顶层的只读 ``relics``（本票唯一的投影增量）。

    **不泄露**（A2，PvE 也要守）：对手只给 ``hand_count``、牌堆只给 ``deck_count``。
    """
    session = Session(
        seed=0x5EED, rule_config=_pve_battle_rule_config(), timeout_seconds=None
    )
    snapshot = visible_snapshot(session)
    players = snapshot["players"]

    # 友 / 敌标签：主角与队友是「友」，三名模板敌人是「敌」。
    assert [(player["side"], player["side_label"]) for player in players] == [
        ("ally", "友"),
        ("ally", "友"),
        ("enemy", "敌"),
        ("enemy", "敌"),
        ("enemy", "敌"),
    ]

    # 模板名：合成武将没有武将牌（`hero_name` 留空），界面读 `template_name`。
    assert players[0]["hero_name"] == "界刘备", "主角读自己的武将名"
    assert players[0]["template_name"] is None, "有武将牌的座位没有模板名"
    assert [player["hero_name"] for player in players[1:]] == [None] * 4, (
        "合成武将没有武将牌：hero_name 不许被模板名顶替（那是引擎事实）"
    )
    assert [player["template_name"] for player in players] == [
        None,
        "义勇弓手",
        "黄巾力士",
        "黄巾力士",
        "黄巾渠帅",
    ], "敌人显示模板名，主角与队友显示自己的名字"

    # 全局副本技能标签：来源 + 生效侧 + 三档物化数值（没有加成的座位不带标签）。
    assert players[0]["global_skill"] is None, "没有三档加成的座位不挂标签"
    assert players[2]["global_skill"] is None
    tags = {player["seat"]: player["global_skill"] for player in players}
    assert tags[3] == {
        "source": "global",
        "source_label": "副本全局技能",
        "side": "enemy",
        "side_label": "敌",
        "scale": {"hp_max": 1, "draw": 1, "slash": 2},
    }
    assert tags[4]["scale"] == {"hp_max": 2, "draw": 0, "slash": 1}
    assert tags[4]["side_label"] == "敌"

    # 遗物列表：只读显示行，名字走既有的技能 / 牌名反查（查不到原样印 id）。
    # 票 34：`relic.*` 不在武将表 / 牌名里，名字由 `CATALOG` 那条定义的显示文本兜底
    # ⇒ 载荷里是中文，不是 `relic.extra_draw` 这串 id。
    assert snapshot["relics"] == [
        {"id": "equip.crossbow", "name": "诸葛连弩"},
        # M8 票 07 / 13：`relic.*` 的显示名走 `display.non_hero_skill_name` 的短名
        # （那句 requirement 文案仍住在 `descriptions.json` 的描述全文里）。
        {"id": "relic.extra_draw", "name": "太平要术"},
    ]

    # 不泄露：除了自己的手牌，载荷里没有任何隐藏牌面；牌堆只有张数。
    state = session.engine.state
    other_hand_ids = {
        card_id
        for player in state.players
        if player.seat != session.human_seat
        for card_id in player.hand
    }
    visible_ids = {
        card["card_id"]
        for card in (
            snapshot["self_hand"]
            + snapshot["discard"]
            + snapshot["processing"]
            + [card for player in players for card in player["equip"] + player["judge"]]
        )
    }
    assert visible_ids <= set(state.player(session.human_seat).hand)
    assert not (visible_ids & other_hand_ids), "PvE 也不许把对手手牌的牌面放进载荷"
    assert all(
        isinstance(player["hand_count"], int) and "hand" not in player
        for player in players
    ), "对手只有手牌**张数**"
    assert isinstance(snapshot["deck_count"], int) and "deck" not in snapshot, (
        "牌堆只有数量、没有顺序"
    )


def test_an_identity_game_payload_has_no_pve_display_fields() -> None:
    """数据决定显示：身份局没有 ``pve`` 段 ⇒ 三处显示字段全为空、遗物列表为空表。

    同一份派生不在前端写"是不是剧本局"的分支——载荷里有就有、没有就没有。
    """
    session = Session(seed=17, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    snapshot = visible_snapshot(session)

    assert all(player["side"] is None and player["side_label"] is None for player in snapshot["players"])
    assert all(player["template_name"] is None for player in snapshot["players"])
    assert all(player["global_skill"] is None for player in snapshot["players"])
    assert snapshot["relics"] == []


def test_the_catalog_fallback_names_relics_and_npcs_but_not_unknown_ids() -> None:
    """票 34 + M8 票 07/13：非武将技能的显示名——遗物短名优先，再退回 ``CATALOG`` 的文案。

    遗物（6 条）有**显示短名**（``display.non_hero_skill_name``，``descriptions.json`` 的
    ``skill_names`` 段）；NPC 技能没有短名，按 ``CATALOG`` 那条定义的 ``requirement`` 显示文本
    兜底（``SkillDef`` 的形状冻结、没有独立 ``name``）。兜底**不认前缀**：判据只是 "这个 id
    在不在 ``CATALOG`` 里"，故将来的第五种来源（标记 / 副本全局 / …）也走同一条。

    未知 id 仍返回 ``None``——既有 fail-soft 不变（调用方原样印 id，不编名字）。
    """
    from sgs_web.projection import _skill_display_name

    session = Session(
        seed=0x5EED, rule_config=_pve_battle_rule_config(), timeout_seconds=None
    )
    state = session.engine.state

    assert _skill_display_name(state, "relic.extra_draw") == "太平要术", (
        "遗物 id 要给中文显示名（票 07 的短名表），不是 `relic.extra_draw` 这串 id"
    )
    assert _skill_display_name(state, "npc.swift") == "锁定技：你与其他角色的距离 -1", (
        "NPC 没有短名 ⇒ 走 CATALOG 的 requirement 兜底（判据仍是「在不在 CATALOG 里」）"
    )
    # 合成键（冒号拼接）沿用既有读法：拿冒号前那段去查。
    assert _skill_display_name(state, "relic.extra_start_hand:drawn") == "义字旗", (
        "合成键只看冒号前那段：遗物短名（票 07）先于 CATALOG 的 requirement 兜底"
    )
    # 未知 id / 不在 CATALOG 里的假前缀 ⇒ None（不是 id 原文、也不是空串）。
    assert _skill_display_name(state, "relic.no_such_relic") is None
    assert _skill_display_name(state, "npc.no_such_npc") is None


def test_the_hero_pool_is_dealt_from_the_enabled_pool_by_default() -> None:
    session = Session(
        seed=29, ai="random", timeout_seconds=None, player_count=5, hero_pool=()
    )

    assigned = session.hero_assignments
    assert all(hero is not None for hero in assigned), "hero_pool=() 应当从启用池发放武将"
    assert len(set(assigned)) == len(assigned), "发放不重复"


# ---------------------------------------------------------------------------
# 6b. 开局点将（票 19）：建局参数 ``my_hero`` + 点将列表只读面
# ---------------------------------------------------------------------------


def test_a_picked_hero_lands_on_the_human_seat_and_nowhere_else() -> None:
    """建局参数 ``my_hero`` = "我要的武将"；其余 AI 不得再拿到他/她。"""
    session = Session(
        seed=37,
        ai="random",
        timeout_seconds=None,
        player_count=5,
        my_hero="liubei",
    )

    assigned = session.hero_assignments
    assert assigned[session.human_seat] == "liubei"
    assert "liubei" not in assigned[1:], "本局其它座位不得选我已点的武将"
    assert len(set(assigned)) == len(assigned), "其余座位仍是无放回随机"


def test_the_pick_follows_the_human_seat_not_the_literal_seat_zero() -> None:
    """人类座位可选（开局页的「我的座位」）⇒ 点将必须落在**他那张椅子**上。"""
    session = Session(
        seed=37, ai="random", timeout_seconds=None, player_count=5, human_seat=3, my_hero="guanyu"
    )

    assert session.hero_assignments[3] == "guanyu"
    assert "guanyu" not in session.hero_assignments[:3] + session.hero_assignments[4:]


def test_no_pick_reproduces_the_pre_ticket_random_session() -> None:
    """开关关着 ⇒ 逐字节就是引入点将之前那条纯随机路径（默认参数不动行为）。"""
    plain = Session(seed=41, ai="random", timeout_seconds=None, player_count=5)
    explicit_none = Session(
        seed=41, ai="random", timeout_seconds=None, player_count=5, my_hero=None
    )

    assert plain.hero_assignments == explicit_none.hero_assignments
    assert len(set(plain.hero_assignments)) == 5, "关着仍是随机发放，不是不发"


def test_an_unknown_pick_is_refused_at_session_construction() -> None:
    """未知 id ⇒ fail-closed 报错，不静默退回随机。"""
    with pytest.raises(ValueError) as caught:
        Session(seed=43, ai="random", timeout_seconds=None, player_count=5, my_hero="nobody")

    assert "nobody" in str(caught.value)


def test_the_registry_passes_the_pick_through_from_the_request_body() -> None:
    """打 ``GameRegistry.create`` 这一缝：**接线断了**要比"引擎报错"先被看见。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {
            "player_count": 5,
            "ai": "random",
            "seed": 20261012,
            "timeout_seconds": None,
            "my_hero": "diaochan",
        }
    )
    payload = registry.view(session, after=-1, logs_after=0)

    assert payload["heroes"][0] == "diaochan"
    assert "diaochan" not in payload["heroes"][1:]


# ---------------------------------------------------------------------------
# 6b-2. 禁将（M6 票 13 落到会话配置）：版本粒度、只作用于随机配将、冻结在开局
# ---------------------------------------------------------------------------


def test_the_registry_passes_the_ban_set_through_from_the_request_body() -> None:
    """打 ``GameRegistry.create`` 这一缝：建局请求里的禁将真的进了配将。

    禁将 18 个真名的全部版本、只留 8 个真名 ⇒ 8 个座位**只能**落在那 8 个真名上。
    这比"某个被禁版本没出现"强一层：它证明整个真名池都按禁将集合缩过。
    """
    from sgs.data import hero_by_id
    from sgs_web.serve import GameRegistry, hero_catalog

    catalog = hero_catalog()
    keep = catalog[:8]
    ban = [version["id"] for group in catalog[8:] for version in group["versions"]]
    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {
            "player_count": 8,
            "ai": "random",
            "seed": 20261012,
            "timeout_seconds": None,
            "banned_heroes": ban,
        }
    )
    payload = registry.view(session, after=-1, logs_after=0)

    dealt = {hero_by_id(hero_id).true_name for hero_id in payload["heroes"]}
    assert dealt == {group["true_name"] for group in keep}


def test_a_manual_pick_ignores_the_ban_set() -> None:
    """手选无视禁将（spec D5）：点名的版本即使两版都被禁也照发，但真名先占。"""
    from sgs.data import hero_by_id
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {
            "player_count": 5,
            "ai": "random",
            "seed": 20261012,
            "timeout_seconds": None,
            "my_hero": "jie_guanyu",
            "banned_heroes": ["guanyu", "jie_guanyu"],
        }
    )
    payload = registry.view(session, after=-1, logs_after=0)

    assert payload["heroes"][0] == "jie_guanyu", "手选不受禁将影响"
    others = [hero_by_id(hero_id).true_name for hero_id in payload["heroes"][1:]]
    assert "关羽" not in others, "手选先占真名：其余座位不会再拿到关羽的任何版本"


def test_a_ban_set_that_leaves_fewer_true_names_than_seats_is_refused() -> None:
    """真名池 < 座位数 ⇒ 引擎侧 fail-closed（400 + 可读原因），且**不创建会话**。"""
    from sgs_web.serve import GameRegistry, hero_catalog

    catalog = hero_catalog()
    # 8 个座位只留 7 个可用真名：第 8 个真名起全部版本都禁掉。
    ban = [version["id"] for group in catalog[7:] for version in group["versions"]]
    body = {
        "player_count": 8,
        "ai": "random",
        "seed": 20261012,
        "timeout_seconds": None,
        "banned_heroes": ban,
    }
    registry = GameRegistry(runs_dir="/tmp/unused")
    with pytest.raises(ValueError) as caught:
        registry.create(body)
    assert "真名池不足" in str(caught.value), str(caught.value)
    assert registry.sessions == {}, "拒绝路径不得留下半局会话"

    status, payload = _post_with_the_real_handler(registry, "/api/sessions", body)
    assert status == 400
    assert "真名池不足" in payload["error"], payload
    assert registry.sessions == {}


def test_an_unknown_banned_hero_is_a_400_and_creates_no_session() -> None:
    """未知禁将 id 不静默忽略：400 + 带 id 的原因，注册表干净。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    status, body = _post_with_the_real_handler(
        registry,
        "/api/sessions",
        {
            "player_count": 2,
            "ai": "random",
            "seed": 5,
            "timeout_seconds": None,
            "banned_heroes": ["nobody"],
        },
    )

    assert status == 400
    assert "nobody" in body["error"]
    assert registry.sessions == {}


def test_the_ban_set_never_enters_the_record_stream() -> None:
    """禁将是会话配置（与 ``hero_assignments`` 同纪律）：不进记录流、不动一个字节。

    取一个**不影响发将**的禁将（禁的是没抽到的真名的一个界版，同真名的标准版仍可用），
    于是"加不加这条禁将"只改配置、不改局面：记录流必须逐字节相同。
    """
    from sgs.data import hero_by_id
    from sgs_web.serve import hero_catalog

    plain = Session(seed=23, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    dealt_names = {hero_by_id(hero_id).true_name for hero_id in plain.hero_assignments}
    ban = next(
        version["id"]
        for group in hero_catalog()
        if group["true_name"] not in dealt_names
        for version in group["versions"][1:]
    )
    configured = Session(
        seed=23, ai="random", timeout_seconds=None, banned_heroes=(ban,), **TWO_PLAYERS
    )

    assert configured.hero_assignments == plain.hero_assignments
    assert dump_journal(configured.records()) == dump_journal(plain.records())


# ---------------------------------------------------------------------------
# 6b-3. 显式阵容（tape-lineup 票 01）：建局字段 ``heroes`` 按座位序钉死整局阵容
#       （这里用小局：4 席验正面对照、2 席验拒绝路径；8 席那份在 web_client 的 tape 里）
# ---------------------------------------------------------------------------


def test_the_session_api_pins_an_explicit_lineup() -> None:
    """带 ``heroes`` ⇒ 200 且响应的 ``heroes`` 与请求**逐位相同**（没走随机池）。

    「逐位相同」是这条判据的全部：引擎的随机发放只保证不重复，不保证座位序；
    只有真的按显式请求落地，响应才会与请求列表一字不差。
    """
    from sgs_web.serve import GameRegistry

    lineup = ["guanyu", "zhangfei", "zhaoyun", "machao"]
    registry = GameRegistry(runs_dir="/tmp/unused")
    status, body = _post_with_the_real_handler(
        registry,
        "/api/sessions",
        {
            "player_count": 4,
            "ai": "random",
            "seed": 20261103,
            "timeout_seconds": None,
            "heroes": lineup,
        },
    )

    assert status == 200, body
    assert body["heroes"] == lineup


@pytest.mark.parametrize(
    ("label", "heroes", "needle"),
    [
        # 前两档钉**接入层自己的形状校验**：删掉 `_parse_hero_lineup` 后，`"guanyu"`
        # 会被展开成 6 个单字符 id、`""` 会被引擎当作未知 id —— 不再产出这两句文案。
        ("不是数组", "guanyu", "必须是武将 id 的数组"),
        ("含空串", ["guanyu", ""], "非空字符串"),
        # 长度也由接入层先报（文案与引擎的"显式指定的武将数…"不同）。
        ("长度不符", ["guanyu", "zhangfei", "zhaoyun"], "显式阵容的武将数"),
        # 后两档落引擎的 fail-closed（接入层不另抄真名表）。
        ("含未知 id", ["guanyu", "nobody"], "nobody"),
        ("真名重复", ["guanyu", "jie_guanyu"], "真名"),
    ],
)
def test_the_session_api_rejects_a_bad_lineup(
    label: str, heroes: object, needle: str
) -> None:
    """非法阵容 ⇒ 400（原因可读），且注册表里**没有**留下半局会话（先加载后登记）。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    status, body = _post_with_the_real_handler(
        registry,
        "/api/sessions",
        {
            "player_count": 2,
            "ai": "random",
            "seed": 20261103,
            "timeout_seconds": None,
            "heroes": heroes,
        },
    )

    assert status == 400, f"{label}：{body}"
    assert needle in body["error"], f"{label}：{body['error']}"
    assert registry.sessions == {}, f"{label}：拒绝路径不得留下半局会话"


def test_the_hero_catalog_lists_exactly_the_enabled_pool() -> None:
    """开局页将池（M6 票 13）：标准 + 界版的**启用版本并集**，按**真名**分组。

    函数名保留票 19 的旧名字（`06` §5「程序化约定与偏离一手」的账本引用了它，文档归
    票 21 写回）；判据已按票 13 的分组语义加严：目录的**版本集合**仍恰是启用池（与发放段
    同源，不各抄名单），而渲染面改为一层真名分组 + 组内 1–2 个版本。

    分组的唯一键是数据里的 ``true_name``（不是从显示名剥前缀）：同一真名的标准 / 界两版
    落在同一行，正是界面要自解释的"同一真名一局只出一个"。组的顺序 = 真名在启用池里首次
    出现的顺序；组内版本 = 数据文件顺序（标准在前、界版在后）。
    """
    from sgs.data import enabled_hero_ids, hero_by_id
    from sgs_web.serve import hero_catalog

    catalog = hero_catalog()

    flat = [version for group in catalog for version in group["versions"]]
    assert {version["id"] for version in flat} == set(enabled_hero_ids()), (
        "将池的版本集合必须与发放用的启用池同源（标准 + 界版并集）"
    )
    # 组的顺序 = 真名在启用池里**首次出现**的顺序（标准表在前、界版包在后）；
    # 分组本身会重排平铺清单（界版跟在它同真名的标准版后面），故只钉集合与行序。
    first_seen: list[str] = []
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        assert hero is not None
        if hero.true_name not in first_seen:
            first_seen.append(hero.true_name)
    assert [group["true_name"] for group in catalog] == first_seen
    # yijiang-2014 票 03：一将成名-2014 加顾雍（真名「顾雍」已在池里）⇒ 96 → 97 / 64 不变。
    # yijiang-2014-round2 票 01（W3）：界一将成名-2014·移动版加界沮授移动版（真名「沮授」
    # 已在池里）⇒ 97 → 98 / 64 不变。
    # sp5-pangtong-liuqi 票 01 / 02：SP庞统（真名已在池）+ 刘琦（新真名）⇒ 102 / 67；
    # shan-baozuoci 票 04：山包·左慈（新真名）⇒ 103 / 68。
    # shiji-zhi 票 01：神郭嘉（新真名）⇒ 104 / 69；
    # shiji-zhi-luotong-chenzhen 票 02：陈震（新真名）⇒ 105 / 70；
    # shiji-zhi-luotong-chenzhen 票 01：骆统（新真名）⇒ 106 / 71。
    # bingshi-jie 票 01：兵势篇-节包·势赵云（真名「赵云」已在池里：与标准 / 界赵云同真名，
    # 一局只出一个）⇒ 版本 111 → 112、真名分组 75 **不变**。
    # zhugejin-sp-mou 票 01：SP武将组1·诸葛瑾（新真名「诸葛瑾」）⇒ 136 → 137 / 93 → 94。
    # bingshi-shi-zhonghui 票 12：势包·势钟会（真名「钟会」已在池）⇒ 141 → 142 / 95 不变。
    # xing-ganning 票 03：将星独具武将组2·星甘宁（真名「甘宁」已在池）⇒ 142 → 143 / 95 不变。
    # shanbao-jiangwei 票 01：神话再临-山包·姜维（新真名「姜维」）⇒ 147 → 148 / 97 → 98。
    # mou-gong-neng-zhangliao-guanyu 票 04：谋攻篇-能包·谋关羽（真名「关羽」已在池）⇒ 150 → 151 / 98 不变。
    # shan-shenzhaoyun 票 08a：神话再临-山包·神赵云（新真名「神赵云」）⇒ 154 → 155 / 100 → 101。
    # sp10-zhangyi 票 01：SP武将组10·张翼（新真名「张翼」）⇒ 160 → 161 / 104 → 105。
    # jie-huo-dianwei 票 02：界火包·界典韦移动版（真名「典韦」已在池）⇒ 165 → 166 / 109 不变。
    # sp8-luzhi 票 01：SP武将组8·鲁芝（新真名「鲁芝」）⇒ 166 → 167 / 109 → 110。
    # jie-huo-pangde 票 01：界火包·界庞德移动版（真名「庞德」已在池）⇒ 167 → 168 / 110 不变。
    # jie-shan-batch 票 01：界蔡文姬（真名「蔡文姬」已在池）⇒ 175 → 176 / 111 不变；
    # 票 02：界邓艾（真名「邓艾」已在池）⇒ 176 → 177 / 111 不变；
    # 票 03：界姜维（真名「姜维」已在池）⇒ 177 → 178 / 111 不变；
    # 票 04：界左慈（真名「左慈」已在池）⇒ 178 → 179 / 111 不变。
    # bingshi-qi-dengai 票 01：兵势篇-奇包·势邓艾（真名「邓艾」已在池：与标准 / 界邓艾
    # 同真名，一局只出一个）⇒ 版本 181 → 182、真名分组 112 **不变**。
    assert len(flat) == 185 and len(catalog) == 115, (
        "M6 票 18 后 54 个版本 / 29 个真名；移动版界曹仁 ⇒ 55 / 30；票 03 加风包黄忠 ⇒ 56 / 31；"
        "票 08 加神关羽移动版 ⇒ 57 / 32；票 01 加神吕蒙移动版 ⇒ 58 / 33；票 01（自制包）"
        "加韬·刘备自制版 ⇒ 59 / 33（真名刘备已在池里 ⇒ 真名数不变）；"
        "feng-weiyan 票 01 加风包魏延 ⇒ 60 / 34（新真名「魏延」⇒ 真名数 +1）；"
        "feng-yuji 票 01 加风包移动版于吉 ⇒ 62 / 36（新真名「于吉」⇒ 真名数 +1）；"
        "feng-zhangjiao 票 01 加张角移动版 ⇒ 63 / 37（新真名「张角」⇒ 真名数 +1）；"
        "huo-dianwei-mobile 票 01 加火包移动版典韦 ⇒ 64 / 38（新真名「典韦」⇒ 真名数 +1）；"
        "huo-mobile-batch 票 01 加火包移动版庞德 ⇒ 65 / 39（新真名「庞德」⇒ 真名数 +1）；"
        "huo-mobile-batch 票 02 加火包移动版庞统 ⇒ 66 / 40（新真名「庞统」⇒ 真名数 +1）；"
        "huo-mobile-batch 票 03 加火包移动版袁绍 ⇒ 67 / 41（新真名「袁绍」⇒ 真名数 +1）；"
        "huo-shenzhouyu-mobile 票 01 加火包移动版神周瑜 ⇒ 68 / 42（新真名「神周瑜」⇒ 真名数 +1）；"
        "wuming 票 01 加无名自制版 ⇒ 69 / 43（新真名「无名」⇒ 真名数 +1）；"
        "huo-shenzhugeliang 票 01 加火包 OL 神诸葛亮 ⇒ 70 / 44（新真名「神诸葛亮」⇒ 真名数 +1）；"
        "huo-taishici-xunyu 票 01 加火包移动版太史慈标准版 ⇒ 71 / 45（新真名「太史慈」⇒ 真名数 +1）；"
        "huo-taishici-xunyu 票 02 加火包移动版荀彧标准版 ⇒ 72 / 46（新真名「荀彧」⇒ 真名数 +1）；"
        "tao-caocao 票 01 加自制包韬·曹操自制版 ⇒ 76 / 49（真名曹操已在池里 ⇒ 真名数不变）；"
        "jie-feng-batch / lei-batch 的界黄忠移动版·界魏延移动版 / 雷包三将 ⇒ 78 / 49；"
        "huo-wolong-yanliang 票 01 加火包 OL 卧龙诸葛 ⇒ 79 / 50（新真名「卧龙诸葛」+1）；"
        "票 02 加火包 OL 颜良文丑 ⇒ 80 / 51（新真名「颜良文丑」+1）；"
        "lin-batch 票 01 加林包移动版神曹操 ⇒ 84 / 55（新真名「神曹操」+1）；"
        "lin-batch 票 02 加林包移动版孙坚 ⇒ 85 / 56（新真名「孙坚」+1）；"
        "lin-batch 票 03 加林包移动版徐晃 ⇒ 86 / 57（新真名「徐晃」+1）"
        "；lin-batch2 票 01 加林包移动版曹丕 ⇒ 87 / 58（新真名「曹丕」+1）"
        "；lin-batch2 票 02 加林包移动版董卓 ⇒ 88 / 59（新真名「董卓」+1）"
        "；lin-batch2 票 03 加林包移动版贾诩 ⇒ 89 / 60（新真名「贾诩」+1）"
    )
    for group in catalog:
        true_name = group["true_name"]
        assert true_name, "每个真名都要能给人看（名称非空）"
        # 行内版本格 = 该真名的启用版本数。刘备是第一个**三版**真名（标准 + 界 + 韬·刘备
        # 自制版），故这里只钉"至少一格"，不写死 1–2。
        assert 1 <= len(group["versions"]), "一行一个真名、行内至少一个版本格"
        for version in group["versions"]:
            hero = hero_by_id(version["id"])
            assert hero is not None and hero.true_name == true_name
            assert version["name"] == hero.name and version["version"] == hero.version

    by_name = {group["true_name"]: group["versions"] for group in catalog}
    # mou-gong-neng-zhangliao-guanyu 票 04：谋关羽（真名「关羽」已在池）⇒ 四版真名。
    # mo-guanyu 票 01：魔·关羽（自制包，真名「关羽」已在池）⇒ 五版真名；数据文件顺序
    # ＝自制包（homebrew 表）在谋攻篇之前，故 mo_guanyu 落在 mou_guanyu 之前。
    assert [version["id"] for version in by_name["关羽"]] == [
        "guanyu",
        "jie_guanyu",
        "feng_guanyu",
        "mo_guanyu",
        "mou_guanyu",
    ], (
        "标准版在前、界版在后、自制包最后、谋攻篇殿后（数据文件顺序）；"
        "feng-guanyu 票 01 起关羽是三版真名，谋关羽票 04 起四版，魔·关羽票 01 起五版"
    )
    assert len(by_name["徐庶"]) == 1, "只有界版的真名也自成一行"


def test_the_hero_catalog_versions_carry_their_display_fields(tmp_path: Path) -> None:
    """ui-one-screen 票 01（spec §5 A9 / §8 R1）：``GET /api/heroes`` 的每个 version 带展示面。

    判据是**独立真源**：势力 / 体力 / 显示名逐项对数据表（``hero_by_id``），技能名对
    ``hero_skill_names`` 的**解析后**映射——``hero.jie_guanyu.wusheng`` 反查到的必须是
    「武圣」，不是行键。分组形状（真名 + versions）保持不变；字段集就是票面那七个，
    不加第三个展示字段。

    skill-detail-ux 票 02：技能条目多一格 ``description_segments``（服务端分段，给开局页
    按术语渲染），可升级技能多 ``level_max``，有覆盖层逐级文案时多 ``levels``——其余键集
    不变。注册表用**临时 state_dir**（覆盖层读路径跟着它，不碰仓根真的 ``state/``）。
    """
    from sgs.data import hero_by_id, hero_skill_names
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused", state_dir=tmp_path / "state")
    status, payload = _get_with_the_real_handler(registry, "/api/heroes")
    assert status == 200, payload
    catalog = payload["heroes"]

    versions = [version for group in catalog for version in group["versions"]]
    assert versions, "将池不能是空的（这条测试要逐版本对数据表）"
    for group in catalog:
        assert set(group) == {"true_name", "versions"}, "分组形状不变（真名 + 版本格）"
        assert group["versions"], "一行一个真名、行内至少一个版本格"
    for version in versions:
        assert set(version) == {
            "id",
            "name",
            "version",
            "kingdom",
            "hp_max",
            "hp",
            "skills",
        }, "版本格的字段集就是票面那七个（不加第三个展示字段）"
        hero = hero_by_id(version["id"])
        assert hero is not None
        assert version["kingdom"] == hero.kingdom.value, "势力发枚举值（中文标签是前端的事）"
        assert version["hp_max"] == hero.hp_max
        assert version["hp"] == (hero.hp if hero.hp is not None else hero.hp_max)
        names = hero_skill_names(hero)
        assert version["skills"], "每个启用武将至少一条技能"
        assert [skill["id"] for skill in version["skills"]] == list(names)
        for skill in version["skills"]:
            base_keys = {"id", "name", "description", "description_segments"}
            extra = set(skill) - base_keys
            assert extra <= {"level_max", "levels"}, f"技能条目多出没登记的键：{sorted(extra)}"
            assert base_keys <= set(skill), f"技能条目缺键：{sorted(base_keys - set(skill))}"
            if "levels" in skill:
                assert "level_max" in skill, "带逐级文案的技能必须同时带 level_max"
            assert skill["name"] == names[skill["id"]], "技能名是解析后 id 对应的中文显示名"
            assert skill["description"], "描述不许为空（缺条目也走「暂无描述」）"
            assert "".join(part["text"] for part in skill["description_segments"]) == (
                skill["description"]
            ), "分段必须能原地拼回默认完整描述"

    by_id = {version["id"]: version for version in versions}
    # 神甘宁的牌面是 3/6（初始体力低于上限）——这一条必须真的透出来，而不是被 hp_max 盖掉。
    anning = by_id["shen_ganning"]
    assert (anning["hp_max"], anning["hp"]) == (6, 3)
    # 行键 ``hero.jie_guanyu.wusheng`` 不是显示名；中文名表只有 ``hero_skill_names`` 一处。
    jie_guanyu = {skill["id"]: skill["name"] for skill in by_id["jie_guanyu"]["skills"]}
    assert jie_guanyu["hero.jie_guanyu.wusheng"] == "武圣"


def test_the_hero_skills_carry_the_trimmed_description() -> None:
    """ui-one-screen 票 01（spec §8 R7）：将池版本的技能描述是**服务端裁过**的文本。

    右栏「我的武将 + 技能全文」与技能浮层都读这一份（前端零正则、零第二份文案来源）。
    判据是**独立真源**：裁切点 = ``descriptions.json`` 原文里第一个「本仓」注记的起点，
    裁完之后逐字等于原文前缀；无注记的条目必须原样下发。
    """
    from sgs_web.descriptions import SKILL_DESCRIPTIONS
    from sgs_web.serve import hero_catalog

    shown = {
        skill["id"]: skill["description"]
        for group in hero_catalog()
        for version in group["versions"]
        for skill in version["skills"]
    }

    # 神甘宁【魄袭】的正文后面跟着「本仓实现：…」注记 ⇒ 必须被裁掉。
    trimmed_id = "hero.shen_ganning.poxi"
    raw = SKILL_DESCRIPTIONS[trimmed_id]
    assert "本仓" not in shown[trimmed_id]
    assert shown[trimmed_id] == raw[: raw.index("本仓")], "裁到第一个标记处，前文逐字保留"
    assert shown[trimmed_id].endswith("你摸四张牌。"), "结尾是注记前那句"

    # 马超【马术】没有注记 ⇒ 逐字节原样（裁切规则不许改动无标记的条目）。
    kept_id = "hero.machao.mashu"
    assert shown[kept_id] == SKILL_DESCRIPTIONS[kept_id]
    assert "本仓" not in shown[kept_id]


# ---------------------------------------------------------------------------
# 3b. 牌堆档位：建局读 body / 未知档 400 / 开局页文案（M5-01b）
# ---------------------------------------------------------------------------


def _handler_socket(raw: bytes):
    """假 socket：只补 stdlib handler 需要的两个动作（``makefile`` / ``sendall``）。

    请求 / 响应仍按 HTTP 报文走：解析、路由、状态码与 JSON 都是产品代码给出的。
    """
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


def _raw_response_from_the_real_handler(handler_cls, raw: bytes) -> bytes:
    """把一段原始报文交给**真的**处理器类，返回它写出的全部字节（进程内）。"""
    socket = _handler_socket(raw)
    handler_cls(socket, ("127.0.0.1", 0), None)
    return socket._writer.getvalue()


def _post_with_the_real_handler(
    registry, path: str, body: dict, *, quiet: bool = False
) -> tuple[int, dict]:
    """把一条 POST 交给**真的** ``serve._Handler``（进程内；不开端口、不起线程）。

    未知档位的 400 是 **HTTP 层**的判据，只能从 handler 的响应里读。假 socket 只补
    stdlib handler 需要的两个动作（``makefile`` / ``sendall``）：请求 / 响应仍按 HTTP
    报文走，解析、路由、状态码与 JSON 都是产品代码给出的。

    ``quiet=True`` 只关访问日志（并发用例在同一进程里连打几条，别把日志混进 pytest 输出）。
    """

    from sgs_web.serve import _Handler

    payload = json.dumps(body).encode("utf-8")
    raw = (
        f"POST {path} HTTP/1.1\r\nHost: test\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(payload)}\r\n\r\n"
    ).encode("ascii") + payload
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry, "quiet": quiet})
    response = _raw_response_from_the_real_handler(handler_cls, raw)
    head, _, response_body = response.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    return status, json.loads(response_body.decode("utf-8"))


def _get_with_the_real_handler(registry, path: str, *, quiet: bool = False) -> tuple[int, dict]:
    """GET 版：同 :func:`_post_with_the_real_handler`，报文与解析都走真的处理器。

    ``quiet=True`` 只关访问日志（并发用例在同一进程里连打几条，别把日志混进 pytest 输出）。
    """
    from sgs_web.serve import _Handler

    raw = f"GET {path} HTTP/1.1\r\nHost: test\r\n\r\n".encode("ascii")
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry, "quiet": quiet})
    response = _raw_response_from_the_real_handler(handler_cls, raw)
    head, _, response_body = response.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    return status, json.loads(response_body.decode("utf-8"))


def _raw_static_get(
    path: str, *, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, str], bytes]:
    """把一条 GET 交给**真的**处理器，返回 ``(状态码, 小写头, 响应体)``（静态资源用）。

    与 :func:`_get_with_the_real_handler` 的差别只在读法：这里**不**解析 JSON、把响应头
    也读出来——条件请求（``If-None-Match`` / 304）的判据全在头上。
    """
    from sgs_web.serve import GameRegistry, _Handler

    extra = "".join(f"{name}: {value}\r\n" for name, value in (headers or {}).items())
    raw = f"GET {path} HTTP/1.1\r\nHost: test\r\n{extra}\r\n".encode("ascii")
    handler_cls = type(
        "_BoundHandler",
        (_Handler,),
        {"registry": GameRegistry(runs_dir="/tmp/unused"), "quiet": True},
    )
    fake = _handler_socket(raw)
    handler_cls(fake, ("127.0.0.1", 0), None)
    head, _, body = fake._writer.getvalue().partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    status = int(lines[0].split(b" ", 2)[1])
    parsed: dict[str, str] = {}
    for line in lines[1:]:
        name, _, value = line.partition(b":")
        parsed[name.strip().decode("ascii").lower()] = value.strip().decode("latin-1")
    return status, parsed, body


def test_static_scripts_revalidate_with_an_etag_instead_of_refetching() -> None:
    """**用户 2026-12-04 第 4 条**：静态脚本 / 样式不再 ``no-store``（每次刷新重下 20 份）。

    第一次 200 + ``ETag`` + ``max-age=0, must-revalidate``；带同一个 ``If-None-Match``
    再问 ⇒ **304 + 零字节**（浏览器吃本地副本）。ETag 取 (mtime, 长度) ⇒ 改文件立刻换值，
    不会出现"改了没反应"。
    """
    status, headers, body = _raw_static_get("/core.js")
    assert status == 200
    assert headers["cache-control"] == "max-age=0, must-revalidate", headers
    etag = headers.get("etag")
    assert etag, "没有 ETag 就没有第二次的 304"
    assert body, "第一次必须给全量字节"

    status, headers, body = _raw_static_get("/core.js", headers={"If-None-Match": etag})
    assert status == 304, status
    assert body == b"", "304 不许带体（否则等于没省流量）"
    assert headers.get("etag") == etag, "304 也要回 ETag（下一次还要用）"


def _put_with_the_real_handler(
    registry, path: str, body: dict, *, quiet: bool = False
) -> tuple[int, dict]:
    """PUT 版：同 :func:`_post_with_the_real_handler`，报文与解析都走真的处理器。"""
    from sgs_web.serve import _Handler

    payload = json.dumps(body).encode("utf-8")
    raw = (
        f"PUT {path} HTTP/1.1\r\nHost: test\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(payload)}\r\n\r\n"
    ).encode("ascii") + payload
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry, "quiet": quiet})
    response = _raw_response_from_the_real_handler(handler_cls, raw)
    head, _, response_body = response.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    return status, json.loads(response_body.decode("utf-8"))


def test_the_hero_crop_table_survives_a_restart(tmp_path: Path) -> None:
    """**用户 2026-12-04 第 3 条**：立绘特写调参不住 localStorage，住服务端 ``state/``。

    浏览器 localStorage 按 ``scheme://host:port`` 分区，而验收窗口每次都换端口 ⇒ 调好的
    取景"换个窗口就全没了"。真源因此搬到 ``state/hero-crops.json``（与 ``runs/`` 分家：
    验收窗口会清 ``runs/``）。

    这里走**真的处理器**（进程内、不开端口）：GET（空）→ PUT → GET（同值）→ 换一个注册表
    （= 重启进程，同一份 ``state/``）→ GET 仍在。
    """
    from sgs_web.serve import GameRegistry

    runs_dir, state_dir = tmp_path / "runs", tmp_path / "state"
    registry = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)

    status, body = _get_with_the_real_handler(registry, "/api/hero-crops")
    assert status == 200 and body == {}, body

    crops = {"曹操": {"zoom": 1.6, "x": 50, "y": 8}, "界貂蝉": {"zoom": 2.1, "x": 12, "y": 90}}
    status, saved = _put_with_the_real_handler(registry, "/api/hero-crops", crops)
    assert status == 200, saved
    assert saved == crops, saved
    assert (state_dir / "hero-crops.json").is_file(), "落点在 state/，不是 runs/"
    assert not (runs_dir / "hero-crops.json").exists(), "验收窗口会清 runs/，不许放那儿"

    status, body = _get_with_the_real_handler(registry, "/api/hero-crops")
    assert body == crops

    # "重启"：新的注册表读同一份 state/ —— 换端口 / 重启都要读得回来。
    restarted = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)
    status, body = _get_with_the_real_handler(restarted, "/api/hero-crops")
    assert status == 200 and body == crops, body


def test_a_bad_hero_crop_table_is_a_400_and_writes_nothing(tmp_path: Path) -> None:
    """坏报文（不是三个有限数）⇒ 400，且**一个字节都不写**（半份存档比没存档更难查）。"""
    from sgs_web.serve import GameRegistry

    state_dir = tmp_path / "state"
    registry = GameRegistry(runs_dir=tmp_path / "runs", state_dir=state_dir)

    for bad in ({"曹操": {"zoom": "big", "x": 1, "y": 2}}, {"曹操": {"zoom": 1.2}}, {"曹操": 1}):
        status, body = _put_with_the_real_handler(registry, "/api/hero-crops", bad)
        assert status == 400, (bad, body)
        assert "error" in body
    assert not (state_dir / "hero-crops.json").exists(), "坏报文不许留下半份存档"
    status, body = _get_with_the_real_handler(registry, "/api/hero-crops")
    assert body == {}, "读路径也还是空表"


def test_the_prompt_overlay_survives_a_restart(tmp_path: Path) -> None:
    """bug-batch 票 14 / R15：文案覆盖层住服务端 ``state/``，换端口 / 重启仍读得到。

    浏览器 localStorage 按 ``scheme://host:port`` 分区，验收窗口每次换端口 ⇒ 改过的文案
    "换个窗口就没了"（用户报障原话）。真源因此落 ``state/prompts-overlay.json``（与
    ``runs/`` 分家：验收窗口会清 ``runs/``）。这里走**真的处理器**（进程内、不开端口）：
    GET（空）→ POST → GET（同值）→ 换一个注册表（= 重启进程，同一份 ``state/``）→ GET 仍在。
    """
    from sgs_web.serve import GameRegistry

    runs_dir, state_dir = tmp_path / "runs", tmp_path / "state"
    registry = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)

    status, body = _get_with_the_real_handler(registry, "/api/prompts")
    assert status == 200 and body == {}, body

    overlay = {
        "hero.jie_diaochan.lijian": {"steps": {"card": {"ask": "游戏里改过的问句"}}},
        "window:dodge": {"ask": "闪的问法"},
        "hero.maliang.yingyuan": {"ask": "主提示行"},
    }
    status, saved = _post_with_the_real_handler(registry, "/api/prompts", overlay)
    assert status == 200 and saved == overlay, (status, saved)
    assert (state_dir / "prompts-overlay.json").is_file(), "落点在 state/，不是 runs/"
    assert not (runs_dir / "prompts-overlay.json").exists(), (
        "验收窗口会清 runs/，覆盖层不许放那儿"
    )

    status, body = _get_with_the_real_handler(registry, "/api/prompts")
    assert body == overlay

    # "重启"：新的注册表读同一份 state/ —— 换端口 / 重启都要读得回来。
    restarted = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)
    status, body = _get_with_the_real_handler(restarted, "/api/prompts")
    assert status == 200 and body == overlay, body


def test_the_prompt_overlay_file_is_gitignored() -> None:
    """覆盖层文件不进 ``git status``：缺省落点在 ``state/``（gitignored），``git check-ignore`` 认。"""
    from sgs_web.serve import DEFAULT_PROMPTS_OVERLAY_PATH

    assert DEFAULT_PROMPTS_OVERLAY_PATH.name == "prompts-overlay.json"
    assert DEFAULT_PROMPTS_OVERLAY_PATH.parent.name == "state"
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-v", str(DEFAULT_PROMPTS_OVERLAY_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"覆盖层文件没被 git 忽略：stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "state/" in result.stdout


def test_a_bad_prompt_overlay_is_a_400_and_writes_nothing(tmp_path: Path) -> None:
    """坏报文（不是 ``{键: {ask?, steps?{步骤:{ask?,done?}}}}``）⇒ 400，一个字节都不写。"""
    from sgs_web.serve import GameRegistry

    state_dir = tmp_path / "state"
    registry = GameRegistry(runs_dir=tmp_path / "runs", state_dir=state_dir)

    for bad in (
        {"hero.jie_diaochan.lijian": {"ask": 1}},
        {"hero.jie_diaochan.lijian": {"steps": {"card": {"done": 2}}}},
        {"hero.jie_diaochan.lijian": {"unknown": "x"}},
        {"hero.jie_diaochan.lijian": "x"},
        ["not", "a", "table"],
    ):
        status, body = _post_with_the_real_handler(registry, "/api/prompts", bad)
        assert status == 400, (bad, body)
        assert "error" in body
    assert not (state_dir / "prompts-overlay.json").exists(), "坏报文不许留下半份存档"
    status, body = _get_with_the_real_handler(registry, "/api/prompts")
    assert body == {}, "读路径也还是空表"


def test_the_registry_builds_the_deck_profile_from_the_request_body() -> None:
    """打 ``GameRegistry.create`` 这一缝：建局请求里的档位真的进了会话与下发体。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {
            "player_count": 2,
            "ai": "random",
            "seed": 20261012,
            "timeout_seconds": None,
            "deck_profile": "standard_ex_160",
        }
    )
    payload = registry.view(session, after=-1, logs_after=0)

    assert session.pack.deck_profile == "standard_ex_160"
    assert len(session.pack.deck.cards) == 160
    assert payload["deck_profile"] == "standard_ex_160"


def test_the_registry_defaults_to_standard_ex_160_without_a_deck_profile() -> None:
    """不传档位 = 内容包默认档（standard_ex_160，doudizhu 票 01：默认下拉 160）。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {"player_count": 2, "ai": "random", "seed": 20261012, "timeout_seconds": None}
    )

    assert session.pack.deck_profile == "standard_ex_160"
    assert len(session.pack.deck.cards) == 160


def test_an_unknown_deck_profile_is_a_400_and_creates_no_session() -> None:
    """未知档位：HTTP 400，且 registry 里**不留半局会话**。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    status, body = _post_with_the_real_handler(
        registry,
        "/api/sessions",
        {
            "player_count": 2,
            "ai": "random",
            "seed": 20261012,
            "timeout_seconds": None,
            "deck_profile": "standard_999",
        },
    )

    assert status == 400
    assert "decks.unknown_profile" in body["error"]
    assert registry.sessions == {}, "未知档位不得留下半局会话"


def test_the_deck_catalog_lists_the_packs_profiles_with_server_labels() -> None:
    """开局页的档位选项由服务端给：标准 108 / 军争 160，缺省档（现在是 160）带标记。

    ``basic_53`` 是 M1 回归网的 53 张测试切片，不给人选——但会话层仍接受它
    （值域 = 内容包 ``decks`` 的全部键），这里只钉开局页铺哪几项。
    """
    from sgs_web.serve import deck_catalog

    pack = load_content_pack()
    catalog = deck_catalog()

    assert [entry["id"] for entry in catalog] == ["standard_108", "standard_ex_160"]
    assert "basic_53" not in {entry["id"] for entry in catalog}
    assert all(entry["id"] in pack.decks for entry in catalog), "文案表里的档位必须真在数据里"
    assert [entry["id"] for entry in catalog if entry["default"]] == ["standard_ex_160"]
    assert all(entry["name"] for entry in catalog), "每个档位都要有人看的标签"
    assert all(entry["description"] for entry in catalog), "每个档位都要有说明文案"


def test_the_lobby_form_offers_the_deck_profile_from_server_content() -> None:
    """开局页「牌堆档位」的静态契约：选择器在位、建局带字段、**前端不抄档位文案表**。

    行为由 ``tests/support/ui_smoke.mjs`` 的 ⓪13–⓪19 驱动**真表单**覆盖（真 HTTP）；
    这里钉的是接线本身，以及"选项 / 标签只从 `GET /api/decks` 来"这条票面纪律。
    """
    static = REPO_ROOT / "tools" / "sgs_web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    lobby = (static / "lobby.js").read_text(encoding="utf-8")
    main = (static / "main.js").read_text(encoding="utf-8")

    assert 'id="in-deck-profile"' in html, "开局页缺「牌堆档位」选择器"
    assert "deck_profile:" in lobby, "建局请求体没带 deck_profile"
    assert "loadDeckCatalog" in lobby and "loadDeckCatalog();" in main, "开局时没拉档位列表"
    scripts = "\n".join(path.read_text(encoding="utf-8") for path in static.glob("*.js"))
    assert not re.search(r"""["']standard_(?:108|ex_160)["']""", scripts), (
        "前端抄了第二份档位 id / 文案表；选项与标签只能由服务端 GET /api/decks 下发"
    )
    assert "军争 160" not in scripts and "标准 108" not in scripts


# ---------------------------------------------------------------------------
# 6b-4. 斗地主入口（doudizhu 票 09 / spec §1.6 / §3.1）：人数下拉的 3 与两拍接线
# ---------------------------------------------------------------------------


def _lobby_function(name: str) -> str:
    """按名字截 `lobby.js` 里一个顶层函数的正文（大括号配平；与 `test_web_static` 同一姿态）。"""
    text = (REPO_ROOT / "tools" / "sgs_web" / "static" / "lobby.js").read_text(
        encoding="utf-8"
    )
    start = text.index(f"function {name}(")
    depth = 0
    for at in range(text.index("{", start), len(text)):
        if text[at] == "{":
            depth += 1
        elif text[at] == "}":
            depth -= 1
            if depth == 0:
                return text[start : at + 1]
    raise AssertionError(f"lobby.js 里 {name} 的函数体没有闭合")


def test_the_lobby_offers_the_doudizhu_three_seat_entry() -> None:
    """开局页人数下拉有 `3（斗地主模式）`；3 人先走候选拍，5 选 1 之后才建局（§1.6 / §3.1）。"""
    static = REPO_ROOT / "tools" / "sgs_web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    lobby = (static / "lobby.js").read_text(encoding="utf-8")

    players = re.search(r'<select id="in-players">(?P<body>.*?)</select>', html, re.S)
    assert players is not None, "开局页缺人数下拉 `#in-players`"
    assert '<option value="3">3（斗地主模式）</option>' in players.group("body"), (
        "人数下拉要有 `3（斗地主模式）` 这一档（Q9 / §1.6）"
    )
    assert '<option value="3">3</option>' not in players.group("body"), (
        "3 人档只属于斗地主模式，不冒充身份局（身份局没有 3 人布局）"
    )

    assert '"/api/doudizhu/draft"' in lobby, "候选拍端点要接进 lobby.js"
    assert "chosen_hero" in lobby, "提交拍要带 `chosen_hero`（5 选 1 选中的那一个版本）"

    start = _lobby_function("startGame")
    assert "startDoudizhuDraft(" in start, "3 人开局要先走候选拍（不直接建局）"
    assert start.index("startDoudizhuDraft(") < start.index('"/api/sessions"'), (
        "3 人的分流必须在直连 `/api/sessions` 之前（只有 5 选 1 之后才建局）"
    )
    draft = _lobby_function("startDoudizhuDraft")
    assert '"/api/doudizhu/draft"' in draft, "候选拍打 `POST /api/doudizhu/draft`"
    assert "/api/sessions" not in draft and "startSessionView" not in draft, (
        "候选拍只抽签：5 选 1 之前一个会话都不许建"
    )
    assert "draft.seed" in draft, "候选拍返回的种子要存进提交拍的请求体（两拍共用同一粒）"
    assert "openDoudizhuChooser(" in draft, "候选拍回来就要弹出 5 选 1"

    submit = _lobby_function("doudizhuChooseHero")
    assert '"/api/sessions"' in submit, "5 选 1 点中才建局"
    assert "chosen_hero" in submit
    assert "startSessionView(" in submit, "建局成功才上牌桌"


def test_the_doudizhu_entry_still_rejects_the_old_three_seat_layouts() -> None:
    """`validate_rule_config` 那条不变：3 人身份局 / 无身份局仍拒（§3.1）。"""
    from sgs.data import DataLoadError

    for raw in (
        {"player_count": 3},
        {"player_count": 3, "mode": "identity"},
        {"player_count": 3, "mode": "no_identity"},
    ):
        with pytest.raises(DataLoadError):
            validate_rule_config(raw)


# ---------------------------------------------------------------------------
# 6c. 将池存档（M6 票 13）：5 个常驻槽位 + 活动槽位 + 本地文件
# ---------------------------------------------------------------------------


def test_the_hero_presets_start_as_five_empty_slots_with_no_file(tmp_path: Path) -> None:
    """将池存档（M6 票 13）：5 个常驻槽位；缺文件 = 全空、活动槽位 0。

    存档与 serve 的录像 / pid / log 同处（``runs/``，gitignored）：所以缺省落点由
    ``GameRegistry.runs_dir`` 派生，测试可以整目录注入。**读不写文件**——开局页拉一次
    存档不该在磁盘上留下空档。
    """
    from sgs_web.serve import HERO_POOL_SLOTS, GameRegistry, load_hero_presets

    path = tmp_path / "hero-presets.json"
    presets = load_hero_presets(path)

    assert HERO_POOL_SLOTS == 5
    assert presets["slot_count"] == 5
    assert presets["active"] == 0
    assert [slot["banned_heroes"] for slot in presets["slots"]] == [[] for _ in range(5)]
    assert not path.exists(), "读存档不得落盘"
    registry = GameRegistry(runs_dir=tmp_path)
    assert registry.presets_path == path, "存档与 serve 的录像 / pid 同处（runs 目录）"


def test_saving_a_slot_overwrites_it_and_makes_it_active(tmp_path: Path) -> None:
    """保存 = **覆盖**该槽位并置为活动（不是追加、不动别的槽位）。"""
    from sgs_web.serve import load_hero_presets, save_hero_presets

    path = tmp_path / "hero-presets.json"
    save_hero_presets(slot=2, banned_heroes=["guanyu", "jie_guanyu"], path=path)
    presets = load_hero_presets(path)

    assert presets["active"] == 2
    assert presets["slots"][2]["banned_heroes"] == ["guanyu", "jie_guanyu"]
    assert [at for at, slot in enumerate(presets["slots"]) if slot["banned_heroes"]] == [2]

    # 同一槽位再存一次：只留新的集合（覆盖，不是并集）。
    save_hero_presets(slot=2, banned_heroes=["diaochan"], path=path)
    assert load_hero_presets(path)["slots"][2]["banned_heroes"] == ["diaochan"]

    # 换一个槽位保存：两槽互不影响，活动槽位跟着保存走。
    save_hero_presets(slot=0, banned_heroes=["liubei"], path=path)
    after = load_hero_presets(path)
    assert after["active"] == 0
    assert after["slots"][0]["banned_heroes"] == ["liubei"]
    assert after["slots"][2]["banned_heroes"] == ["diaochan"]


def test_the_active_slot_round_trips_through_a_restart(tmp_path: Path) -> None:
    """重启后自动加载上次 active：状态只在文件里，新进程重读即得（没有内存态可依赖）。"""
    from sgs_web.serve import load_hero_presets, save_hero_presets

    path = tmp_path / "hero-presets.json"
    save_hero_presets(slot=4, banned_heroes=["zhouyu", "jie_zhouyu"], path=path)

    again = load_hero_presets(path)

    assert again["active"] == 4
    assert again["slots"][4]["banned_heroes"] == ["zhouyu", "jie_zhouyu"]


def test_a_broken_preset_file_falls_back_to_empty_slots(tmp_path: Path) -> None:
    """坏文件 / 结构不符 ⇒ 5 个空槽（不把开局页炸掉）；未知武将的旧条目在读取时丢掉。"""
    from sgs_web.serve import load_hero_presets

    path = tmp_path / "hero-presets.json"
    path.write_text("{ not json", encoding="utf-8")
    assert load_hero_presets(path)["slots"] == [{"banned_heroes": []} for _ in range(5)]

    path.write_text(json.dumps({"slots": [{"banned_heroes": ["guanyu"]}]}), encoding="utf-8")
    assert load_hero_presets(path)["slots"] == [{"banned_heroes": []} for _ in range(5)]

    path.write_text(
        json.dumps(
            {
                "active": 1,
                "slots": [
                    {"banned_heroes": ["guanyu", "nobody", 7]},
                    *[{"banned_heroes": []} for _ in range(4)],
                ],
            }
        ),
        encoding="utf-8",
    )
    assert load_hero_presets(path)["active"] == 1
    assert load_hero_presets(path)["slots"][0]["banned_heroes"] == ["guanyu"], (
        "将池里已不存在的武将 / 非字符串条目在读取时丢掉（只剩合法版本禁将）"
    )


def test_saving_refuses_an_unknown_ban_or_a_bad_slot(tmp_path: Path) -> None:
    """写入口的 fail-closed：未知武将 id / 槽位越界 ⇒ 报错且**不写文件**。"""
    from sgs_web.serve import save_hero_presets

    path = tmp_path / "hero-presets.json"
    with pytest.raises(ValueError) as caught:
        save_hero_presets(slot=0, banned_heroes=["nobody"], path=path)
    assert "nobody" in str(caught.value)

    for slot in (-1, 5):
        with pytest.raises(ValueError):
            save_hero_presets(slot=slot, banned_heroes=[], path=path)

    assert not path.exists(), "被拒的保存不得留下文件"


def test_the_preset_endpoints_read_and_write_the_local_file(tmp_path: Path) -> None:
    """HTTP 门面：GET 读存档、POST 保存并置 active；服务端文件是唯一真源。"""
    from sgs_web.serve import GameRegistry, load_hero_presets

    registry = GameRegistry(runs_dir=tmp_path)
    status, body = _get_with_the_real_handler(registry, "/api/hero-presets")
    assert status == 200
    assert body["presets"]["active"] == 0
    assert len(body["presets"]["slots"]) == 5

    status, body = _post_with_the_real_handler(
        registry, "/api/hero-presets", {"slot": 3, "banned_heroes": ["guanyu"]}
    )
    assert status == 200
    assert body["presets"]["active"] == 3
    assert body["presets"]["slots"][3]["banned_heroes"] == ["guanyu"]
    assert load_hero_presets(registry.presets_path)["active"] == 3

    status, body = _get_with_the_real_handler(registry, "/api/hero-presets")
    assert status == 200 and body["presets"]["active"] == 3


def test_the_preset_endpoint_refuses_a_malformed_body(tmp_path: Path) -> None:
    """槽位越界 / banned_heroes 不是数组 / 未知武将 id ⇒ 400，且不写存档。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir=tmp_path)
    for bad in (
        {"slot": 9, "banned_heroes": []},
        {"slot": 0, "banned_heroes": "guanyu"},
        {"slot": 0, "banned_heroes": ["nobody"]},
        {"banned_heroes": []},
    ):
        status, body = _post_with_the_real_handler(registry, "/api/hero-presets", bad)
        assert status == 400, (bad, status)
        assert body["error"], (bad, body)

    assert not (tmp_path / "hero-presets.json").exists()


def test_the_session_log_stays_out_of_the_journal() -> None:
    """侧车日志是接入层事实：写它**不得**动记录流一个字节（地图 D10）。"""
    session = Session(seed=31, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    before = dump_journal(session.records())

    session.log(1234.5, "connect", seat=session.human_seat)

    assert dump_journal(session.records()) == before
    assert session.session_log[0].as_dict() == {
        "at": 1234.5,
        "kind": "connect",
        "detail": {"seat": 0},
    }


# ---------------------------------------------------------------------------
# 4. 超时兜底：纯函数（票 02；地图 D9）
# ---------------------------------------------------------------------------


def test_fallback_action_is_pure_and_gives_the_first_candidate_when_nothing_else() -> None:
    """同一个询问调两次结果相同；没有 ``Pass`` / ``EndPhase`` 时取候选里的第一个。"""
    session = Session(seed=41, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    pending = session.pending
    assert pending is not None

    first = fallback_action(pending)
    second = fallback_action(pending)

    assert first == second, "兜底必须是纯函数：同一询问两次调用结果相同"
    assert first.answers_seq == pending.seq


def test_fallback_action_prefers_end_phase_in_the_play_phase() -> None:
    """出牌阶段有 ``EndPhase`` 时，兜底就是"结束阶段"而不是"用第一张牌"。"""
    from sgs.state import EndPhase

    # jie-shan-batch 票 01：界蔡文姬进启用池（175 → 176）后种子 43 的第一问变成 SELECT_OPTION，
    # 按同一判据（第一问 kind == PLAY_PHASE ∧ 有 EndPhase）从 1 起重扫 ⇒ 2；
    # 票 02：界邓艾进池（176 → 177）后种子 2 变成 SKILL_ACTIVATION ⇒ 同一条判据重扫 ⇒ 3；
    # 票 04：界左慈进池（178 → 179）后种子 3 变成 SKILL_ACTIVATION ⇒ 同一条判据重扫 ⇒ 4。
    session = Session(seed=4, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    pending = session.pending
    assert pending is not None
    assert pending.kind == "PLAY_PHASE"
    assert any(action.kind == "EndPhase" for action in pending.legal_actions)

    assert isinstance(fallback_action(pending), EndPhase)


def test_fallback_action_prefers_pass_when_the_query_offers_it() -> None:
    """响应类询问带 ``Pass`` 时，兜底就是"不响应"。"""
    from sgs.state import Pass

    session = Session(seed=47, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    for _ in range(300):
        pending = session.pending
        if pending is None:
            break
        if any(action.kind == "Pass" for action in pending.legal_actions):
            assert isinstance(fallback_action(pending), Pass)
            return
        session.submit_answer(pending.legal_actions[0])
    pytest.skip("本局没走到带 Pass 的询问（不变量由构造局面单测覆盖）")


def test_the_yiji_give_step_falls_back_to_the_first_candidate_after_the_special_case_retired() -> None:
    """bug-batch 2026q4 票 03：``yiji:give:`` 的"交给自己"特判**已退役**，兜底回到通用口径。

    superseded-by: ``tests/test_hero_damage_after.py::test_jie_yiji_keeps_the_cards_when_the_owner_picks_self``
    （旧名 ``test_the_yiji_timeout_gives_the_remaining_cards_to_the_owner`` 不再存在；
    界【遗计】的"留给自己"改由预发动清单的第一个选项步表达，不再有 ``yiji:give:`` 特判）。

    标准【遗计】的"交给谁"步 ``skill_id`` 仍是 ``yiji:give:<点号>:<轮号>``，但接入层不再按
    它猜落点：超时代答 = 通用顺序（``Pass`` → ``EndPhase`` → ``legal_actions[0]``）⇒ 这条
    座位询问落到**候选第一条**；倒计时文案同步回到"超时将自动选择第一项"。界【遗计】的
    "交给谁"在预发动清单里（不是这条合成键），故新形状根本没有这一问。

    两步都是**纯函数**（同一询问两次调用同一答案），且都不提供 ``Pass``。
    """
    from sgs_web.display import prompt_display

    session = _yiji_real_session()
    pick = session.pending
    assert pick is not None and pick.kind == "SELECT_CARDS"
    assert not any(action.kind == "Pass" for action in pick.legal_actions), (
        "选牌步不可放弃（D9.1）"
    )
    first = fallback_action(pick)
    assert isinstance(first, SelectCards) and first.picks == (0,), (
        f"选牌步兜底 = 面内第一张亮牌：{first}"
    )
    assert first == pick.legal_actions[0], "候选按面内位置枚举，第一条就是选位置 0"
    assert fallback_action(pick) == first, "兜底必须是纯函数"
    assert prompt_display(pick)["default_label"] == "超时将自动选择第一张亮牌"

    # 直接把选牌答案交给**引擎**（不走 `Session.submit_answer`：会话壳的 `drive()` 会让
    # 脚本参与者把下一问一起答掉，这里要停在真的『交给谁』询问上）。
    session.engine.submit(first)
    for _ in range(100):
        if session.engine.pending is not None:
            break
        session.engine._step()  # noqa: SLF001 - 与 `_advance_to_the_yiji_card_step` 同一手法
    give = session.engine.pending
    assert give is not None and give.kind == "SELECT_OPTION"
    assert str(give.skill_id).startswith("yiji:give:"), "前置：这一步仍是那座『交给谁』询问"
    assert give.actor == 1, "前置：持有者 / 应答者是座位 1（不是第一个座位）"
    assert not any(action.kind == "Pass" for action in give.legal_actions), (
        "『交给谁』也不可放弃"
    )

    target = fallback_action(give)
    assert target == give.legal_actions[0], (
        "特判退役后按通用顺序落到候选第一条（不再按 seat:{actor} 猜）"
    )
    assert fallback_action(give) == target, "兜底必须是纯函数"
    assert prompt_display(give)["default_label"] == "超时将自动选择第一项", (
        "文案与代答同源（display 不再有自己的特判分支）"
    )


def test_the_ice_sword_timeout_takes_the_first_legal_slot_of_the_round() -> None:
    """U2-13 / D9.2：【寒冰剑】轮内的超时落点 = 第一个合法槽位。

    这一轮的形状与【反馈】相同（``SELECT_CARDS``、``total=(1, 1)``、``optional=False``、
    槽位在**目标**的区里，手牌是隐藏槽），因此同样没有 ``Pass``；兜底按既有顺序落到
    ``legal_actions[0]`` = 面内第一个槽位。本票**只改文案**、不特判技能，故这里把
    "第一个合法"钉在寒冰剑的形状上，防止以后有人为"必须两张"另加一条非确定性的兜底。
    """
    from sgs.effects import legal_actions_for
    from sgs.state import SelectContext

    armor = cards_of_type(_context_pack(), "eight_diagrams")[0]
    _, state = _context_fixture(
        [SeatSpec(), SeatSpec()],
        frame_kind=FrameKind.DAMAGE,
        frame_data={
            "source": 0,
            "target": 1,
            "targets": (1,),
            "running_skill": "equip.ice_sword",
        },
    )
    slots = (
        Slot(ref=ZoneRef(Zone.HAND, 1), card=None),
        Slot(ref=ZoneRef(Zone.HAND, 1), card=None),
        Slot(ref=ZoneRef(Zone.EQUIP, 1), card=state.card(armor)),
    )
    spec = SelectionSpec(zones=(Zone.HAND, Zone.EQUIP), total=(1, 1), optional=False)
    actions = legal_actions_for(
        state,
        0,
        QueryKind.SELECT_CARDS,
        answers_seq=1,
        payload=SelectContext(spec=spec, slots=slots),
    )
    query = SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.DAMAGE_DEAL,
        prompt="请从选择面里选择一张牌。",
        legal_actions=actions,
        view=project(state, 0),
        spec=spec,
        slots=slots,
    )

    assert not any(isinstance(action, Pass) for action in actions), "轮内没有 Pass（D9.2）"
    first = fallback_action(query)
    assert isinstance(first, SelectCards) and first == actions[0], (
        f"超时取第一个合法槽位：{first}"
    )
    assert fallback_action(query) == first, "兜底必须是纯函数"


def test_fallback_action_answers_the_target_of_a_fanjian_step() -> None:
    """票 06 / 用户验收：反间的步 2/3 由**目标**应答（不是发动者）。

    确认目标之后不可退回：选牌步 ``optional=False``，候选里没有 ``Pass``；超时兜底
    **取第一个合法项**（面内第一张手牌），不是"取消这一步"。"""
    from sgs.effects import legal_actions_for
    from sgs.state import QueryKind, SelectContext

    pack = _context_pack()
    cards = cards_of_type(pack, "slash")[:2]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=tuple(cards), hero="zhouyu"), SeatSpec()],
        turn_seat=0,
    )
    # 步 3 的形状：**目标**（座位 1）应答，选择面铺的是**发动者**（座位 0）的手牌。
    slots = tuple(
        Slot(ref=ZoneRef(Zone.HAND, 0), card=state.card(card_id)) for card_id in cards
    )
    spec = SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=False)
    actions = legal_actions_for(
        state,
        1,
        QueryKind.SELECT_CARDS,
        answers_seq=1,
        payload=SelectContext(spec=spec, slots=slots, skill_id="hero.zhouyu.fanjian"),
    )
    query = SelectCardsQuery(
        seq=1,
        actor=1,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请从选择面里选择一张牌。",
        legal_actions=actions,
        view=project(state, 1),
        spec=spec,
        slots=slots,
        skill_id="hero.zhouyu.fanjian",
    )

    assert not any(action.kind == "Pass" for action in actions), "盲挑步不可放弃"
    first = fallback_action(query)
    assert isinstance(first, SelectCards) and first == actions[0], (
        f"超时取第一个合法项（面内第一张手牌）：{first}"
    )
    assert fallback_action(query) == first, "兜底必须是纯函数"


def _session_at_the_fanjian_suit_step(*, timeout_seconds: float | None) -> Session:
    """一局 AI 周瑜（座位 0）/ 人类目标（座位 1）的会话，停在【反间】的**花色步**。

    W4-2 起第一段是**预发动清单**（AI 的随机档不会填表），故给座位 0 注入一个会确认
    复合动作的参与者；之后引擎逐步把花色 / 盲挑选牌问**目标**（人类座位）。
    """
    human_seat = 1

    class _Activator:
        """座位 0：**第一次**见到【反间】清单就确认第一段（选人类座位），其余交给随机档。"""

        def __init__(self, fallback) -> None:  # noqa: ANN001 - 与 Participant 协议一致
            self._fallback = fallback
            self._done = False

        def respond(self, query):
            if (
                not self._done
                and query.kind == "PLAY_PHASE"
                and "hero.zhouyu.fanjian" in query.preactivations
            ):
                self._done = True
                return ActivateSkill(
                    skill_id="hero.zhouyu.fanjian",
                    choices=(f"seat:{human_seat}",),
                    answers_seq=query.seq,
                )
            return self._fallback.respond(query)

    session = Session(
        seed=0,
        player_count=2,
        ai="random",
        human_seat=human_seat,
        heroes=("zhouyu", "guanyu"),
        timeout_seconds=timeout_seconds,
    )
    session.participants = (
        _Activator(session.participants[0]),
        session.participants[1],
    )
    for _ in range(400):
        pending = session.pending
        if pending is None:
            break
        if pending.kind == "SELECT_OPTION" and str(pending.skill_id) == "fanjian:suit":
            return session
        session.submit_answer(fallback_action(pending))
    raise AssertionError("没有走到【反间】的花色步（AI 座位 0 的发动/清单没跑通）")


def test_a_timeout_answers_the_target_of_fanjian_in_a_real_session() -> None:
    """票 06 / 用户验收：反间的步 2/3 由**目标**应答。真实会话里（AI 周瑜反间人类座位）
    超时兜底要在"等目标作答"时替**目标**代答一次，且代答之后该局仍能跑完。

    确认目标后不可退回：花色步没有 ``Pass``，超时取**第一个合法花色**（``heart``）。
    W4-2 起第一段是**预发动清单**（AI 的随机档不会填表 ⇒ W4-4 才补），故这里给座位 0
    注入一个会确认复合动作的参与者；第二段仍由引擎逐步问**目标**（人类座位）。
    """
    session = _session_at_the_fanjian_suit_step(timeout_seconds=1.0)

    pending = session.pending
    assert pending is not None and pending.skill_id == "fanjian:suit", (
        "扫到了【反间】的第二段（第一段已由复合动作确认）"
    )
    assert pending.actor == session.human_seat, "这一步问的正是**目标**（人类座位）"
    assert not any(action.kind == "Pass" for action in pending.legal_actions), (
        "花色步不可放弃（确认目标后不可退回）"
    )
    first = fallback_action(pending)
    assert first == pending.legal_actions[0], "超时取第一个合法花色"
    assert getattr(first, "choice", None) == "heart", (
        "第一个合法花色 = Suit 枚举序的红桃"
    )

    session.mark_pending(100.0)
    assert session.expire_if_due(101.0, fallback_action) is True, "到点替目标代答"
    assert session.timeouts == 1
    assert session.session_log[-1].kind == "timeout"
    assert session.session_log[-1].detail["query_kind"] == "SELECT_OPTION"

    for _ in range(2000):
        if session.pending is None:
            break
        session.submit_answer(fallback_action(session.pending))

    assert session.pending is None, "被代答之后该局仍能跑完"


def test_the_pending_payload_labels_the_fanjian_suits_and_masks_the_blind_pick() -> None:
    """票 08（D10）：反间的两步在同一份**询问载荷**里带齐界面要的东西。

    花色步：``option_labels`` 是服务端派生的中文名 + 符号 + 红黑（前端不抄第二份表）；
    盲挑步：``slots[].card`` 全为 ``None``（牌面不可见），槽位仍按**位置**下发、且指向
    发动者的手牌。两步都是**真会话**（AI 周瑜反间人类目标），不是合成形状。
    """
    from sgs.state import SelectOption

    session = _session_at_the_fanjian_suit_step(timeout_seconds=None)

    suit = pending_payload(session)
    assert suit is not None
    assert suit["kind"] == "SELECT_OPTION"
    assert suit["skill_id"] == "fanjian:suit"
    assert suit["actor"] == session.human_seat, "花色步由**目标**应答"
    assert list(suit["options"]) == ["heart", "diamond", "spade", "club"]
    assert suit["option_labels"] == {
        "heart": {"name": "红桃", "symbol": "♥", "color": "red"},
        "diamond": {"name": "方块", "symbol": "♦", "color": "red"},
        "spade": {"name": "黑桃", "symbol": "♠", "color": "black"},
        "club": {"name": "梅花", "symbol": "♣", "color": "black"},
    }
    assert suit["option_seats"] == {}, "花色不是座位选项"
    assert not any(action["kind"] == "Pass" for action in suit["legal_actions"]), (
        "用户验收：确认目标后花色步不可退回，引擎不再给 Pass"
    )

    session.submit_answer(
        next(action for action in session.pending.legal_actions if isinstance(action, SelectOption))
    )
    blind = pending_payload(session)
    assert blind is not None
    assert blind["kind"] == "SELECT_CARDS"
    assert blind["option_labels"] is None, "盲挑不是选项枚举，没有可复用的展示标签"
    assert list(blind["spec"]["zones"]) == ["hand"]
    assert blind["spec"]["optional"] is False, "用户验收：盲挑步不可退回"
    hand = session.engine.state.player(0).hand
    assert len(blind["slots"]) == len(hand), "槽位数 = 发动者手牌数（位置公开、牌面隐藏）"
    assert all(slot["card"] is None for slot in blind["slots"]), "盲挑：一个牌面都不下发"
    assert {slot["ref"]["seat"] for slot in blind["slots"]} == {0}
    assert {slot["ref"]["zone"] for slot in blind["slots"]} == {"hand"}
    assert blind["context"]["requirement"] == "由目标从你的手牌中选择一张"
    assert not any(action["kind"] == "Pass" for action in blind["legal_actions"]), (
        "用户验收：盲挑步不可退回，超时取第一个合法项"
    )
    first = fallback_action(session.pending)
    assert isinstance(first, SelectCards) and first.picks == (0,), (
        f"盲挑超时 = 面内第一张手牌：{first}"
    )


def test_suit_labels_cover_the_four_suits_and_fail_closed_on_mixed_options() -> None:
    """票 08（D10）：花色标签是**纯展示派生**，四种齐全、红黑由颜色真源派生。

    非花色选项 / 混进非花色的闭集一律 ``None``——不给出半份标签让前端去补齐（那样前端
    就会长出第二份表）。
    """
    assert SUIT_LABELS == {
        "heart": {"name": "红桃", "symbol": "♥", "color": "red"},
        "diamond": {"name": "方块", "symbol": "♦", "color": "red"},
        "spade": {"name": "黑桃", "symbol": "♠", "color": "black"},
        "club": {"name": "梅花", "symbol": "♣", "color": "black"},
    }
    assert suit_labels(("heart", "diamond", "spade", "club")) == SUIT_LABELS
    assert suit_labels(("heart", "spade")) == {
        "heart": SUIT_LABELS["heart"],
        "spade": SUIT_LABELS["spade"],
    }
    assert suit_labels(("discard_one", "draw_one")) is None
    assert suit_labels(("heart", "discard_one")) is None, "混入非花色 ⇒ 整组不翻"
    assert suit_labels(()) is None
    assert suit_labels(None) is None



def test_a_timeout_touches_the_session_log_but_not_the_journal() -> None:
    """超时只落侧车日志；**记录流一个字节都不加**（地图 D10）。

    对照跑法必须**答同样的动作**（都用 :func:`fallback_action`），唯一的差异是"谁触发的"：
    一边走超时判定、一边直接提交。这样"超时机制本身不写记录"才是被断言的事实。
    """
    normal = Session(seed=53, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    while normal.pending is not None:
        normal.submit_answer(fallback_action(normal.pending))

    timed = Session(seed=53, ai="random", timeout_seconds=1.0, **TWO_PLAYERS)
    timed.mark_pending(1000.0)
    assert timed.expire_if_due(1000.5, fallback_action) is False, "还没到时限，不该代答"
    assert timed.expire_if_due(1001.5, fallback_action) is True, "到时限必须代答"
    assert timed.timeouts == 1
    assert timed.session_log[-1].kind == "timeout"
    while timed.pending is not None:
        timed.mark_pending(2000.0)
        if not timed.expire_if_due(3000.0, fallback_action):
            timed.submit_answer(fallback_action(timed.pending))

    assert dump_journal(timed.records()) == dump_journal(normal.records()), (
        "超时代答改变的只是『谁触发应答』，不得改变记录流"
    )
    assert timed.timeouts >= 1


def test_mark_pending_does_not_restart_the_countdown() -> None:
    """每次轮询都重置倒计时的话，超时永远不会到点。"""
    session = Session(seed=59, ai="random", timeout_seconds=10.0, **TWO_PLAYERS)
    session.mark_pending(100.0)
    session.mark_pending(105.0)

    assert session.pending_since == 100.0


def test_a_new_question_gets_a_fresh_deadline() -> None:
    """**报障 1**：倒计时必须挂在**当前**询问上，换了询问就得重新起算。

    否则第一次询问的 ``pending_since`` 会一直沿用到后面的每一次询问：人类思考超过
    时限后按下提交，``answer()`` 里随后的 ``advance_clock`` 会拿旧戳去比新询问，
    把刚产生的询问当场代答——出牌阶段里的表现就是「点了提交，出牌阶段直接结束」。
    """
    session = Session(seed=53, ai="random", timeout_seconds=10.0, **TWO_PLAYERS)
    session.mark_pending(100.0)
    first = session.pending
    session.submit_answer(fallback_action(first))
    assert session.pending is not None
    assert session.pending.seq != first.seq, "提交后引擎推进到了新的询问"

    # 人类思考 11 秒后才提交：answer() 会先 submit_answer、再 advance_clock。
    session.mark_pending(111.0)

    assert session.pending_since == 111.0, "新询问的倒计时从它出现的那一刻起算"
    assert session.expire_if_due(111.0, fallback_action) is False, "刚出现的询问不该被立刻代答"
    assert session.timeouts == 0


def test_an_idle_poll_is_silent_until_the_deadline_answers_for_you() -> None:
    """D12「静默轮询」的**服务端那一半**：没新事实时游标与询问序号都不变。

    前端的 2 秒轮询据此分流：两者都没变 ⇒ 只回倒计时锚点（不重绘、不清掉选到一半的牌），
    变了才走整条提交路径。这里打 ``GameRegistry`` 这条缝（HTTP GET 的真实路径：
    ``advance_clock`` → ``view``），钉两件事：

    - 无人操作时再取一次增量：``cursor`` 与 ``pending.seq`` 原样返回、没有新记录；
    - 轮询本身推进超时判定：到点后同一次 GET 就代答 ⇒ 游标前进、询问序号变化
      （于是"不操作也会超时"真的发生，而不是要人点刷新）。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    # sp5-mayunlu-panjun 票 01 / 02 把默认池加到 100 / 66：旧种子 20261013 的第一趟驱动
    # 停在五谷逐目标暂停上（不是人类询问），按同一判据换种 ⇒ 20261014。
    session = registry.create(
        {"player_count": 4, "ai": "random", "seed": 20261014, "timeout_seconds": 10.0}
    )
    # 建局响应止于 GAME_START（票 14）：先取一次增量（真 HTTP GET 走的就是这一条路），
    # 这一份才是"停在人类第一个询问上"的那一份。
    first = _settle(registry, session)
    assert first["pending"] is not None, "人类座位应当停在第一个询问上"

    # 无事发生的一次轮询（与 HTTP GET 同一条路径：先 advance_clock，再 view）。
    registry.advance_clock(session)
    idle = registry.view(session, after=first["cursor"], logs_after=first["log_seq"])
    assert idle["records"] == [], "没有新记录"
    assert idle["cursor"] == first["cursor"], "游标没变 ⇒ 前端走静默分支"
    assert idle["pending"]["seq"] == first["pending"]["seq"], "同一询问序号 ⇒ 前端不清选择"
    assert idle["pending_since"] is not None, "倒计时锚点仍挂着"

    # 把倒计时拨到过去（等价于「发呆超过时限」）：轮询这一下就会代答。
    assert session.pending_since is not None
    session.pending_since -= 11.0
    registry.advance_clock(session)
    assert session.timeouts == 1, "到时限的那一次轮询必须代答（不操作也会超时）"

    after = registry.view(session, after=first["cursor"], logs_after=first["log_seq"])
    assert after["cursor"] > first["cursor"], "代答产生了新记录 ⇒ 前端走整条提交路径"
    assert after["pending"] is None or after["pending"]["seq"] != first["pending"]["seq"]


# ---------------------------------------------------------------------------
# 4b. 询问时限 = 玩家看得见的时间；离开牌桌 = 暂停（bug-batch 票 05 / R13 R14）
# ---------------------------------------------------------------------------

_LONG_BATCH_SESSION = {
    "player_count": 4,
    "ai": "random",
    "seed": 4,
    "timeout_seconds": 10.0,
    "deck_profile": "standard_108",
}
"""长批夹具：4 人 / random / 种子 4 的开局批 = 287 条记录（≥ 60），
停在人类座位的出牌阶段（`PLAY_PHASE`，兜底 = `EndPhase`）。

**档位显式钉死（doudizhu 票 01）**：产品默认档翻到 ``standard_ex_160`` 会把种子 4 的开局批
换成另一盘（37 条记录 < 60 的前置）⇒ 这份夹具显式选 ``standard_108``——它测的是长批 /
时钟，不是产品默认档（档位纪律：测试不静默跟随默认档）。

**种子重钉（shanbao-sunce 票 01 / 02，名录改动）**：孙策 + 界孙策进启用池 ⇒ 固定种子的配将面
变了，旧种子 20261017 的人类第一问从出牌阶段变成了「是否发动某技能」（`SKILL_ACTIVATION`）⇒
本夹具挑一个新的、首问仍是出牌阶段的种子（20261021：397 条记录、`PLAY_PHASE`）。

shanbao-jiangwei 票 01：神话再临-山包·姜维进启用池 ⇒ 固定种子的配将整盘换了人，
种子 20261014 的第一问变成了 `SKILL_ACTIVATION`（落在别人的准备阶段技上）。
按既有做法**只换失效的那一颗种子**（`WIN_SEEDS` 同一口径）：逐种子扫到第一个
"第一问 = 出牌阶段且开局批 ≥ 60 条"的种子（20261017）。

shan-caiwenji 票 03：蔡文姬进启用池（山包追加）⇒ 同一盘夹具的配将又换了人，
种子 20261021 的第一问不再是出牌阶段 ⇒ 按**同一条判据**从 1 起重扫，
第一个命中 = **2**（103 条记录、`PLAY_PHASE` / 兜底 `EndPhase`）。

jie-shan-batch 票 01 / 02：界蔡文姬 / 界邓艾进启用池（175 → 177）⇒ 种子 2 的第一问变成
`SKILL_ACTIVATION`（不再是出牌阶段）⇒ 按**同一条判据**从 1 起重扫，第一个命中 = **4**
（287 条记录、`PLAY_PHASE` / 兜底 `EndPhase`）。"""


def _long_batch_session(registry) -> tuple[object, dict]:
    """建一局**长批**并取到"面板该出现的这一刻"的那份视图（``_settle`` 的同一条真路径）。"""
    session = registry.create(dict(_LONG_BATCH_SESSION))
    first = _settle(registry, session)
    assert first["pending"] is not None, "前置：开局批之后要停在人类询问上"
    assert len(first["records"]) >= 60, (
        f"前置失效：开局批只有 {len(first['records'])} 条记录（本票要构造 ≥ 60 条的长批）"
    )
    return session, first


_CLOCK_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* bug-batch 票 05：**时钟起点**与**离开牌桌暂停**的前端只读探针（跑真的 `session.js`）。
 *
 * 与 `_PLAYBACK_PROBE` 同姿态：从 `tools/sgs_web/static/` 读真文件，垫片只补
 * `state` / `document` / `$` / `api` / `AbortController` / 可控时钟。四段读数：
 *
 *  ① `stale` / `abort`——换局之后一份**旧 `session_id`** 的回包回来：`applyView` 必须一次
 *     都不跑（`applied === 0`）、`state.view` 原样；换局时 `startSessionView` 还要 `abort()`
 *     在飞的旧请求（`aborts >= 1`）。
 *  ② `pause`——离开牌桌 90 秒再回来：本地倒计时锚点后推同样的量（剩余秒数冻结），而回来
 *     那一次的取增量带 `paused_ms=90000`（只带一次）。
 *  ③ `announce`——侧车 `timeout` 条目的 `text` 被原样写进提示区（读取方只渲染，不另拼）。
 *  ④ `arm`——面板上屏后补一次 `arm=<pending seq>`（同一问只一次）。
 *
 * 缺函数时**不抛**：探针头部按名字取口，红落在断言上（不是加载期 ReferenceError）。
 * 但被直接调的入口（`poll` / `startSessionView` / `noteTableVisibility` / `armPendingClock`）
 * 如果不存在，本探针会直接失败——那也是"功能没写"的同一条红。
 */
const STATIC = "tools/sgs_web/static";

let clock = 1_700_000_000_000;
class FakeDate extends Date {
  static now() { return clock; }
}

const nodes = {
  "view-table": { hidden: false, innerHTML: "" },
  "t-log": { innerHTML: "" },
};
const documentShim = {
  hidden: false,
  getElementById: (id) => nodes[id] || null,
  addEventListener() {},
};
const state = {
  sessionId: null, cursor: -1, logSeq: 0, displaySeq: 0,
  view: null, liveView: null, playback: null, submitBusy: false,
  pendingClock: { seq: null, receivedAt: 0 },
  effectCards: [], revealedCards: [], narrative: [], logRecords: [],
};

const requests = [];
let apiImpl = async () => ({});
const context = vm.createContext({
  state,
  document: documentShim,
  $: (id) => nodes[id] || null,
  window: { setTimeout: () => 0, clearTimeout: () => {}, setInterval: () => 0 },
  Date: FakeDate,
  JSON, Object, Array, Number, String, Math, console,
  AbortController: class {
    constructor() { this.signal = {}; this.aborted = false; }
    abort() {
      this.aborted = true;
      if (Array.isArray(context.__aborts)) context.__aborts.push(this);
    }
  },
  api: (url, options) => {
    requests.push({ url, signal: options ? options.signal : undefined });
    return apiImpl(url, options);
  },
  setAskChoice: (text) => { context.__asked.push(String(text)); },
  showPageNotice: () => {},
  // pending.js 里那个常量（真页面里所有经典脚本共享全局词法环境；探针只补这一个名字）。
  ASK_CHOICE_VERDICT_TTL_MS: 8000,
});
context.__aborts = [];
context.__asked = [];
context.globalThis = context;
vm.runInContext(
  readFileSync(`${STATIC}/session.js`, "utf8"),
  context,
  { filename: "session.js" },
);
vm.runInContext(`
  globalThis.__probe = {
    poll: typeof poll === "function" ? poll : null,
    fetchView: typeof fetchView === "function" ? fetchView : null,
    startSessionView: typeof startSessionView === "function" ? startSessionView : null,
    noteTableVisibility: typeof noteTableVisibility === "function" ? noteTableVisibility : null,
    tableIsVisible: typeof tableIsVisible === "function" ? tableIsVisible : null,
    announcePendingTimeouts:
      typeof announcePendingTimeouts === "function" ? announcePendingTimeouts : null,
  };
  globalThis.__applied = 0;
  /* 回放 / 重绘 / 倒计时全部换空实现：本探针只读"哪条路被走到"与"时钟锚点在哪"。
   * 于是旧回包若漏过守卫，applyView 会被**记账**而不是先撞进 DOM 垫片抛错。 */
  globalThis.applyView = () => { globalThis.__applied += 1; };
  globalThis.renderCountdown = () => false;
  globalThis.renderTable = () => {};
  globalThis.renderPending = () => {};
  globalThis.show = () => {};
  globalThis.flushPlayback = () => {};
`, context);

const run = (code) => vm.runInContext(code, context);
const result = {};

/* ① 旧局回包：会话号守卫必须就地丢弃。 */
apiImpl = async () => ({
  session_id: "s-old",
  cursor: 99,
  log_seq: 7,
  timeout_seconds: 60,
  snapshot: { players: [] },
  pending: { seq: 4, actor: 0, kind: "PLAY_PHASE" },
  records: [{ seq: 90, kind: "delta", delta_type: "hp_change", seat: 1, before: 4, after: 3 }],
});
result.stale = await run(`(async () => {
  state.sessionId = "s-new";
  state.cursor = 3;
  state.logSeq = 2;
  state.displaySeq = 0;
  state.playback = null;
  state.submitBusy = false;
  state.view = {
    session_id: "s-new", cursor: 3, pending: null, snapshot: { players: [] },
  };
  globalThis.__applied = 0;
  const before = state.view;
  await poll();
  return {
    applied: globalThis.__applied,
    viewSame: state.view === before,
    cursor: state.cursor,
    logSeq: state.logSeq,
    playback: state.playback,
  };
})()`);

/* ①b 换局：在飞的旧请求要被 abort 掉。 */
apiImpl = async () => ({
  session_id: "s-old", cursor: 5, log_seq: 3, snapshot: { players: [] }, records: [],
});
await run("fetchView().catch(() => {})");
result.abort = await run(`(() => {
  const before = globalThis.__aborts.length;
  startSessionView({
    session_id: "s-newer", cursor: -1, log_seq: 0, records: [], snapshot: { players: [] },
  });
  return {
    aborted: globalThis.__aborts.length - before,
    sessionId: state.sessionId,
    applied: globalThis.__applied,
  };
})()`);

/* ② 离开牌桌 90 秒再回来：本地锚点后推 / 第一次 GET 带 paused_ms（只带一次）。 */
const pauseView = {
  session_id: "s-pause",
  human_seat: 0,
  timeout_seconds: 60,
  pending: { seq: 7, actor: 0, kind: "PLAY_PHASE" },
  snapshot: { players: [] },
};
apiImpl = async () => ({
  session_id: "s-pause", cursor: 3, log_seq: 2, timeout_seconds: 60,
  pending: { seq: 7, actor: 0, kind: "PLAY_PHASE" }, snapshot: { players: [] }, records: [],
});
result.pause = {};
result.pause.remainBefore = run(`(() => {
  state.sessionId = "s-pause";
  state.view = ${JSON.stringify(pauseView)};
  state.cursor = 3;
  state.logSeq = 2;
  state.displaySeq = 0;
  state.playback = null;
  state.submitBusy = false;
  state.pendingClock = { seq: 7, receivedAt: Date.now() };
  document.getElementById("view-table").hidden = true;
  noteTableVisibility();
  return 60 - (Date.now() - state.pendingClock.receivedAt) / 1000;
})()`);
clock += 90000;
/* 清空请求账：从"回桌"这一刻起数——`noteTableVisibility` 补发的 arm 就是回来后
 * **第一次**取增量（它同时带 `paused_ms` 与 `arm`）。 */
requests.length = 0;
const resumed = run(`(() => {
  document.getElementById("view-table").hidden = false;
  noteTableVisibility();
  return {
    remainAfter: 60 - (Date.now() - state.pendingClock.receivedAt) / 1000,
    receivedAt: state.pendingClock.receivedAt,
  };
})()`);
result.pause.remainAfter = resumed.remainAfter;
result.pause.receivedAt = resumed.receivedAt;
const firstCount = requests.length;
result.pause.firstUrl = firstCount ? requests[0].url : null;
await run("fetchView().catch(() => {})");
result.pause.secondUrl = requests.length > firstCount ? requests[firstCount].url : null;

/* ③ 代答告知的**读取方**：侧车日志的 timeout 条目 → 提示区那句话（真 session.js）。 */
result.announce = run(`(() => {
  globalThis.__asked.length = 0;
  announcePendingTimeouts([
    { kind: "refresh", detail: {} },
    { kind: "timeout", detail: { text: "已代为结束出牌阶段" } },
  ]);
  return globalThis.__asked.slice();
})()`);

/* ④ arm：面板上屏（`commitView` 末尾）补一次带 `arm=<pending seq>` 的 GET。 */
requests.length = 0;
run(`(() => {
  state.sessionId = "s-pause";
  state.view = {
    session_id: "s-pause",
    human_seat: 0,
    timeout_seconds: 60,
    pending: { seq: 8, actor: 0, kind: "PLAY_PHASE" },
    snapshot: { players: [] },
  };
  state.pendingClock = { seq: 8, receivedAt: Date.now() };
  document.getElementById("view-table").hidden = false;
  armPendingClock(state.view);
})()`);
result.arm = requests.map((request) => request.url);

process.stdout.write(JSON.stringify(result));
"""


def _run_clock_probe() -> dict[str, object]:
    """把**真的** `session.js` 跑起来：旧局回包守卫 / 换局中止 / 离开牌桌冻结（票 05）。

    与 `_run_playback_probe` 同姿态（临时文件 + node），缺点清单也同一条：探针源码住本文件，
    因为这一条要的垫片（可控时钟 + 记录型 `api` + `AbortController`）别的探针没有。
    """
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "clock_probe.mjs"
        probe.write_text(_CLOCK_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"时钟探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_query_clock_starts_when_the_panel_is_shown() -> None:
    """R13：时限从**面板出现在玩家眼前**起算，不是从服务端生成响应那一刻。

    长批（176 条记录 ≈ 整批回放时长）之后，玩家拿到询问时服务端的戳已经旧得超过时限；
    客户端在面板上屏后补一次 ``GET …&arm=<pending_seq>``，服务端把这一问的起点重打到
    ``monotonic()``（**同一询问只打一次**，否则每次轮询都在重置倒计时）。验收：面板出现后
    仍有 ≥ 8 秒可操作、且不误代答（改前：这一份 GET 进来就先被 ``expire_if_due`` 代答）。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session, first = _long_batch_session(registry)
    pending_seq = first["pending"]["seq"]
    assert session.pending_since is not None

    # 客户端回放这一批要 100ms/条：面板出现时服务端已经扣掉了**整批**时长。
    session.pending_since -= 10.5
    path = (
        f"/api/sessions/{session.session_id}?after={first['cursor']}"
        f"&logs={first['log_seq']}&arm={pending_seq}"
    )
    status, armed = _get_with_the_real_handler(registry, path, quiet=True)
    assert status == 200
    assert armed["pending"]["seq"] == pending_seq, "arm 不许换掉当前询问"
    assert session.timeouts == 0, "面板刚上屏，不许代答（改前：长批一出现就过期）"
    remaining = session.timeout_seconds - (time.monotonic() - session.pending_since)
    assert remaining >= 8.0, f"面板出现后至少还要有 8 秒可操作，实际剩 {remaining:.2f}s"

    # 幂等：同一询问的第二次 arm 不许把起点再往后推。
    stamped = session.pending_since
    _get_with_the_real_handler(registry, path, quiet=True)
    assert session.pending_since == stamped, "同一 pending_seq 只 arm 一次"
    assert session.timeouts == 0

    # 客户端那一半（真 `session.js`）：面板上屏后补一次 `arm=<pending seq>`，一次询问一次。
    arm_urls = _run_clock_probe()["arm"]
    assert len(arm_urls) == 1 and "arm=8" in arm_urls[0], (
        f"面板上屏要补一次 arm（同一问只一次），实际 {arm_urls}"
    )


def test_a_stale_poll_from_the_previous_session_is_dropped() -> None:
    """R14②③：换局之后**旧会话的回包**不许落到新牌桌上（"嗖的一下过完上一局"）。

    判据跑真的 `session.js`：换局（`startSessionView`）先 ``abort()`` 在飞的旧请求；
    万一旧回包还是回来了（浏览器不支持 abort / 回包已在路上），轮询的**会话号守卫**就地
    丢弃——`applyView` 一次都不跑、`state.view` / 游标原样、不进回放。
    """
    probe = _run_clock_probe()
    stale = probe["stale"]
    assert stale["applied"] == 0, (
        f"旧会话的回包不许进 applyView（会发生整批回放），实际调了 {stale['applied']} 次"
    )
    assert stale["viewSame"] is True, "旧回包不许换掉 state.view"
    assert stale["cursor"] == 3 and stale["logSeq"] == 2, (
        f"旧回包的游标更不许写进新局（cursor={stale['cursor']} log={stale['logSeq']}）"
    )
    assert stale["playback"] is None, "旧回包不许起回放"
    abort = probe["abort"]
    assert abort["aborted"] >= 1, "换局要 abort 在飞的旧请求（AbortController）"
    assert abort["sessionId"] == "s-newer"


def test_leaving_the_table_pauses_the_clock_and_resuming_keeps_the_remaining_time() -> None:
    """R14④ / Q15=A：离开牌桌 = 冻结——离开前剩多少，回来还是多少。

    两条判据一起钉：
    - **服务端**：``GET …&paused_ms=90000`` 把 ``pending_since`` 往后推同样的量（接入层
      唯一改动），且这次校正必须发生在 ``advance_clock`` 的超时判定**之前**——离开 90 秒
      之后原始时钟早已过期（这里把戳拨到 95 秒前），先代答再校正就等于没校正；
    - **客户端**（真 `session.js`）：回来时把本地倒计时锚点后推同样的量（剩余秒数冻结），
      并让**下一次**取增量带 ``paused_ms``（只带一次）。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session, first = _long_batch_session(registry)
    pending_seq = first["pending"]["seq"]
    assert session.pending_since is not None

    # 离开前已经想过 5 秒（10 秒时限）；离开 90 秒 ⇒ 服务端看到的原始时钟是 95 秒前。
    session.pending_since -= 95.0
    path = (
        f"/api/sessions/{session.session_id}?after={first['cursor']}"
        f"&logs={first['log_seq']}&paused_ms=90000"
    )
    status, resumed = _get_with_the_real_handler(registry, path, quiet=True)
    assert status == 200
    assert resumed["pending"]["seq"] == pending_seq, "离开再回来，这一问必须还在"
    assert session.timeouts == 0, "离开牌桌的 90 秒不算思考时间"
    remaining = session.timeout_seconds - (time.monotonic() - session.pending_since)
    assert 4.5 <= remaining <= 5.2, f"回来时的剩余秒数要与离开前一致（≈5s），实际 {remaining:.2f}s"

    pause = _run_clock_probe()["pause"]
    assert abs(pause["remainBefore"] - pause["remainAfter"]) < 0.01, (
        f"客户端锚点要冻结：离开前 {pause['remainBefore']:.3f}s → 回来后 "
        f"{pause['remainAfter']:.3f}s"
    )
    assert pause["firstUrl"] is not None and "paused_ms=90000" in pause["firstUrl"], (
        f"回桌后的**第一次**取增量要上报离开时长：{pause['firstUrl']}"
    )
    assert pause["secondUrl"] is not None and "paused_ms" not in pause["secondUrl"], (
        f"paused_ms 只上报一次，后续请求不许再带：{pause['secondUrl']}"
    )


def test_the_timeout_answer_is_announced_to_the_player() -> None:
    """R13 的"代答必须显式告知"：侧车日志的 ``timeout`` 条目带上给玩家看的那句话。

    文案**只有一份**：``prompt_display.default_label``（"超时将自动…"）→
    ``timeout_notice`` 换首段（"已代为…"）。前端只渲染下发值，不自己拼第二份动词表。
    代答本身仍不进记录流（ADR-012；``test_a_timeout_touches_the_session_log_but_not_the_journal``
    是那一半的既有锚）。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session, first = _long_batch_session(registry)
    pending = session.pending
    assert pending is not None
    expected_label = prompt_display(pending)["default_label"]
    assert expected_label == "超时将自动结束出牌阶段", (
        f"前置：长批夹具的第一问是出牌阶段、兜底是 EndPhase；实际 {expected_label!r}"
    )

    assert session.pending_since is not None
    session.pending_since -= 11.0
    status, body = _get_with_the_real_handler(
        registry,
        f"/api/sessions/{session.session_id}?after={first['cursor']}&logs={first['log_seq']}",
        quiet=True,
    )
    assert status == 200
    assert session.timeouts == 1, "到时限的那一次取增量必须代答"
    entries = [entry for entry in body["session_log"] if entry["kind"] == "timeout"]
    assert entries, "代答事实必须随视图下发（侧车日志通道）"
    detail = entries[-1]["detail"]
    assert detail["label"] == expected_label, "label 必须来自 prompt_display（文案单源）"
    assert detail["text"] == "已代为结束出牌阶段", (
        f"视图里要带出给玩家看的那句话，实际 {detail.get('text')!r}"
    )
    assert detail["answered"] == "EndPhase", "兜底仍是 EndPhase（Q13 不改）"

    # **读取方**：前端把 detail.text 原样写到提示区（不自己拼第二份动词表）。
    announce = _run_clock_probe()["announce"]
    assert announce == ["已代为结束出牌阶段"], (
        f"前端要把服务端下发的 text 原样告知玩家，实际 {announce!r}"
    )


# ---------------------------------------------------------------------------
# 5. 可见面：不泄露（票 03；判据 2）
# ---------------------------------------------------------------------------


def test_the_snapshot_never_exposes_other_hands_or_hidden_identity() -> None:
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=5)
    snapshot = visible_snapshot(session)

    assert snapshot["seat"] == session.human_seat
    assert "self_hand" in snapshot and snapshot["self_hand"], "自己的手牌必须可见"
    lord = next((p["seat"] for p in snapshot["players"] if p["identity"] == "lord"), None)
    for player in snapshot["players"]:
        if player["seat"] == session.human_seat:
            continue
        assert "self_hand" not in player
        # 票 09：``hand_limit`` 是**允许字段**（对照 ``hand_count``）——「手牌：N/上限」这句
        # 读数要显示给所有人。它只由公开事实（体力值 → 替换链 → 一次性加式）派生，没有隐藏
        # 牌面信息，故不是新的泄露通道；这里显式允许，免得后来者把它当成"对手多了一个数"。
        assert isinstance(player.get("hand_limit"), int), (
            f"对手载荷应带公开派生的手牌上限：{player}"
        )
        if player["alive"] and player["seat"] != lord:
            assert player["identity"] is None, f"存活非主公的身份不得可见：{player}"
    assert isinstance(snapshot["deck_count"], int)
    assert "deck" not in snapshot, "牌堆只能给数量，不能给顺序"


def test_the_human_seat_learns_its_own_identity() -> None:
    session = Session(seed=67, ai="random", timeout_seconds=None, player_count=5)
    snapshot = visible_snapshot(session)
    me = next(p for p in snapshot["players"] if p["seat"] == session.human_seat)

    assert me["identity"] is not None, "自己的身份必须可见"


def test_the_snapshot_reveals_every_identity_once_the_game_is_over() -> None:
    """终局亮身份（用户 2026-11-23 直接提）：**局中**一个未知座位都不露，打完全亮。

    判据分两层，盯的是同一条不泄露纪律的两面：

    - **局中**：开局快照里至少有一个「存活且身份为 None」的座位（夹具自检——没有未知座位
      这条用例就什么也没测到）；
    - **终局**：`session.engine.finished` 之后，每个座位的 `identity` / `identity_label`
      都非空，且**逐席等于引擎真值**（不是随便填了个非空就算）。

    亮身份的落点是**网页快照**（`visible_snapshot`），不是 `project()`：记录流与
    `identity_deal` / `identity_reveal` 的逐条亮身份一字不动 ⇒ 回放与金录像零字节变化。
    """
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=5)
    opening = visible_snapshot(session)
    assert any(
        player["identity"] is None and player["alive"] for player in opening["players"]
    ), "夹具失效：开局就没有未知座位（这一条要盯的正是『局中不露』）"

    _play_to_end(session)

    assert session.finished, "驱动没把这一局走完"
    payload = visible_snapshot(session)
    for player in payload["players"]:
        # 2~8 人身份局的四值（主公 / 忠臣 / 反贼 / 内奸）；`None` 不算过。
        assert player["identity"] in {"lord", "loyalist", "rebel", "renegade"}, player
        assert player["identity_label"] in {"主公", "忠臣", "反贼", "内奸"}, player
    truth = {
        player.seat: player.identity.value
        for player in session.engine.state.players
        if player.identity is not None
    }
    assert {player["seat"]: player["identity"] for player in payload["players"]} == truth, (
        "亮出来的身份必须逐席等于引擎真值"
    )


def test_non_human_queries_are_redacted_in_the_wire_form() -> None:
    """下发的 ``query`` 记录**不带**视角与候选：别人的视角是泄露面（地图 D8）。"""
    session = Session(seed=71, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    payloads = [visible_record(r) for r in session.records()]

    queries = [p for p in payloads if p is not None and p["kind"] == "query"]
    assert queries, "记录流里应当有询问"
    for payload in queries:
        assert "view" not in payload["query"], "询问记录不得带视角"
        assert "legal_actions" not in payload["query"], "询问记录不得带候选"


def test_the_pending_query_carries_the_candidates_for_the_human_seat() -> None:
    """人类座位需要的那一份候选单独给（前端只 pick，不自己拼 Action）。"""
    session = Session(seed=73, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    payload = pending_payload(session)

    assert payload is not None
    assert payload["actor"] == session.human_seat
    assert payload["legal_actions"], "挂起的那一条必须带候选"
    assert all(a["answers_seq"] == payload["seq"] for a in payload["legal_actions"])


# ---------------------------------------------------------------------------
# 5b. 候选索引：与合法行动集合**同源**（票 02 的四不变量 ①②）
# ---------------------------------------------------------------------------


def test_the_respond_query_carries_no_second_target_stage() -> None:
    """``RESPOND`` 询问体**不带** ``use_targets`` / ``mode``：借刀杀人恒单阶段（spec D11）。

    引擎内部确实有这两个东西（``RespondContext``），但它们只用于**生成候选**——
    官方"使用者选 An 的同时选 An 使用【杀】的合法目标 Bn"已经被烘进候选
    （``UseCard{杀, targets=(Bn,)}``），故线上没有第二阶段可问。
    这条断言防的是"顺手把 ``use_targets`` 也下发"：那会让界面长出一次多余的目标选择。

    **样本量（票 03，2026-11-02）**：【蛊惑】进了**无懈**与**濒死求【桃】**两扇窗口的候选后，
    seed 31 的随机路径提前分出生死（175 → 55 步、RESPOND 94 → 26 次），两条种子的合计因此
    从 106 掉到 38，低于下面的 50。按 `CODING_STANDARDS.md` §5 **加样本、不降阈值**：补 seed
    43（它含移动版于吉，顺带覆盖本票新增的提供者路径，单种 90 次），合计 128（≈ 2.5× 阈值）。

    **样本量（票 05，2026-11-11）**：网页会话缺省 **ON** 之后，人类座位自己的 RESPOND 询问
    从每局几十条掉到个位数——空手座位不再被问（本票的报障就是这个）。取样因此改从
    **记录流**读：每个座位的 RESPOND 询问都在里面（同一份 `RespondQuery` 模型，形状与下发
    面一致），三颗种子合计 89 次（≈ 1.8× 阈值）；阈值一个字不降。

    **样本量（势桓阶进池，2026-12-23）**：启用池 183 → 184 个版本后，31 / 37 / 43 三颗
    的 RESPOND 合计落到 49（低于 50）。按同一条 `CODING_STANDARDS.md` §5 加样本、不降
    阈值、不动旧种子：补 seed 15（单种 80 次），四颗合计 129 次。
    """
    checked = 0
    for seed in (31, 37, 43, 15):
        session = Session(seed=seed, ai="random", timeout_seconds=None, player_count=8)
        guard = 0
        while not session.finished and guard < 400:
            guard += 1
            if session.pending is None:
                session.drive()  # 五谷逐目标暂停（票 19）：没有挂起也要接着驱动
                continue
            session.submit_answer(session.pending.legal_actions[0])
        for record in session.records():
            if getattr(record, "kind", None) != "query":
                continue
            query = record.query
            if str(query.kind) != "RESPOND":
                continue
            checked += 1
            payload = query.model_dump(mode="json")
            assert "use_targets" not in payload, "RESPOND 询问不得带 use_targets（第二阶段不存在）"
            assert "mode" not in payload, "RESPOND 询问不得带 mode（候选里读得出是打出还是使用）"
    # 覆盖元断言：一条"逐条检查"的循环若一条都没检查到，它就是空转通过。
    assert checked >= 50, f"取样太少（只查到 {checked} 次 RESPOND），断言谈不上机械"


def test_the_candidate_index_is_derived_from_the_legal_actions() -> None:
    """候选索引是**索引**，不是第二份合法性：它算出的每个池、每组组合都能在候选里找到。

    判据（spec §四条不变量）：
    ① **池 ⊆ 候选**、**组合 ⊆ 候选**（每组组合都对应一条该牌的候选）；
    ② **候选 ⊆ 索引**（每条带牌的候选都进了某张牌的 ``combos``，不丢候选）。

    跨多个种子、多种人数跑局取样——一张牌的池会随存活人数与装备技能变化，
    单局取样会漏掉【方天画戟】那种"额定一组 + 追加一组"的形状。
    """
    checked = 0
    for seed in (11, 23, 37):
        for player_count in (2, 5, 8):
            session = Session(
                seed=seed, ai="random", timeout_seconds=None, player_count=player_count
            )
            guard = 0
            while not session.finished and guard < 400:
                guard += 1
                query = session.pending
                if query is None:
                    session.drive()  # 五谷逐目标暂停（票 19）：没有挂起也要接着驱动
                    continue
                index = candidate_index(query)
                payload = pending_payload(session)
                assert payload is not None
                # `legal_actions` 保持可回传（不带 display_*），`candidate_index(query)`
                # 是未装饰的纯索引 ⇒ 两边都是牌面事实，可以直接比。展示字段的补充由
                # `pending_payload` 单独做（`test_the_pending_payload_carries_display_fields...`）。

                # ② 候选 ⊆ 索引：每条带牌的候选都在索引里，且挂在**自己那张牌**下。
                #    重铸是独立 Action（M5-08b / D6），没有 targets，不贡献 combos。
                for action in payload["legal_actions"]:
                    card = action.get("card")
                    if card is None:
                        continue
                    entry = index.get(str(card["card_id"]))
                    assert entry is not None, f"{action['kind']} 的牌不在候选索引里"
                    assert entry["card"] == card, "索引里的牌面必须与候选里的是同一张"
                    if action["kind"] == "Reforge":
                        continue
                    assert action.get("targets", []) in entry["combos"], (
                        f"{card['name']} 的候选 targets={action.get('targets')} 不在 combos 里"
                    )

                # ① 池 / 组合 ⊆ 候选：索引里的每一组组合都能在候选里找到那一条
                by_card_and_targets = {
                    (str(action["card"]["card_id"]), tuple(action.get("targets", [])))
                    for action in payload["legal_actions"]
                    if action.get("card") is not None
                }
                for card_id, entry in index.items():
                    for combo in entry["combos"]:
                        assert (card_id, tuple(combo)) in by_card_and_targets, (
                            f"索引凭空多出一组组合：card_id={card_id} targets={combo}"
                        )
                    for seat in entry["pool"]:
                        assert any(seat in combo for combo in entry["combos"]), (
                            f"池里的座位 {seat} 不在任何组合里"
                        )
                    assert entry["min_targets"] <= entry["max_targets"]
                    sizes = {len(combo) for combo in entry["combos"]}
                    assert entry["min_targets"] == min(sizes)
                    assert entry["max_targets"] == max(sizes)
                    # 键名是**契约**：界面按 `card` / `pool` / `min_targets` / `max_targets` / `combos` /
                    # `self_only` 读；只断言"值算得对"而不断言键名，会让"界面读了一个不存在的键"
                    # 这类静默失配穿过全部测试（前端读不到只会退化，不会抛错）。
                    assert set(entry) == {
                        "card", "pool", "min_targets", "max_targets", "combos", "self_only",
                    }, f"候选索引的键集合变了：{sorted(entry)}；改键名必须同时改 app.js 的读法"
                    assert isinstance(entry["card"], dict) and "card_id" in entry["card"]
                    assert isinstance(entry["pool"], list)
                    assert isinstance(entry["combos"], list) and entry["combos"]
                    assert isinstance(entry["min_targets"], int)
                    assert isinstance(entry["max_targets"], int)
                    assert isinstance(entry["self_only"], bool)
                checked += 1
                session.submit_answer(query.legal_actions[0])

    assert checked > 200, f"取样太少（{checked} 次询问），断言谈不上机械"


def test_a_self_only_target_card_is_still_clickable_in_a_two_player_game() -> None:
    """【帷幕】把黑色 1–2 目标锦囊的池削到只剩使用者 ⇒ 索引不得把它标成"自用牌"。

    issue 19 的复现：2 人局（我 + 贾诩）的黑色【铁索连环】与【无中生有】在**形状上逐字
    相同**（``pool == [0]``、``combos == [[0]]``、``min == max == 1``）。只靠池形状，界面
    分不出"规则说只能对自己"与"这一问恰好只剩自己"，于是把前者的自己座位也当自用牌处理
    ——座位既不高亮也不接点击，牌点得亮却指定不了目标。故判据必须是服务端转发的**规则
    事实**：铁索 ``self_only is False``、【无中生有】``self_only is True``（共用同一个
    ``pool == [0]`` 的形状）。
    """
    from sgs.data import Color, load_content_pack

    pack = load_content_pack(deck_profile="standard_ex_160")
    iron = next(
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card.type == "iron_chain" and color_of_suit(card.suit) is Color.BLACK
    )
    exnihilo = next(
        card_id for card_id, card in enumerate(pack.deck.cards) if card.type == "ex_nihilo"
    )
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="jie_jushou_mobile", hp=3, hp_max=3, hand=(iron, exnihilo)),
            SeatSpec(hero="jiaxu_mobile"),
        ],
        deck=deck_excluding(pack, iron, exnihilo),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    query = _play_query(state)
    payload = pending_payload(query, human_seat=0)
    assert payload is not None
    assert any(
        action.get("kind") == "UseCard"
        and (action.get("card") or {}).get("card_id") == iron
        and action.get("targets") == [0]
        for action in payload["legal_actions"]
    ), "前提：引擎照旧给出「只对自己」的使用候选（引擎事实由 test_hero_lin 钉）"

    chain = payload["candidate_index"][str(iron)]
    self_card = payload["candidate_index"][str(exnihilo)]

    assert chain["pool"] == [0] and chain["combos"] == [[0]], "前提：帷幕削池 ⇒ 只剩自己"
    assert self_card["pool"] == [0] and self_card["combos"] == [[0]]
    assert (chain["min_targets"], chain["max_targets"]) == (1, 1)
    assert (self_card["min_targets"], self_card["max_targets"]) == (1, 1)
    assert chain["self_only"] is False, (
        "【铁索连环】不是自用牌：池剩自己只是【帷幕】削出来的结果，界面必须仍画可指定的座位"
    )
    assert self_card["self_only"] is True, "【无中生有】才是规则自用牌（保持不画座位高亮）"


def test_a_peach_for_another_dying_seat_is_not_marked_self_only() -> None:
    """`self_only` = "规则自用 **且** 这一问的目标就是使用者"：求桃别人时必须是 ``False``。

    【桃】的 ``TargetRule.self_only`` 为真，但濒死求桃的目标是**濒死者**。若把载荷读成裸的
    规则位（不求值目标），求桃窗口里濒死者的座位就会被当成"自用牌"而不画可选高亮——与
    issue 19 同一类"座位点不亮"，只是换了个场景。故这一面必须由**产品调用点**（真的
    ``legal_actions_for`` 求桃候选）钉住，而不是只写在注释里。
    """
    from sgs.effects import legal_actions_for

    pack = _context_pack()
    peach = cards_of_type(pack, "peach")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(peach,)), SeatSpec(hero="diaochan"), SeatSpec(hp=1)],
        deck=deck_excluding(pack, peach),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    query = PeachQuery(
        seq=1,
        actor=0,
        timing=Timing.NEAR_DEATH_AT,
        prompt="座位 2 处于濒死状态：是否对其使用【桃】？",
        legal_actions=tuple(
            legal_actions_for(state, 0, QueryKind.PEACH, answers_seq=1, dying=2)
        ),
        view=project(state, 0),
        dying=2,
    )
    entry = candidate_index(query)[str(peach)]

    assert entry["pool"] == [2] and entry["combos"] == [[2]], "前提：目标是濒死的座位 2"
    assert entry["self_only"] is False, (
        "【桃】的规则是自用牌，但这一问的目标是别人 ⇒ 不能标成 self_only（否则座位点不亮）"
    )


def test_the_candidate_index_for_a_halberd_borrowed_window_keeps_bn_in_every_combo() -> None:
    """W7-01：借刀窗口（方天 + 最后一张手牌【杀】）的索引 = 1..3 目标，且 combo 恒含 Bn。

    界面据 ``min_targets`` / ``max_targets`` 说"还要选几个"、据 ``combos`` 判提交可否；
    Bn **不需要**第二个协议字段：它已经写在每一组组合里（W7 spec §3.6 / 评审 S10）。
    """
    from sgs.effects import legal_actions_for
    from sgs.state import QueryKind, RespondContext, RespondMode

    pack = _context_pack()
    borrowed = cards_of_type(pack, "borrowed_sword")[0]
    slash = cards_of_type(pack, "slash")[0]
    halberd = cards_of_type(pack, "halberd")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(slash,), equip=(halberd,)),
            SeatSpec(),
            SeatSpec(),
        ],
        turn_seat=0,
    )
    query = RespondQuery(
        seq=1,
        actor=1,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="【借刀杀人】：对 1 号位使用【杀】，或交出武器。",
        legal_actions=legal_actions_for(
            state,
            1,
            QueryKind.RESPOND,
            answers_seq=1,
            payload=RespondContext(
                cause=WindowCause.BORROWED_SWORD,
                required="slash",
                mode=RespondMode.USE,
                use_targets=(0,),
            ),
        ),
        view=project(state, 1),
        cause=WindowCause.BORROWED_SWORD,
        required="slash",
        target=1,
    )

    entry = candidate_index(query)[str(slash)]

    assert entry["min_targets"] == 1, "额定 1 目标"
    assert entry["max_targets"] == 3, "方天在最后一张手牌时放宽到 3"
    assert all(0 in combo for combo in entry["combos"]), "每一组组合都含 Bn（借刀指定的目标）"
    assert {len(combo) for combo in entry["combos"]} == {1, 2, 3}, "1 / 2 / 3 目标的组合都在"
    assert entry["pool"] == [0, 2, 3], "池是完整的 check_targets 池（含额外目标）"


# ---------------------------------------------------------------------------
# 5c. 转化来源索引（报障 4）：点【闪】要命中"当【杀】"的那条虚拟候选
# ---------------------------------------------------------------------------


def _play_query(state, seat: int = 0):
    """人为局面上的一个 ``PLAY_PHASE`` 询问（只为 ``build_skills`` / ``virtual_index`` 取样）。"""
    from sgs.effects import legal_actions_for
    from sgs.state import PlayPhaseQuery, QueryKind as _QueryKind

    return PlayPhaseQuery(
        seq=1,
        actor=seat,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="",
        legal_actions=legal_actions_for(state, seat, _QueryKind.PLAY_PHASE, answers_seq=1),
        view=project(state, seat),
    )


def test_the_virtual_index_aliases_a_conversion_source_to_its_virtual_card() -> None:
    """【龙胆】的【闪】→【杀】：界面按**实体【闪】**的 id 读得到那条虚拟候选。

    不建这份别名，玩家点【闪】时按实体 id 查候选索引必然查空 ——【闪】被画成"用不出"，
    这正是报障 4 截图里那张灰掉的【闪】。
    """
    from sgs_web.projection import virtual_index

    pack = _context_pack()
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(dodge,), hero="zhaoyun"), SeatSpec(hand=())],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    query = _play_query(engine.state)

    aliases = virtual_index(query, engine.state)[str(dodge)]

    assert len(aliases) == 1, "单来源转化：这张【闪】此刻只产出一张虚拟牌"
    assert aliases[0]["skill_ids"] == ["hero.zhaoyun.longdan"]
    entry = candidate_index(query)[str(aliases[0]["card_id"])]
    assert entry["card"]["type"] == "slash", "别名指向的是那张虚拟【杀】"
    assert entry["card"]["virtual_sources"] == [dodge], "虚拟牌的来源就是这张实体牌"


def test_the_pending_payload_carries_the_virtual_source_index() -> None:
    """跨线契约：``pending_payload`` 必须下发 ``virtual_index``（否则前端读不到）。"""
    # sp5-mayunlu-panjun 票 01 / 02：旧种子 20261012 构造后没有停在任何询问上（五谷暂停），
    # 换到 20261018（同一判据：构造后停在人类第一问）。
    session = Session(seed=20261018, ai="random", timeout_seconds=None, player_count=8)

    payload = pending_payload(session)

    assert payload is not None
    assert "virtual_index" in payload
    assert isinstance(payload["virtual_index"], dict)


def test_rende_skill_entry_is_server_driven_not_manual() -> None:
    """票 05 / W4-2：【仁德】走预发动清单 ⇒ 界面**没有**手选模式（``ui.manual`` 已删除）。

    "多选手牌 → 点武将"由清单的两步表达；可用性来自 ``preactivations``（这条合成询问
    没带清单 ⇒ 退回骨架候选的成员判定）。
    """
    from types import SimpleNamespace

    pack = _context_pack()
    hand = (*cards_of_type(pack, "slash")[:2], cards_of_type(pack, "dodge")[0])
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=hand, hero="liubei"), SeatSpec(hand=())],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, pending=_play_query(engine.state, 0))

    entry = next(
        item for item in build_skills(session, 0) if item["skill_id"] == "hero.liubei.rende"
    )

    assert entry["available"] is True, "骨架候选仍在出牌阶段池里（技能按钮可点）"
    assert entry["preactivated"] is True, "已翻预发动：界面走清单入口"
    assert "manual" not in entry["ui"], "手选模式已删除（没有生产者）"
    assert entry["ui"]["requirement"] == "交给一名其他角色任意张手牌"


def test_longdan_skill_entry_lists_the_convertible_source_cards() -> None:
    """报障 4：转牌没有 ``ActivateSkill`` 候选，界面靠 ``ui.convert_sources`` 让按钮点得动。"""
    from types import SimpleNamespace

    pack = _context_pack()
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(dodge,), hero="zhaoyun"), SeatSpec(hand=())],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, pending=_play_query(engine.state, 0))

    entry = next(
        item for item in build_skills(session, 0) if item["skill_id"] == "hero.zhaoyun.longdan"
    )

    assert entry["available"] is False, "转牌不是 ActivateSkill 候选"
    assert entry["ui"]["convert_sources"] == [dodge], "这张【闪】此刻当【杀】"


def _provide_query(engine, *, actor: int = 0, type_id: str = "slash"):
    """人为局面上的一个「提供一张 B」询问（票 14）：面取自引擎的同一个 ``provide_face``。"""
    from sgs.skills.flow import provide_face

    slots, _ = provide_face(engine.state, actor, type_id, (Zone.HAND,))
    return SelectCardsQuery(
        seq=1,
        actor=actor,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt=f"提供一张【{type_id}】继续使用（目标不变；可发动转化技）",
        legal_actions=(),
        view=project(engine.state, actor),
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1)),
        slots=slots,
        provide_type=type_id,
    )


def test_the_pending_payload_carries_the_provide_type() -> None:
    """票 14：``pending_payload`` 必须**显式**下发 ``provide_type``。

    它**不在** ``SELECT_CARDS`` 的记录流里（``exclude=True``，既有 Golden Replay 一字不改），
    故界面只能从这份显式载荷读到"这一步是提供一张 B"。丢了它，前端就退回新开选择面——
    正是用户实机报障的"界面套娃"。
    """
    pack = _context_pack()
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(dodge,), hero="zhaoyun"), SeatSpec(hand=())],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    query = _provide_query(engine)

    payload = pending_payload(query)

    assert payload is not None
    assert payload["provide_type"] == "slash"
    assert "provide_type" not in query.model_dump(mode="json"), "不进记录流"


def test_the_virtual_index_reads_the_provide_faces_slots() -> None:
    """票 14：「提供一张 B」的虚拟 B 只在 ``slots`` 上（候选只有面内位置）。

    ``virtual_index`` 必须把槽上的来源实体牌（【龙胆】的【闪】）映射到那张虚拟【杀】，
    否则【青龙】追问时【龙胆】的技能按钮点不亮（"待答期间技能栏仍可点"这条验收会红）。
    """
    from sgs_web.projection import virtual_index

    pack = _context_pack()
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(dodge,), hero="zhaoyun"), SeatSpec(hand=())],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    query = _provide_query(engine)

    aliases = virtual_index(query, engine.state)

    assert list(aliases) == [str(dodge)], "面上那张虚拟【杀】的来源就是这张【闪】"
    assert aliases[str(dodge)][0]["skill_ids"] == ["hero.zhaoyun.longdan"]
    assert aliases[str(dodge)][0]["card_id"] < 0, "别名指向的是虚拟牌（没有实体 id）"


def test_the_provide_window_lists_the_conversion_skill_hint() -> None:
    """票 14：``skill_hints`` 也要读到**选择面槽位**上的虚拟 B。

    只看候选时，"提供一张 B"的窗口列不出【龙胆】/【武圣】的文案——玩家就不知道
    这一步还能发动转化技（用户口径"青龙追问时再点龙胆"）。
    """
    pack = _context_pack()
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(dodge,), hero="zhaoyun"), SeatSpec(hand=())],
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    query = _provide_query(engine)

    context = query_context(engine, query)

    hints = {hint["skill_id"]: hint for hint in context["skill_hints"]}
    assert "hero.zhaoyun.longdan" in hints, f"提供面里的虚拟【杀】没归到【龙胆】：{hints}"
    # 【龙胆】两个方向共用一条 `SkillDef`，requirement 是两条声明用"；"并起来的。
    assert "选择1张【闪】当【杀】使用或打出" in hints["hero.zhaoyun.longdan"]["requirement"]


# ---------------------------------------------------------------------------
# 5c. 询问窗口的"谁对谁做了什么"（本轮报障）
# ---------------------------------------------------------------------------


_CONTEXT_PACK = None


def _context_pack():
    """标准牌堆（惰性加载，避免模块导入期就建表）。"""
    global _CONTEXT_PACK
    if _CONTEXT_PACK is None:
        from sgs.data import load_content_pack

        _CONTEXT_PACK = load_content_pack(deck_profile="standard_108")
    return _CONTEXT_PACK


# ---------------------------------------------------------------------------
# 合成帧的**窄写方**键表（retro-2 S2）
#
# 教训：票 12 修的硬违规——`projection._step_requirement` 读 `frame.data["skill_id"]`，
# 而**被动帧（DAMAGE / USE）从不写它**（派发环写的是 `running_skill`）；合成用例却把这个
# 引擎不写的键注进了帧，于是 6 条断言全绿（`CODING_STANDARDS.md` §1 的 M4 同型错）。
#
# 表只收**有窄写方**的键：值 = 真的会写它的帧类型（写方见括注）。表外键一律放行——
# `frame.data` 是开放字典，技能自己会写一堆私有键（`liuli_used` / `yiji_seen:0` …），
# 全量枚举只会 drift。本表只回答一个问题：**这个键属于这一类帧吗**。
# ---------------------------------------------------------------------------
_KIND_SPECIFIC_KEYS: dict[str, frozenset[FrameKind]] = {
    # SKILL 帧（`engine/game.py` 的 SKILL 路径）与 JUDGE 帧（改判）写它；其余帧想让投影
    # 认领技能，走的是派发环写的 `running_skill`（`catalog._dispatch`）。
    "skill_id": frozenset({FrameKind.SKILL, FrameKind.JUDGE}),
}


def _context_fixture(seats, *, frame_kind, frame_data):
    """只有"一个栈顶帧"的最小引擎面：:func:`query_context` 只读 ``state`` 与 ``stack``。

    ``frame_data`` 可以是 dict，也可以是 ``state -> dict``（取 ``CardRef`` 需要先有 state）。

    **合成帧必须与引擎的写入面同源**（retro-2 S2）：窄写方的键（见
    :data:`_KIND_SPECIFIC_KEYS`）出现在不写它的帧类型上时**直接抛**，不让断言在假形状上变绿。
    断"读取方真的读到了"的测试走**真会话**，样板见
    :func:`test_a_real_session_reaches_the_yiji_card_step_wording`。
    """
    from types import SimpleNamespace

    state = build_state(pack=_context_pack(), seats=seats)
    data = frame_data(state) if callable(frame_data) else dict(frame_data)
    for key, kinds in _KIND_SPECIFIC_KEYS.items():
        if key in data and frame_kind not in kinds:
            allowed = " / ".join(sorted(kind.value for kind in kinds))
            raise AssertionError(
                f"合成帧注入了引擎不写的键：{key!r} 只由 {allowed} 帧写，"
                f"而这里是 {frame_kind.value} 帧（被动帧的技能归属走 running_skill）。"
                "—— 断'读取方读到了'的测试必须走真实形状（retro-2 S2 / CODING_STANDARDS §6）。"
            )
    stack = ResolutionStack()
    stack.push(Frame(kind=frame_kind, data=data))
    return SimpleNamespace(state=state, stack=stack), state


def test_query_context_names_the_skill_and_its_owner() -> None:
    """【遗计】的询问窗口要写得出"1号位郭嘉对1号位郭嘉使用遗计"。

    技能询问（``SKILL_ACTIVATION`` / ``SELECT_OPTION``）没有"使用的牌"，名字来自
    ``skill_id``（可能是 ``hero.guojia.yiji`` 这样的命名空间 id，也可能是
    ``yiji:give:0:0`` 这样的合成键）；作用者是技能持有者（= 询问的 actor），
    目标也是他自己——这就是报障给的样例形状。
    """
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(hero="guojia")],
        frame_kind=FrameKind.DAMAGE,
        frame_data={"target": 1, "source": 0, "targets": (1,)},
    )
    query = SelectOptionQuery(
        seq=1,
        actor=1,
        timing=Timing.DAMAGE_AFTER_TAKE,
        prompt="请选择一项。",
        legal_actions=(),
        view=project(state, 1),
        skill_id="yiji:give:0:0",
        options=("seat:0", "seat:1"),
    )

    context = query_context(engine, query)

    assert context is not None
    assert context["label"] == "1号位郭嘉对1号位郭嘉使用遗计", context
    assert context["name"] == "遗计"
    assert context["targets"] == [1]
    # 合成键要能查回技能定义；票 11 起"给谁"步还有自己的逐步文案（键 = 剥掉 ``:<点>:<轮>``
    # 后的 ``give``），故这里读到的已是那一步的问法，而不是一句话的 summary。
    assert context["requirement"] == "选择将这些牌交给哪名角色", "合成键要能查回技能定义"


def test_the_rejudge_window_links_guicai_by_the_shared_requirement_text() -> None:
    """U2-04：提示区技能组靠「这一步的 requirement = 技能声明的 requirement」认出【鬼才】。

    改判窗口是 ``RESPOND`` / ``REJUDGE``：候选是 ``SubstituteJudgeCard``（没有
    ``ActivateSkill``、也不是打出），故底部技能区的 ``available`` 判据看不见它。前端因此只做一次
    **服务端字符串相等**——两条都是声明面的"需要做什么"。这个测试走**真的判定帧**
    （座位 0 的【乐不思蜀】判定 → 座位 1 的司马懿被问改判），把那份相等钉住：改任一句
    都红，提示区的鬼才入口不会静默消失（它不是合法性判据）。
    """
    from types import SimpleNamespace

    pack = _context_pack()
    indulgence = cards_of_type(pack, "indulgence")[0]
    hand = cards_of_type(pack, "slash")[0]
    judge_card = next(
        card_id for card_id in range(len(pack.deck.cards)) if card_id not in {indulgence, hand}
    )
    deck = (
        judge_card,
        *(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {indulgence, hand, judge_card}
        ),
    )
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, judge=(indulgence,)), SeatSpec(hp=4, hero="simayi", hand=(hand,))],
        deck=deck,
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)

    def reached(engine) -> bool:
        query = engine.pending
        return (
            query is not None
            and query.kind == "RESPOND"
            and getattr(query, "cause", None) is WindowCause.REJUDGE
        )

    run_queries(engine, [PassPlayer(), PassPlayer()], reached)
    query = engine.pending
    assert query is not None and query.actor == 1, "改判询问弹给有能力的座位（司马懿）"
    context = query_context(engine, query)
    skills = {
        entry["skill_id"]: entry
        for entry in build_skills(SimpleNamespace(engine=engine, pending=query), 1)
    }

    assert context is not None
    assert {action.kind for action in query.legal_actions} == {
        "SubstituteJudgeCard",
        "Pass",
    }, "改判窗口的候选是 SubstituteJudgeCard + Pass（没有 ActivateSkill、也不是打出）"
    guicai = skills["hero.simayi.guicai"]
    assert guicai["available"] is False, "没有 ActivateSkill ⇒ 底部技能区的 available 是假"
    assert guicai["ui"]["passive"] is False, "鬼才不是触发技 / 锁定技"
    assert context["requirement"], "改判窗口要有『需要做什么』的文案"
    assert guicai["ui"]["requirement"] == context["requirement"], (
        "提示区鬼才入口的判据：窗口 requirement 与技能声明 requirement 是同一句"
    )


def test_query_context_names_the_card_user_and_the_current_target() -> None:
    """牌询问要写得出"0号位张飞对2号位貂蝉使用五谷丰登"（用**当前目标**，不是全部目标）。

    多目标锦囊在 C 段逐目标结算，``RESOLVE`` 帧的 ``cursor`` 指向当前目标；
    响应窗口（无懈）自带的 ``target`` 优先。这里用响应窗口的样例。
    """
    harvest = cards_of_type(_context_pack(), "harvest")[0]
    engine, state = _context_fixture(
        [SeatSpec(hero="zhangfei"), SeatSpec(), SeatSpec(hero="diaochan")],
        frame_kind=FrameKind.RESOLVE,
        frame_data=lambda s: {
            "card": s.card(harvest),
            "source": 0,
            "targets": (1, 2),
            "cursor": 1,
        },
    )
    query = RespondQuery(
        seq=2,
        actor=2,
        timing=Timing.RESOLVE_BEFORE_EFFECT,
        prompt="响应窗口：请使用一张牌，或放弃。",
        legal_actions=(),
        view=project(state, 2),
        cause=WindowCause.NULLIFY,
        target=2,
        window_frame=1,
    )

    context = query_context(engine, query)

    assert context is not None
    assert context["label"] == "0号位张飞对2号位貂蝉使用五谷丰登", context
    assert context["name"] == "五谷丰登"
    assert context["targets"] == [2]
    assert context["requirement"] == "需要使用【无懈可击】"


def test_the_pending_payload_carries_a_context_key() -> None:
    """联动：``pending_payload`` 必须下发 ``context``（哪怕这一问没有可写的上下文 = ``None``）。"""
    session = Session(seed=83, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    payload = pending_payload(session)

    assert payload is not None
    assert "context" in payload, "询问窗口的上下文是契约键，读不到只会静默退化"


def test_option_seats_maps_seat_choices_and_ignores_the_rest() -> None:
    """``option_seats`` 只把 ``seat:N`` 选项映射成座位；别的选项（弃牌 / 摸牌）不进。

    界面据此把座位画成可点的（【遗计】"交给谁"），解析在服务端、前端只读数据。
    """
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(hero="guojia"), SeatSpec()],
        frame_kind=FrameKind.DAMAGE,
        frame_data={"target": 1, "source": 0, "targets": (1,)},
    )
    seat_query = SelectOptionQuery(
        seq=1,
        actor=1,
        timing=Timing.DAMAGE_AFTER_TAKE,
        prompt="请选择一项。",
        legal_actions=(),
        view=project(state, 1),
        skill_id="yiji:give:0:0",
        options=("seat:0", "seat:2"),
    )
    plain_query = SelectOptionQuery(
        seq=2,
        actor=1,
        timing=Timing.USE_AFTER_DESIGNATE_TARGET,
        prompt="请选择一项。",
        legal_actions=(),
        view=project(state, 1),
        skill_id="equip.double_sword",
        options=("discard_one", "draw_one"),
    )

    assert option_seats(seat_query) == {"seat:0": 0, "seat:2": 2}
    assert option_seats(plain_query) == {}
    assert option_seats(
        RespondQuery(
            seq=3,
            actor=0,
            timing=Timing.RESOLVE_BEFORE_EFFECT,
            prompt="响应窗口：请使用一张牌，或放弃。",
            legal_actions=(),
            view=project(state, 0),
            cause=WindowCause.NULLIFY,
        )
    ) == {}


def test_query_context_reads_the_running_skill_for_a_watch_style_card_pick() -> None:
    """【遗计】的"选哪张亮牌"窗口必须写"使用遗计"，**不能**写成造成伤害的那张牌。

    这条询问是 ``SELECT_CARDS`` 且带了 ``revealed`` 授予（观看型选牌）：名字取栈顶帧的
    ``running_skill``（谁在跑这个回调），而不是帧里的渠道牌。不这么分，窗口会写成
    "0号位X对1号位郭嘉使用杀"——玩家会以为自己在响应【杀】。
    """
    slash = cards_of_type(_context_pack(), "slash")[0]
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(hero="guojia")],
        frame_kind=FrameKind.DAMAGE,
        frame_data=lambda s: {
            "card": s.card(slash),
            "source": 0,
            "targets": (1,),
            "target": 1,
            "running_skill": "hero.guojia.yiji",
        },
    )
    granted = state.card(slash)
    query = SelectCardsQuery(
        seq=1,
        actor=1,
        timing=Timing.DAMAGE_AFTER_TAKE,
        prompt="请从选择面里选择一张牌。",
        legal_actions=(),
        view=project(state, 1),
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1), optional=True),
        slots=(Slot(ref=ZoneRef(Zone.HAND, 1), card=granted),),
        revealed=(granted,),
    )

    context = query_context(engine, query)

    assert context is not None
    assert context["label"] == "1号位郭嘉对1号位郭嘉使用遗计", context
    assert context["name"] == "遗计"


def test_query_context_reads_the_running_skill_for_a_hand_written_card_face() -> None:
    """手写选牌面（【称象】）：没有 ``revealed`` 授予，也要读 ``running_skill`` 而不是那张【杀】。

    用户 2026-12-05 实机报障：称象的亮牌窗左上角写成了"杀"（造成伤害的那张牌）。判据 =
    栈顶 DAMAGE 帧的 ``running_skill``（引擎在被动帧上写的那一格）——与观看型选牌同一条
    归因，只是这里没有 ``revealed``；装备技 / 纯卡牌窗口保持牌名。
    """
    slash = cards_of_type(_context_pack(), "slash")[0]
    engine, state = _context_fixture(
        [SeatSpec(hero="caochong"), SeatSpec()],
        frame_kind=FrameKind.DAMAGE,
        frame_data=lambda s: {
            "card": s.card(slash),
            "source": 1,
            "targets": (0,),
            "target": 0,
            "running_skill": "hero.caochong.chengxiang",
        },
    )
    query = SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.DAMAGE_AFTER_TAKE,
        prompt="请从选择面里选择一张牌。",
        legal_actions=(),
        view=project(state, 0),
        spec=SelectionSpec(zones=(Zone.PROCESSING,), total=(0, 4), max_rank_sum=13),
        slots=(),
    )

    context = query_context(engine, query)

    assert context is not None
    assert context["name"] == "称象", "读技能名，不读造成伤害的那张牌"
    assert context["label"] == "0号位曹冲对0号位曹冲使用称象", context


def test_query_context_falls_back_to_the_damage_source_for_a_dying_window() -> None:
    """濒死求桃没有"使用的牌"，退化成"谁对谁造成了伤害"（否则这一问在窗口里没有上下文）。"""
    engine, state = _context_fixture(
        [SeatSpec(hero="zhangfei"), SeatSpec(hero="diaochan")],
        frame_kind=FrameKind.DEATH,
        frame_data={"target": 1, "dying": True, "damage_source": 0},
    )
    query = PeachQuery(
        seq=3,
        actor=1,
        timing=Timing.NEAR_DEATH_AT,
        prompt="座位 1 处于濒死状态：是否对其使用【桃】？",
        legal_actions=(),
        view=project(state, 1),
        dying=1,
    )

    context = query_context(engine, query)

    assert context is not None
    assert context["label"] == "0号位张飞对1号位貂蝉造成伤害", context
    assert context["targets"] == [1]


def test_query_context_points_a_nullify_window_at_the_card_not_the_nullifier() -> None:
    """无懈窗口的"目标"是被无懈的**那张牌**，不是无懈使用者自己（本轮报障）。

    报障原文：「无懈可击的目标是卡牌，不是自己」。核实为真：无懈自身的 ``RESOLVE`` 帧
    ``targets = ()``，"当前目标"因此退回 ``source``（= 无懈使用者），窗口上下文于是写成
    "1号位对1号位使用无懈可击"——看起来像自己无懈自己。正确读法是顺着 ``cancel_target``
    找到被无懈的那一层，把**原来那张牌**连同它的使用者 / 目标写进窗口。
    """
    from types import SimpleNamespace

    pack = _context_pack()
    trick = cards_of_type(pack, "ex_nihilo")[0]
    nullify = cards_of_type(pack, "nullify")[0]
    state = build_state(pack=pack, seats=[SeatSpec(), SeatSpec(), SeatSpec()])
    stack = ResolutionStack()
    stack.push(
        Frame(
            kind=FrameKind.RESOLVE,
            data={"card": state.card(trick), "source": 0, "targets": (1,)},
            frame_id=7,
        )
    )
    stack.push(
        Frame(
            kind=FrameKind.RESOLVE,
            data={
                "card": state.card(nullify),
                "source": 1,
                "targets": (),
                "cancel_target": (7, 1),
            },
            frame_id=8,
        )
    )
    engine = SimpleNamespace(state=state, stack=stack)
    query = RespondQuery(
        seq=4,
        actor=2,
        timing=Timing.RESOLVE_BEFORE_EFFECT,
        prompt="响应窗口：请使用一张牌，或放弃。",
        legal_actions=(),
        view=project(state, 2),
        cause=WindowCause.NULLIFY,
        target=1,
        window_frame=8,
    )

    context = query_context(engine, query)

    assert context is not None
    assert context["label"] == "1号位使用【无懈可击】（抵消 0号位对1号位使用的【无中生有】）", context
    assert context["name"] == "无懈可击"
    assert context["targets"] == [1], "窗口仍要指向被无懈那张牌的目标座位"
    assert context["requirement"] == "需要使用【无懈可击】"


def test_query_context_names_the_judged_character_for_a_delayed_trick() -> None:
    """延时锦囊的无懈窗口要写得出"0号位吕布判定乐不思蜀（判定开始前）"（第 2 项报障）。

    报障原文：「修复乐不思蜀在其他角色回合询问无懈可击的bug……应该是自身判定阶段开始时、
    判定开始前询问」。引擎的**时机本来就是对的**（`_phase_judge` 只在回合角色自己的判定区
    取牌、压在 `PHASE_JUDGE`、`JUDGE_ON` 之前）。真正的问题是提示：判定路径的 `RESOLVE`
    帧 `source=None`，而 `query_context` 对 `source is None` 直接返回 `None` ⇒ 界面不写
    "本窗口"，玩家只看见处理区一张【乐不思蜀】和另一名角色判定区里的另一张，就误以为在问
    别人的牌。

    判据：窗口上下文要点名**被判定者**与**牌名**；时机线索（判定开始前）也写进去。
    """
    indulgence = cards_of_type(_context_pack(), "indulgence")[0]
    engine, state = _context_fixture(
        [SeatSpec(hero="lvbu"), SeatSpec(hero="diaochan"), SeatSpec()],
        frame_kind=FrameKind.RESOLVE,
        frame_data=lambda s: {
            "card": s.card(indulgence),
            "source": None,
            "targets": (0,),
            "use_timing": Timing.PHASE_JUDGE,
        },
    )
    query = RespondQuery(
        seq=11,
        actor=0,
        timing=Timing.RESOLVE_BEFORE_EFFECT,
        prompt="响应窗口：请使用一张牌，或放弃。",
        legal_actions=(),
        view=project(state, 0),
        cause=WindowCause.NULLIFY,
        required="nullify",
        target=0,
        window_frame=1,
    )

    context = query_context(engine, query)

    assert context is not None, "判定窗口的上下文不能是 None（否则界面写不出'这是谁的牌'）"
    assert context["label"] == "0号位吕布判定乐不思蜀（判定开始前）", context
    assert context["name"] == "乐不思蜀"
    assert context["targets"] == [0], "指向被判定者，不是别处"
    assert context["requirement"] == "需要使用【无懈可击】"


# ---------------------------------------------------------------------------
# 7c "需要做什么"（item 4）：卡牌窗口的张数、转化技文案、观星
# ---------------------------------------------------------------------------


def test_requirement_counts_a_wushuang_duel_demand_and_phrases_it():
    """样例②：3号位吕布对0号位曹操使用决斗 ⇒ 需要打出2张【杀】（【无双】）。"""
    duel = cards_of_type(_context_pack(), "duel")[0]
    engine, state = _context_fixture(
        [SeatSpec(hero="caocao"), SeatSpec(), SeatSpec(), SeatSpec(hero="lvbu")],
        frame_kind=FrameKind.RESOLVE,
        frame_data=lambda s: {"card": s.card(duel), "source": 3, "targets": (0,)},
    )
    query = RespondQuery(
        seq=2,
        actor=0,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="响应窗口：请打出一张牌，或放弃。",
        legal_actions=(),
        view=project(state, 0),
        cause=WindowCause.DUEL,
        required="slash",
        target=None,
        window_frame=1,
    )

    context = query_context(engine, query)

    assert context["label"] == "3号位吕布对0号位曹操使用决斗"
    assert context["requirement"] == "需要打出2张【杀】（依次打出两张，每打完一张再询问一次）"


def test_requirement_asks_lvbu_for_one_slash_and_his_opponent_for_two():
    """吕布**被**【决斗】时：吕布自己一张、**对手**（这次是使用者）两张（票 23 用户裁定）。

    牌面 ② 的"该角色"= **跟吕布决斗的那一方**（标准版牌面直接写"与你进行【决斗】的角色
    每次需连续打出两张【杀】"）。故吕布挨【决斗】时并不加倍，加倍的是对方。
    界面与结算共用同一对事实（`targets[0]` = 指定目标，`role` = 响应者是不是那个目标）。
    """
    duel = cards_of_type(_context_pack(), "duel")[0]
    engine, state = _context_fixture(
        [SeatSpec(hero="lvbu"), SeatSpec(), SeatSpec(), SeatSpec(hero="caocao")],
        frame_kind=FrameKind.RESOLVE,
        frame_data=lambda s: {"card": s.card(duel), "source": 3, "targets": (0,)},
    )

    def _query(actor: int) -> RespondQuery:
        return RespondQuery(
            seq=2,
            actor=actor,
            timing=Timing.RESOLVE_AFTER_EFFECT,
            prompt="响应窗口：请打出一张牌，或放弃。",
            legal_actions=(),
            view=project(state, actor),
            cause=WindowCause.DUEL,
            required="slash",
            target=None,
            window_frame=1,
        )

    lvbu = query_context(engine, _query(0))
    assert lvbu["label"] == "3号位曹操对0号位吕布使用决斗"
    assert lvbu["requirement"] == "需要打出【杀】", "吕布本人的响应只要一张"

    # 轮到对手（使用【决斗】的 3 号位曹操）响应 ⇒ 两张。
    opponent = query_context(engine, _query(3))
    assert opponent["requirement"] == (
        "需要打出2张【杀】（依次打出两张，每打完一张再询问一次）"
    ), "跟吕布决斗的那一方每次要两张"


def test_requirement_drops_the_increment_note_when_one_card_suffices():
    """正面对照：没有【无双】时只需一张，文案不带"依次两张"。"""
    duel = cards_of_type(_context_pack(), "duel")[0]
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec()],
        frame_kind=FrameKind.RESOLVE,
        frame_data=lambda s: {"card": s.card(duel), "source": 1, "targets": (0,)},
    )
    query = RespondQuery(
        seq=3,
        actor=0,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="响应窗口：请打出一张牌，或放弃。",
        legal_actions=(),
        view=project(state, 0),
        cause=WindowCause.DUEL,
        required="slash",
        target=None,
        window_frame=1,
    )

    context = query_context(engine, query)

    assert context["requirement"] == "需要打出【杀】"


def test_requirement_names_the_wusheng_conversion_skill_in_the_play_phase():
    """样例⑤：关羽想出【杀】⇒ 窗口里列出【武圣】："选择1张红色牌当【杀】使用或打出"。

    转化技没有独立询问，候选是空的 `UseCard`（虚拟牌不带技能归属），故接入层按
    `SkillDef.virtual_type_ids` 把牌名对回技能，把它的 `requirement` 一并列出。
    """
    pack = _context_pack()
    red = next(index for index, card in enumerate(pack.deck.cards) if card.suit in ("heart", "diamond"))
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="guanyu", hand=(red,)), SeatSpec()],
        deck=tuple(index for index in range(len(pack.deck.cards)) if index != red),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=3)
    while engine.pending is None:
        engine._step()
    query = engine.pending
    assert query.kind == "PLAY_PHASE"

    context = query_context(engine, query)

    assert context["requirement"] == "使用一张牌（或发动技能），或结束出牌阶段"
    hints = {hint["skill_id"]: hint for hint in context["skill_hints"]}
    assert "hero.guanyu.wusheng" in hints, f"窗口里有虚拟【杀】候选却没列出【武圣】：{hints}"
    assert hints["hero.guanyu.wusheng"]["name"] == "武圣"
    assert hints["hero.guanyu.wusheng"]["requirement"] == "选择1张红色牌当【杀】使用或打出"


def test_requirement_names_the_guanxing_arrange_even_though_its_frame_is_not_on_the_stack():
    """【观星】的排列询问：阶段体帧不压栈，仍要写得出"需要做什么"。"""
    from types import SimpleNamespace

    from sgs.skills import CATALOG

    state = build_state(pack=_context_pack(), seats=[SeatSpec(hero="zhugeliang"), SeatSpec()])
    engine = SimpleNamespace(state=state, stack=ResolutionStack(), phase_body_skill=lambda: "hero.zhugeliang.guanxing")
    query = ArrangeQuery(
        seq=5,
        actor=0,
        timing=Timing.PHASE_PREPARE,
        prompt="请排列这些牌：给出顺序与前几张置于牌堆顶。",
        legal_actions=(),
        view=project(state, 0),
    )

    context = query_context(engine, query)

    assert context is not None, "排列询问也要写得出'需要做什么'"
    assert context["requirement"] == CATALOG["hero.zhugeliang.guanxing"].requirement
    assert context["label"] is None, "阶段体帧不压栈 ⇒ 事件行为空，但不该因此丢掉 requirement"


class _NearDeathDriver:
    """打到「寂灭 → 濒死求桃」的最小应答器（座位 0 = 神马超，座位 1 = 目标）。"""

    def respond(self, query):
        kind = str(getattr(query.kind, "value", query.kind))
        if kind == "PLAY_PHASE":
            return next(a for a in query.legal_actions if a.kind == "EndPhase")
        if kind == "SKILL_ACTIVATION":
            for action in query.legal_actions:
                if getattr(action, "skill_id", None) == "hero.shen_machao.jimie":
                    return action
            return next(
                (a for a in query.legal_actions if a.kind == "Pass"),
                query.legal_actions[0],
            )
        if kind == "SELECT_OPTION":
            for action in query.legal_actions:
                if action.kind == "SelectOption" and action.choice == "seat:1":
                    return action
            return query.legal_actions[0]
        for action in query.legal_actions:
            if action.kind == "Pass":
                return action
        return query.legal_actions[0]


def _jimie_near_death(*, seat1_hand=(), pack=None, ask_dying: bool = False):
    """推到一个**真实的**「寂灭把座位 1 打成濒死」求桃窗，返回引擎。

    ``ask_dying=True`` ⇒ 停在**濒死者自己**那一问上（先问的是回合角色 / 其他座位，
    濒死者那一问才带"用【酒】自救"的候选）。
    """
    from sgs.skills.hero_shiji_yong import SHEN_MACHAO, TINGWEI, TINGWEI_MARK

    pack = pack if pack is not None else _context_pack()
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero=SHEN_MACHAO, hand=(), hp=4, hp_max=4),
            SeatSpec(hero="machao", hand=tuple(seat1_hand), hp=1, hp_max=6),
        ],
        deck=deck_excluding(pack, *seat1_hand),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    engine.add_marker(
        None, 0, name=TINGWEI_MARK, source_seat=0, source_skill_id=TINGWEI, count=8
    )
    run_until(
        engine,
        [_NearDeathDriver(), _NearDeathDriver()],
        lambda e: e.pending is not None
        and str(e.pending.kind) == "PEACH"
        and (not ask_dying or e.pending.actor == 1),
    )
    return engine


def test_the_peach_window_of_a_jimie_near_death_is_not_the_phase_body_skill() -> None:
    """票 06（用户 R6）：寂灭挂起期间的求桃窗**不算阶段体在问** ⇒ 文案是「使用【桃】救回 N 号位」。

    病灶：``phase_body_skill()`` 只读 ``_turn_data`` 里的 ``running_skill``，而寂灭的
    ``"stay"`` 挂起期那个键不还原 ⇒ 求桃窗被投影认成寂灭、文案取寂灭的 requirement，
    用户看到"求桃窗挂着寂灭说明文字"。修法 = **结算栈非空 ⇒ 返回 None**（栈上的帧才是
    当前这一问的归属）。
    """
    engine = _jimie_near_death()
    query = engine.pending

    assert str(query.kind) == "PEACH" and query.dying == 1
    assert engine.phase_body_skill() is None, "栈非空 ⇒ 不是阶段体在问"
    context = query_context(engine, query)
    assert context["requirement"] == "使用【桃】救回 1 号位", (
        f"求桃窗只写求桃；实得 {context['requirement']!r}"
    )


def test_a_peach_window_that_can_be_answered_with_wine_says_so() -> None:
    """票 06：濒死者**自己**有【酒】时，求桃窗的文案不能只写【桃】。

    军争 160 档 + 座位 1 手里一张【酒】：濒死自救的候选里带着【酒】（``near_death_self_only``），
    文案照实收成「使用【桃】或【酒】救回 1 号位」。
    """
    pack = load_content_pack(deck_profile="standard_ex_160")
    wine = cards_of_type(pack, "wine")[0]
    engine = _jimie_near_death(seat1_hand=(wine,), pack=pack, ask_dying=True)
    query = engine.pending

    assert str(query.kind) == "PEACH"
    assert any(
        getattr(action, "card", None) is not None
        and getattr(action.card, "type", None) == "wine"
        for action in query.legal_actions
    ), "构造前提：这一问真的能给【酒】"
    context = query_context(engine, query)
    assert context["requirement"] == "使用【桃】或【酒】救回 1 号位", (
        f"会问【酒】就不能只写【桃】；实得 {context['requirement']!r}"
    )



# ---------------------------------------------------------------------------
# W6-03：观星排列的 count / split 由**投影**读 SkillDef.deck_arrange 下发（spec S2）
#
# 写方 = 技能声明（与 `Arrange` 步**同一个** `DeckTopArrange` 对象）；读方 = `app.js`
# 的双行排列面（`pending.arrange`）。`ARRANGE` 询问自己只带 `revealed`（`ArrangeContext`
# 被 `_build_query` 丢掉、不进记录流），所以规格只能由接入层补。
# ---------------------------------------------------------------------------

GUANXING = "hero.zhugeliang.guanxing"


def _session_at_guanxing_arrange() -> Session:
    """真会话：4 人局、人类座位 0 号位诸葛亮；种子 7 的第一问就是「是否发动【观星】」。

    答发动 ⇒ 引擎停在 ``ARRANGE``（X = min(存活 4, 5) = 4）。这条路径不碰引擎：只是
    把人类座位的应答送回，然后读投影。
    """
    session = Session(
        seed=7,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        human_seat=0,
        my_hero="zhugeliang",
    )
    query = session.pending
    assert query is not None and query.kind == "SKILL_ACTIVATION", (
        f"种子 7 的 4 人局第一问应是技能发动（实际 {getattr(query, 'kind', None)}）"
    )
    assert int(query.actor) == 0 and int(session.human_seat) == 0
    assert query.skill_id == GUANXING
    activate = next(
        action
        for action in query.legal_actions
        if action.kind == "ActivateSkill" and action.skill_id == GUANXING
    )
    session.submit_answer(activate)
    pending = session.pending
    assert pending is not None and pending.kind == "ARRANGE"
    assert len(pending.revealed) == 4, "X = min(存活 4, 5) = 4"
    return session


def test_the_pending_payload_carries_the_guanxing_arrange_spec() -> None:
    """S2：``pending_payload['arrange']`` = 投影从 ``SkillDef.deck_arrange`` 读出的
    张数 / 切分；牌面**只下发一次**（``payload['revealed']``），规格里不再重发。

    W6-07 / 评审 J9：``arrange.cards`` 已删 —— 同一张列表序列化两次会让"哪一份是真源"
    变含混，前端读 ``pending.revealed`` 即可。
    """
    session = _session_at_guanxing_arrange()
    query = session.pending

    payload = pending_payload(session)

    assert payload is not None
    spec = payload["arrange"]
    assert spec is not None, "观星的 ARRANGE 必须下发排列规格（否则前端只能猜）"
    assert spec["count"] == len(query.revealed) == 4
    assert spec["split"] == FREE_SPLIT, "观星 = 自由切分（DeckTopArrange 的缺省档）"
    assert "cards" not in spec, f"牌面只在 revealed 里下发一次（实际键 = {sorted(spec)}）"
    assert [card["card_id"] for card in payload["revealed"]] == [
        card.card_id for card in query.revealed
    ], "revealed 就是询问授予的牌面（唯一真源）"

    # 规格是**投影派生**：询问模型里没有 arrange / count / split 三个顶层字段。
    record = next(
        record
        for record in reversed(session.engine.records)
        if record.kind == "query" and record.query is query
    )
    dumped = record.query.model_dump(mode="json")
    assert "arrange" not in dumped and "count" not in dumped and "split" not in dumped, (
        f"排列规格不得进记录流：顶层键 = {sorted(dumped)}"
    )


def test_the_arrange_spec_reports_the_skill_definition_split_and_fails_closed(monkeypatch) -> None:
    """``fixed`` 档原样下发声明；规格缺失 / 张数对不上 ⇒ ``None``（不猜、不静默截断）。

    ``CATALOG`` 是只读 ``MappingProxyType``，故在投影的**定义查询**这一层换一份
    ``SkillDef``（真实会话 + 真实询问不变，只替换声明的 ``deck_arrange``）。
    """
    from dataclasses import replace

    import sgs_web.projection as projection
    from sgs.skills import CATALOG
    from sgs.skills.flow import DeckTopArrange, FixedSplit

    session = _session_at_guanxing_arrange()
    definition = CATALOG[GUANXING]

    def use(spec: object) -> None:
        replaced = replace(definition, deck_arrange=spec)
        monkeypatch.setattr(projection, "_definition_of", lambda _state, _skill: replaced)

    use(DeckTopArrange(count=4, split=FixedSplit(2, 2)))
    fixed = pending_payload(session)["arrange"]
    assert fixed is not None
    assert fixed["split"] == {"top": 2, "bottom": 2}, "fixed 档原样下发声明，不猜切分"

    use(DeckTopArrange(count=5, split=FixedSplit(2, 3)))
    assert pending_payload(session)["arrange"] is None, (
        "声明张数（5）与实际牌数（4）对不上 ⇒ fail-closed"
    )

    use(None)
    assert pending_payload(session)["arrange"] is None, (
        "没有 deck_arrange 的技能 ⇒ 投影不凭空造规格"
    )


def test_the_qixing_swap_payload_carries_the_two_rows_and_the_structural_answer() -> None:
    """神诸葛亮【七星】的开局两行交换（huo-shenzhugeliang 票 02）：

    - 建局（点将神诸葛亮）后第一问就是 ``ARRANGE``：**不问"是否发动"**（扣置是强制段）；
    - 载荷里 ``arrange`` 必须给全：``count = 星 + 手牌``、``split.top = 星数``、
      行标签「星」/「手牌」、``enumerate = False``（答案由界面构造）、``reorder = False``
      （只上下交换）；
    - 牌面只有这次询问的 ``revealed`` 一份（11 张 = 7 星 + 4 起始手牌）。
    """
    session = Session(
        seed=7,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        human_seat=0,
        my_hero="shen_zhugeliang",
    )
    payload = pending_payload(session)
    assert payload is not None and payload["kind"] == "ARRANGE"
    spec = payload["arrange"]
    assert spec is not None, (
        "帧外时机的排列规格要经 `phase_body_frame()` 取回帧才算得出来（否则恒为 null）"
    )
    revealed = payload["revealed"]
    assert len(revealed) == 11, "7 张星 + 4 张起始手牌"
    assert spec["count"] == len(revealed) == 11
    assert spec["split"] == {"top": 7, "bottom": 4}
    assert spec["rows"] == {"top": "星", "bottom": "手牌"}
    assert spec["enumerate"] is False and spec["reorder"] is False
    stars = session.engine.state.hero_zone(
        0, "0:hero.shen_zhugeliang.qixing"
    )
    assert len(stars) == 7, "扣置发生在弹窗之前"
    assert payload["legal_actions"][0]["kind"] == "ArrangeCards"
    assert payload["legal_actions"][0]["split"] == 7, "唯一候选 = 恒等兜底（= 不交换）"


def test_a_family_arrange_payload_carries_the_declared_spec() -> None:
    """shiji-yan-shenjiangwei 票 02：**A 族**主动技的 ``ARRANGE`` 也下发布置规格。

    首要是"透传成立"这条端到端证据：``ActiveSkill.deck_arrange`` 由
    ``active_skill_definitions`` 搬进 ``SkillDef.deck_arrange``，投影因此**算得出**两行规格，
    界面不再落到「排列不可用，请刷新」。首个（也是今天唯一的）A 族消费者 = 神姜维【星魂】：
    上排「牌堆顶」恒 5 张、下排「手牌」，行内可调序（``reorder = True``）。

    真会话 + 真询问：点将神姜维（种子 1 的第一问就是他的出牌阶段），点技能发动 ⇒
    引擎停在 ``ARRANGE``。
    """
    from sgs.state import ActivateSkill, ArrangeCards  # noqa: F401  （只取候选形状）

    xinghun = "hero.shen_jiangwei.xinghun"
    session = Session(
        seed=1,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        human_seat=0,
        my_hero="shen_jiangwei",
    )
    query = session.pending
    for _ in range(20):
        assert query is not None, "构造会话没有走到【星魂】的排列询问"
        if query.kind == "ARRANGE":
            break
        if query.kind == "PLAY_PHASE":
            offers = [
                action
                for action in query.legal_actions
                if getattr(action, "skill_id", None) == xinghun
            ]
            if offers:
                session.submit_answer(offers[0])
                query = session.pending
                continue
            session.submit_answer(
                next(
                    action
                    for action in query.legal_actions
                    if getattr(action, "kind", "") == "EndPhase"
                )
            )
        else:
            raise AssertionError(f"没预料到的询问：{query.kind}")
        query = session.pending
    else:  # pragma: no cover - 循环上限
        raise AssertionError("步数上限内没有到达 ARRANGE")

    payload = pending_payload(session)
    assert payload is not None and payload["kind"] == "ARRANGE"
    spec = payload["arrange"]
    assert spec is not None, (
        "A 族没把 `deck_arrange` 透传进 `SkillDef` ⇒ 投影恒给 null（界面「排列不可用」）"
    )
    hand = len(session.engine.state.player(0).hand)
    assert spec["count"] == len(payload["revealed"]) == 5 + hand
    assert spec["split"] == {"top": 5, "bottom": hand}, "上排恒 5 张 ⇒ 上下交换必然等量"
    assert spec["rows"] == {"top": "牌堆顶", "bottom": "手牌"}
    assert spec["enumerate"] is False, "答案由界面构造（服务端只校验形状）"
    assert spec["reorder"] is True, "「以任意顺序置于牌堆顶」⇒ 行内可调序"
    assert payload["legal_actions"][0]["kind"] == "ArrangeCards"


def test_the_arrange_spec_evaluates_a_callable_count_and_fails_closed(monkeypatch) -> None:
    """W6-07（评审 SPEC-a）：**可调用**张数也要与实际牌数比对，对不上就 ``None``。

    旧实现只比 ``isinstance(declared, int)``，而唯一消费者观星的 ``count`` 是
    ``_guanxing_count``（可调用）⇒ 那条分支在生产里从未被执行过（旧测试靠 monkeypatch
    一个 int 才走到）。这条用可调用档重新钉住它，并单独钉"求值抛异常 ⇒ 不猜"。
    """
    from dataclasses import replace

    import sgs_web.projection as projection
    from sgs.skills import CATALOG
    from sgs.skills.flow import DeckTopArrange, FixedSplit

    session = _session_at_guanxing_arrange()
    definition = CATALOG[GUANXING]
    seen: list[tuple[object, object]] = []

    def use(spec: object) -> None:
        replaced = replace(definition, deck_arrange=spec)
        monkeypatch.setattr(projection, "_definition_of", lambda _state, _skill: replaced)

    def counted(value: int):
        def count(state: object, frame: object) -> int:
            seen.append((state, frame))
            return value

        return count

    # 可调用档：与本次实际牌数（4）一致 ⇒ 下发；投影把 state 与**当前帧**都喂给声明。
    use(DeckTopArrange(count=counted(4)))
    assert pending_payload(session)["arrange"] == {"count": 4, "split": FREE_SPLIT}
    assert seen, "可调用张数必须被求值（否则比对整段失效）"
    assert seen[-1][0] is session.engine.state, "求值喂的是引擎状态"
    assert seen[-1][1] is session.engine.phase_body_frame(), (
        "帧外时机的帧住在 `_turn_data`（不压栈）：投影要用 `phase_body_frame()` 把它取回来，"
        "否则声明回调读不到帧私有事实（huo-shenzhugeliang 票 02 的【七星】GAME_START 两行"
        "交换因此曾下发 `arrange: null`）"
    )
    assert seen[-1][1] is not None and seen[-1][1].data.get("source") is not None, (
        "取回来的必须是**这一问的**阶段体帧（带 `source`）"
    )
    # 有帧时按**栈顶**原样转发（纯函数直测；上面那条真实会话恰好是空栈）。
    sentinel = object()
    known, value = projection._declared_arrange_count(
        lambda state, frame: 7 if (state is session.engine.state and frame is sentinel) else 0,
        session.engine.state,
        sentinel,
    )
    assert (known, value) == (True, 7), "求值把 state 与栈顶帧原样喂给声明"

    # 可调用档与牌数对不上 ⇒ fail-closed（旧实现这里会放行）。
    use(DeckTopArrange(count=counted(5)))
    assert pending_payload(session)["arrange"] is None, (
        "可调用张数（5）与实际牌数（4）对不上 ⇒ fail-closed，不拿声明猜"
    )

    def broken(_state: object, _frame: object) -> int:
        raise KeyError("frame context")

    use(DeckTopArrange(count=broken))
    assert pending_payload(session)["arrange"] is None, "求值抛异常 ⇒ 判定不了 ⇒ fail-closed"

    # 固定切分的两行必须恰好排完这几张牌（评审 J6）：3 + 2 != 4 ⇒ 不下发。
    use(DeckTopArrange(count=counted(4), split=FixedSplit(3, 2)))
    assert pending_payload(session)["arrange"] is None, (
        "top + bottom != count ⇒ 投影 fail-closed（错误切分不进 _arrange 的 ValueError）"
    )


def test_the_409_bare_query_does_not_get_an_arrange_spec() -> None:
    """409 附带的是**裸 ``Query``**（拿不到引擎）：不能猜规格，前端显示「排列不可用」。"""
    session = _session_at_guanxing_arrange()
    query = session.pending
    stale = query.legal_actions[0].model_copy(update={"answers_seq": -1})

    with pytest.raises(StaleAnswer) as info:
        session.submit_answer(stale)
    error = info.value
    assert error.pending is query, "409 附带的就是引擎当前挂起（原样）"

    payload = pending_payload(error.pending, human_seat=error.human_seat)

    assert payload is not None
    assert payload["arrange"] is None, (
        "没有引擎 ⇒ 没有 SkillDef.deck_arrange ⇒ 投影不得凭空造一份排列规格"
    )


# ---------------------------------------------------------------------------
# yijiang-2014-round2 票 15（P6）：界【渐营】① 的「是否发动」默认 = **发动**
#
# 这是**界面默认值**，不是规则语义：服务端询问一字不改（仍是裸的 [ActivateSkill, Pass]），
# 投影只在**显式声明**的技能上下发 `pending.default_choice = "activate"`。界【渐营】① 是
# 唯一 opt-in——它复用 OL 沮授【渐营】的条件与零步流水线，而 ② 的预发动把同一个技能 id 的
# `SkillDef.preactivated` 置真，界面因此曾把它画成"被动入口"：默认答案是「放弃」。
# ---------------------------------------------------------------------------

JIANYING = "hero.jushou.jianying"
"""OL 沮授【渐营】的全限定技能 id（skill-display 票 04：两版都挂标签）。"""

JIE_JIANYING = "hero.jie_jushou_mobile.jianying"


def _session_at_jianying_activation() -> Session:
    """真引擎：座位 0 = 界沮授移动版，本阶段连出两张 ♥5 ⇒ 停在【渐营】① 的「是否发动」。

    两张都是装备牌（【麒麟弓】/【赤兔】，同花色同点数），使用目标是**自己**（装备于自己）
    故两张都能直接推进；局面与 ``test_hero_jie_yijiang.py`` 的 ``_jie_ready`` 同一构造。
    会话壳只用来走**唯一的投影产出路径**（§6：读取方断言走真实产出路径）。
    """
    pack = load_content_pack(deck_profile="standard_108")
    bow = cards_of_type(pack, "qilin_bow")[0]
    horse = cards_of_type(pack, "chitu")[0]
    assert pack.deck.cards[bow].suit == pack.deck.cards[horse].suit, (
        "【麒麟弓】与【赤兔】必须同花色（【渐营】① 的触发条件）"
    )
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="jie_jushou_mobile", hp=2, hp_max=3, hand=(bow, horse)),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, bow, horse),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    for _ in range(400):
        if engine.pending is not None:
            break
        engine._step()  # noqa: SLF001 - 与 test_hero_jie_yijiang 的推进器同一手法
    assert engine.pending is not None and engine.pending.kind == QueryKind.PLAY_PHASE

    for card_id in (bow, horse):
        query = engine.pending
        action = next(
            action
            for action in query.legal_actions
            if isinstance(action, UseCard) and action.card.card_id == card_id
        )
        engine.submit(action)
        for _ in range(400):
            if engine.pending is not None or engine.finished:
                break
            engine._step()  # noqa: SLF001

    query = engine.pending
    assert query is not None and query.kind == QueryKind.SKILL_ACTIVATION, (
        f"同花色第二张之后应停在【渐营】① 的询问（实际 {getattr(query, 'kind', None)}）"
    )
    assert query.skill_id == JIE_JIANYING

    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=2)
    session.engine = engine
    session.human_seat = 0
    return session


def test_the_jianying_activation_payload_defaults_to_activate() -> None:
    """界【渐营】① 的「是否发动」载荷带 ``default_choice == "activate"``（票 15 §5 第 1 条）。"""
    session = _session_at_jianying_activation()

    payload = pending_payload(session)

    assert payload is not None
    assert payload["kind"] == "SKILL_ACTIVATION"
    assert payload["skill_id"] == JIE_JIANYING
    assert payload["default_choice"] == "activate", (
        "界【渐营】① 是唯一 opt-in：投影必须下发默认候选 = 发动"
    )
    assert [action["kind"] for action in payload["legal_actions"]] == [
        "ActivateSkill",
        "Pass",
    ], "默认值是**界面**事实：服务端候选一字不改（仍可放弃）"


def test_the_jianying_manifest_steps_carry_an_explicit_kind() -> None:
    """界【渐营】② 的清单每步都下发 ``Step.kind`` —— 读取方 = `preactivation.js:preactivationStepKind`。

    跨线契约的**服务端那一半**（`CODING_STANDARDS.md` §6：读取方断言要在真实产出路径上跑）：
    这里走真引擎 → `preactivation_for` → `pending_payload`，读的是前端真正收到的键。

    为什么必须是**显式**字段：同一个座位步里有一条"目标由牌名决定"的行
    （``options = []``、``max = 0``）；界面若拿第一行的 ``options[0]`` 猜"这一步选什么"，
    那一行排到最前时整步会被读成**选项步**，于是"自动跳过空步"那一支永不触发（票 18 的
    死路）。故这一份清单同时钉两件事：三步的类型，以及"空行真的存在"这个前提。
    """
    pack = load_content_pack(deck_profile="standard_108")
    bow = cards_of_type(pack, "qilin_bow")[0]
    state = build_state(
        pack=pack,
        seats=[
            # hp < hp_max ⇒ 【桃】此刻可用 ⇒ 第 3 步多出一行"目标由牌名决定"的空行。
            SeatSpec(hero="jie_jushou_mobile", hp=2, hp_max=3, hand=(bow,), identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.REBEL),
        ],
        deck=deck_excluding(pack, bow),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    for _ in range(400):
        if engine.pending is not None:
            break
        engine._step()  # noqa: SLF001 - 与 test_hero_jie_yijiang 的推进器同一手法
    query = engine.pending
    assert query is not None and query.kind == QueryKind.PLAY_PHASE and query.actor == 0

    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=4)
    session.engine = engine
    session.human_seat = 0
    payload = pending_payload(session)

    steps = (payload["preactivations"] or {})[JIE_JIANYING]
    assert [step["kind"] for step in steps] == ["card", "option", "seat"], (
        "三步各自的**类型**要显式下发（选牌 → 选牌名 = 选项步 → 选座位；"
        f"实得 {[step.get('kind') for step in steps]}）"
    )
    empty_rows = [
        row for row in steps[2]["pool"] if row.get("max") == 0 and not row.get("options")
    ]
    assert empty_rows, (
        "前提：清单里有『没有可选目标』的行——正是按形状猜类型会误判的那一行"
        f"（实得 {steps[2]['pool']}）"
    )


def test_other_activation_payloads_do_not_carry_a_default_choice() -> None:
    """其余「是否发动」**没有**这个字段（不是发 null）：只有显式声明的技能才变。

    取样 = 诸葛亮【观星】的真会话第一问（同文件既有用例已钉它是 ``SKILL_ACTIVATION``）：
    同为「是否发动」，且**不在** opt-in 表里 ⇒ 载荷里键的**缺席**保证其余询问逐字节不变。
    """
    session = Session(
        seed=7,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        human_seat=0,
        my_hero="zhugeliang",
    )
    query = session.pending
    assert query is not None and query.kind == QueryKind.SKILL_ACTIVATION
    assert query.skill_id == GUANXING

    payload = pending_payload(session)

    assert payload is not None
    assert "default_choice" not in payload, (
        "没有显式声明的「是否发动」（观星 / 苦肉 / 洛神 / …）不得长出默认候选字段"
    )


def test_the_candidate_index_never_carries_rule_judgements() -> None:
    """③ 索引无规则：它只聚合候选里已有的座位，不算距离 / 攻击范围 / 花色 / 体力 / 存活。

    取样的判据：索引里的座位**恰好**等于该牌候选的目标并集——多一个（"我算出来的合法目标"）
    或少一个（"我过滤掉了无效目标"）都会判红。这条断言把"别在接入层重新实现规则"钉死。

    ``self_only`` 不违反这一条：它是**转发的牌声明**（行为表 ``TargetRule.self_only`` +
    "候选组合的目标就是使用者"），不是接入层重新算出来的合法性；池本身仍逐座位等于候选并集
    （issue 19）。
    """
    for seed in (13, 29):
        session = Session(seed=seed, ai="random", timeout_seconds=None, player_count=8)
        guard = 0
        while not session.finished and guard < 300:
            guard += 1
            query = session.pending
            if query is None:
                session.drive()  # 五谷逐目标暂停（票 19）：没有挂起也要接着驱动
                continue
            index = candidate_index(query)
            expected: dict[str, set[int]] = {}
            for action in query.legal_actions:
                card = getattr(action, "card", None)
                if card is None:
                    continue
                expected.setdefault(str(card.card_id), set()).update(
                    getattr(action, "targets", ())
                )

            assert set(index) == set(expected), "索引的牌集合必须与候选的牌集合逐键相同"
            for card_id, seats in expected.items():
                assert set(index[card_id]["pool"]) == seats
            session.submit_answer(query.legal_actions[0])


# ---------------------------------------------------------------------------
# 6. 录像与回放闭环（票 05；判据 3）
# ---------------------------------------------------------------------------


def _finished_session(seed: int = 79, **kwargs) -> Session:
    session = Session(seed=seed, ai="random", timeout_seconds=None, **{**TWO_PLAYERS, **kwargs})
    _play_to_end(session)
    assert session.finished
    return session


def test_the_journal_round_trips_through_the_file(tmp_path: Path) -> None:
    from sgs.engine import read_journal

    session = _finished_session()
    path = save_run(tmp_path, session)

    raw = path.read_bytes()
    records = read_journal(path)

    assert dump_journal(records).encode("utf-8") == raw, "录像必须是可逐字节往返的 canonical JSONL"


def test_the_replay_closes_the_loop_from_the_sidecar_meta(tmp_path: Path) -> None:
    """判据 3：该局记录流经引擎重放**逐行相同**，且逐座位武将能从侧车放回原位。"""
    session = _finished_session(seed=83)
    save_run(tmp_path, session)
    name = next(tmp_path.glob("*.jsonl")).name[: -len(".jsonl")]

    loaded = load_run(tmp_path, name)
    meta = loaded["meta"]

    assert meta["heroes"] == list(session.hero_assignments), "逐座位武将必须能从侧车放回原位"
    replayed = replay_journal(meta)

    assert dump_journal(replayed) == dump_journal(session.records())


def test_a_160_profile_session_replays_as_standard_ex_160(tmp_path: Path) -> None:
    """M5-01b：160 局存档后从侧车重建仍是 160 档，不回落内容包默认档。"""
    pack = load_content_pack(deck_profile="standard_ex_160")
    session = _finished_session(seed=83, pack=pack)
    save_run(tmp_path, session)
    name = next(tmp_path.glob("*.jsonl")).name[: -len(".jsonl")]

    meta = load_run(tmp_path, name)["meta"]
    assert meta["pack_id"] == "standard"
    assert meta["deck_profile"] == "standard_ex_160"

    replayed = replay_journal(meta)
    assert replayed[0].deck_profile == "standard_ex_160", "重放不得静默回落到 standard_108"
    assert len(load_content_pack(meta["pack_id"], deck_profile=meta["deck_profile"]).deck.cards) == 160
    assert dump_journal(replayed) == dump_journal(session.records())


def test_saving_twice_never_overwrites(tmp_path: Path) -> None:
    session = _finished_session(seed=89)
    first = save_run(tmp_path, session)
    original = first.read_bytes()

    second = save_run(tmp_path, session)

    assert second != first
    assert first.read_bytes() == original, "同名不得覆盖（覆盖会悄悄吃掉一局战绩）"
    assert len(list(tmp_path.glob("*.jsonl"))) == 2
    assert len(list(tmp_path.glob("*.meta.json"))) == 2


def test_a_broken_run_is_refused_instead_of_half_read(tmp_path: Path) -> None:
    session = _finished_session(seed=97)
    path = save_run(tmp_path, session)
    name = path.name[: -len(".jsonl")]

    # 截到**最后一行的中间**（"写到一半被杀"的真实形状）。按固定字节数从中间截断会
    # 随记录流长度变化而偶发落在行边界上——那时前缀仍是合法 JSONL，本用例就不是在测
    # "坏文件被拒"了（票 12 切换座位子流时撞到过一次）。
    raw = path.read_bytes()
    last_line = raw.rstrip(b"\n").rfind(b"\n") + 1
    cut = last_line + (len(raw) - last_line) // 2
    assert not raw[:cut].endswith(b"\n"), "截断点必须落在行中间（否则前缀仍是合法 JSONL）"
    path.write_bytes(raw[:cut])
    with pytest.raises(ValueError):
        load_run(tmp_path, name)

    (tmp_path / f"{name}.meta.json").unlink()
    with pytest.raises(ValueError):
        load_run(tmp_path, name)


def test_listing_runs_reports_the_pair_and_the_outcome(tmp_path: Path) -> None:
    session = _finished_session(seed=103)
    save_run(tmp_path, session)

    runs = list_runs(tmp_path)

    assert len(runs) == 1
    assert runs[0]["seed"] == session.seed
    assert runs[0]["player_count"] == session.rule_config.player_count
    assert isinstance(runs[0]["human_seat_won"], bool)


def test_the_sidecar_meta_carries_the_outcome(tmp_path: Path) -> None:
    """perf-web 票 01：胜负在**落盘那一刻**定格进侧车元数据（列表因此不必解析记录流）。"""
    from sgs_web.replay import read_run_meta

    session = _finished_session(seed=103)
    journal = save_run(tmp_path, session)
    name = journal.name[: -len(".jsonl")]

    meta = read_run_meta(tmp_path, name)

    assert isinstance(meta.get("human_seat_won"), bool), meta.get("human_seat_won")
    # 与"真去读记录流"的旧算法一致（终局记录的 winners 里有没有人类座位）。
    assert meta["human_seat_won"] is (meta["human_seat"] in session.records()[-1].winners)


# ---------------------------------------------------------------------------
# 询问策略位（table-ux-overhaul 票 02 / spec §2 Q4 + §3 注①）
#
# 票 02 只落管道、不接窗口（预筛口零调用点 ⇒ 记录流逐字节不变，硬验收见
# tools/check_goldens.sh）；票 05 把五处 A 类窗口接上去，本节因此多了一条**消费者**断言：
# 同一扇真实的无懈窗口，装"引擎缺省"和"网页缺省"两份策略，问到的座位不一样。
# ---------------------------------------------------------------------------


class _PlaysTheTrick:
    """出牌阶段使用**指定的那一张**牌，其余询问一律按 :class:`PassPlayer` 答。

    只服务 :func:`_nullify_window_askers` 的驱动：让"无懈窗口"真的由一次锦囊结算开出来，
    而不是手搓一个合成载荷（``CODING_STANDARDS.md`` §6）。
    """

    def __init__(self, type_id: str) -> None:
        self.type_id = type_id
        self.done = False

    def respond(self, query):  # noqa: ANN001 - 与 Participant 协议一致
        if not self.done and query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == self.type_id:
                    self.done = True
                    return action
        return PassPlayer().respond(query)


def _nullify_window_askers(ask_policy: AskPolicy) -> list[int]:
    """一扇**真实**无懈窗口里被问到的座位：座位 0 用锦囊（手里没有无懈）、座位 1 空手。"""
    pack = load_content_pack(deck_profile="standard_108")
    trick = cards_of_type(pack, "ex_nihilo")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(trick,)), SeatSpec()],
        deck=deck_excluding(pack, trick),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11, ask_policy=ask_policy)
    run_queries(
        engine,
        [_PlaysTheTrick("ex_nihilo"), PassPlayer()],
        lambda e: ran_timing(e, Timing.RESOLVE_END),
    )
    return [
        record.query.actor
        for record in engine.records
        if record.kind == "query"
        # `RespondQuery.kind` 是报文值（`"RESPOND"`），按 ``==`` 比 enum（str 枚举两边相等）。
        and record.query.kind == QueryKind.RESPOND
        and record.query.cause is WindowCause.NULLIFY
        and record.query.target == 0
    ]


def test_the_ask_policy_defaults_off_at_the_engine_and_on_in_a_web_session() -> None:
    """Q4(a)：引擎缺省 OFF（金录像 / 旧录像逐字节可复现），网页会话缺省 ON。

    两档都从**真实构造路径**读：引擎走 ``Engine.new_game``、会话走 ``Session.__init__``，
    并且断言会话的配置**真的落到了它自己的引擎上**（否则"网页缺省 ON"只是一句注释）。
    """
    pack = load_content_pack(deck_profile="standard_108")
    engine = Engine.new_game(
        seed=1,
        rule_config=validate_rule_config(TWO_PLAYERS),
        pack=pack,
    )
    assert engine.ask_policy == AskPolicy(), "引擎缺省必须是 OFF（不为旧调用方打开新策略）"
    assert engine.ask_policy.auto_skip is False

    session = Session(seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    assert session.ask_policy.auto_skip is True, "网页会话缺省 ON（玩家立刻看到效果）"
    assert session.engine.ask_policy == session.ask_policy, "会话配置必须落到引擎上"

    explicit_off = Session(
        seed=1, ai="random", timeout_seconds=None, ask_policy=AskPolicy(), **TWO_PLAYERS
    )
    assert explicit_off.engine.ask_policy.auto_skip is False, "显式 OFF 必须能盖过网页缺省"


def test_a_web_session_defaults_the_policy_on_and_the_engine_defaults_it_off() -> None:
    """票 05：票 02 的两份**真实缺省**各有**消费者**——同一扇无懈窗口问到的座位不一样。

    缺省值本身由 ``test_the_ask_policy_defaults_off_at_the_engine_and_on_in_a_web_session``
    钉住（本用例不重复那三条断言，也不重写预筛口判据）；这里只钉"它们真的改变窗口行为"：
    引擎缺省 ⇒ 照问全场（旧口径逐字节可复现），网页会话缺省 ⇒ 空手座位连询问都不发。
    两份策略都从**真实构造路径**取（``Engine.new_game`` / ``Session.__init__``），不写
    ``AskPolicy(auto_skip=...)`` 字面量——判据因此读的是产品缺省，不是测试自造的配置。
    """
    engine = Engine.new_game(
        seed=1,
        rule_config=validate_rule_config(TWO_PLAYERS),
        pack=load_content_pack(deck_profile="standard_108"),
    )
    session = Session(seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS)

    # 座位 0 刚把锦囊用掉、座位 1 空手：两个人都没有能打出【无懈可击】的牌。
    assert _nullify_window_askers(engine.ask_policy) == [0, 1], (
        "引擎缺省 OFF ⇒ 无懈窗口照问全场（旧口径逐字节可复现）"
    )
    assert _nullify_window_askers(session.ask_policy) == [], (
        "网页缺省 ON ⇒ 没有任何办法打出【无懈可击】的座位连询问都不发"
    )


def _nullify_window_state():
    """一扇合成的无懈窗口局面：座位 0 手里有一张【无懈可击】，座位 1 空手。"""
    pack = load_content_pack(deck_profile="standard_108")
    nullify = cards_of_type(pack, "nullify")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(nullify,)), SeatSpec()],
        deck=deck_excluding(pack, nullify),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    return state


def _nullify_window_context(engine, *, skip_if_empty: bool = True):
    """一扇无懈窗口的**同一份**载荷（`Engine.respond_context` 建，预筛口只收它）。"""
    from sgs.effects import NULLIFY_RESPONSE_CARD

    return engine.respond_context(
        None,
        0,
        cause=WindowCause.NULLIFY,
        required=NULLIFY_RESPONSE_CARD,
        mode=RespondMode.USE,
        skip_if_empty=skip_if_empty,
    )


def test_the_prefilter_helper_picks_no_candidate_beyond_pass_as_askable() -> None:
    """预筛口 = "除 ``Pass`` 外还有没有候选"；两档输入（会话策略 + 窗口类别位）缺一不可。

    - 策略 ON 且窗口声明可跳过：只有 ``Pass`` 的座位不 askable，有真牌的座位 askable；
    - 策略 OFF（引擎缺省）：照问——旧口径逐字节可复现；
    - 窗口没声明可跳过：照问——判据由调用方按类别给，预筛口不替它猜。

    类别位住在**窗口建的那一份载荷**里（R2 的统一形状）：预筛口只收 `ctx`，不再收
    `skip_if_empty=` 参数，所以"这一问可不可跳过"只有一个声明点。
    """
    state = _nullify_window_state()
    engine = Engine.from_state(state, seed=11, ask_policy=AskPolicy(auto_skip=True))

    context = _nullify_window_context(engine)
    assert engine.should_ask_respond(0, context) is True, "有真【无懈可击】的座位必须被问"
    assert engine.should_ask_respond(1, context) is False, "只有 Pass 的座位不该被问"

    off_engine = Engine.from_state(_nullify_window_state(), seed=11)
    assert off_engine.should_ask_respond(1, context) is True, "引擎缺省 OFF ⇒ 照问"

    no_category_bit = _nullify_window_context(engine, skip_if_empty=False)
    assert engine.should_ask_respond(1, no_category_bit) is True, (
        "窗口没声明「可以跳过」⇒ 照问（预筛口不按候选猜类别）"
    )


def test_the_prefilter_helper_does_not_consume_a_query_slot() -> None:
    """预筛是**纯预览**（与 ``respond_candidates`` 同一姿态）：不建询问、不记、不耗序号。"""
    from sgs.effects import NULLIFY_RESPONSE_CARD

    session = Session(seed=13, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    pending = session.pending
    assert pending is not None, "建局后应当停在一个询问上"
    before = (pending.seq, len(session.records()))
    engine = session.engine

    for seat in range(session.rule_config.player_count):
        decided = engine.should_ask_respond(
            seat,
            engine.respond_context(
                None,
                seat,
                cause=WindowCause.NULLIFY,
                required=NULLIFY_RESPONSE_CARD,
                mode=RespondMode.USE,
                skip_if_empty=True,
            ),
        )
        assert decided in (True, False)

    after = session.pending
    assert after is pending, "预筛不得换掉当前挂起的询问"
    assert (after.seq, len(session.records())) == before, (
        "预筛不得消耗询问序号，也不得往记录流里写任何一条"
    )


def test_the_sidecar_meta_freezes_the_ask_policy_and_replay_restores_it(
    tmp_path: Path,
) -> None:
    """会话事实：策略进侧车 meta，回放按它重建引擎；旧录像没有该字段 ⇒ 引擎缺省 OFF。"""
    from sgs_web.replay import engine_from_meta, read_run_meta

    def _round_trip(session: Session) -> dict:
        journal = save_run(tmp_path, session)
        return read_run_meta(tmp_path, journal.name[: -len(".jsonl")])

    off_meta = _round_trip(_finished_session(seed=107, ask_policy=AskPolicy(auto_skip=False)))
    assert off_meta["ask_policy"] == {"auto_skip": False}
    assert engine_from_meta(off_meta).ask_policy == AskPolicy(auto_skip=False)

    on_meta = _round_trip(_finished_session(seed=109))
    assert on_meta["ask_policy"] == {"auto_skip": True}, "网页会话缺省 ON 必须被冻结"
    assert engine_from_meta(on_meta).ask_policy == AskPolicy(auto_skip=True)

    legacy = {key: value for key, value in on_meta.items() if key != "ask_policy"}
    assert engine_from_meta(legacy).ask_policy == AskPolicy(), (
        "本票之前的录像没有该字段 ⇒ 回放必须回落引擎缺省 OFF（旧行为可复现）"
    )


def test_listing_runs_never_parses_the_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """perf-web 票 01：列表**只读侧车元数据**。

    旧实现为算胜负对每局 `read_journal`（仓里实测 908MB / 257 局 ≈ 48s，且每局终局都跑）。
    这里把 `read_journal` 换成"一调就炸"：列表还能返回 ⇒ 记录流一个字节都没被解析。
    """
    import sgs_web.replay as replay_module

    session = _finished_session(seed=103)
    save_run(tmp_path, session)

    def _forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("list_runs 不许解析记录流（胜负已在 meta 里）")

    monkeypatch.setattr(replay_module, "read_journal", _forbidden)

    runs = list_runs(tmp_path)

    assert len(runs) == 1 and isinstance(runs[0]["human_seat_won"], bool)


def test_a_legacy_meta_without_the_outcome_lists_as_unknown(tmp_path: Path) -> None:
    """旧录像没有 `human_seat_won` ⇒ 列表给 ``None``（回放页「—」），**不**回落读记录流。"""
    session = _finished_session(seed=103)
    journal = save_run(tmp_path, session)
    name = journal.name[: -len(".jsonl")]
    meta_path = tmp_path / f"{name}.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta.pop("human_seat_won")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    runs = list_runs(tmp_path)

    assert len(runs) == 1
    assert runs[0]["human_seat_won"] is None


def test_the_registry_drops_old_finished_sessions_after_saving(tmp_path: Path) -> None:
    """perf-web 票 01：终局落盘成功后回收较旧的已终局会话（未终局的绝不回收）。

    顺序按**落盘先后**（不是创建先后）：这里刻意先建一局不玩的（活的），再依次打完三局。
    """
    from sgs_web.serve import KEEP_FINISHED_SESSIONS, GameRegistry

    registry = GameRegistry(runs_dir=tmp_path)
    live = registry.create(
        {"player_count": 2, "ai": "random", "seed": 11, "timeout_seconds": None}
    )
    finished: list[str] = []
    for seed in (7, 8, 9):
        session = registry.create(
            {"player_count": 2, "ai": "random", "seed": seed, "timeout_seconds": None}
        )
        _play_to_end(session)
        assert session.finished
        registry.save_if_finished(session)
        finished.append(session.session_id)

    # 保留"最近 KEEP 局"：最老的那局被回收，最近的都还在；未终局的一局不受影响。
    assert KEEP_FINISHED_SESSIONS >= 1
    assert finished[0] not in registry.sessions
    assert all(session_id in registry.sessions for session_id in finished[-KEEP_FINISHED_SESSIONS:])
    assert live.session_id in registry.sessions
    with pytest.raises(KeyError):
        registry.get(finished[0])
    # 回收的是**内存里的会话**，录像仍在（回放走文件）。
    assert len(list(tmp_path.glob("*.jsonl"))) == 3


# ---------------------------------------------------------------------------
# table-ux-overhaul 票 01：性能（派生通道游标化 / 会话回收 / 事件流上限）
# ---------------------------------------------------------------------------


def test_the_view_payload_never_json_round_trips_the_record_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """票 01：`view()` 不许再用 canonical JSON 文本往返来派生任何东西。

    旧实现里四条派生通道（skill / damage / card / life_loss）**只为算 `last_seq`** 就把
    整条记录流 `model_dump + json.dumps + json.loads` 一遍；`visible_record` 也走同一条
    文本往返。实测 N=6612 条记录时单次 `view()` 2.7 s，其中四条通道合计 2.38 s。

    这里把 `record_json` 换成"一调就炸"：`view()` 照常返回 ⇒ 视图路径一个字节都没被
    JSON 文本往返过（与 perf-web 票 01 对 `list_runs` / `read_journal` 的做法同型）。
    """
    import sgs_web.projection as projection_module
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir=tmp_path)
    session = registry.create(
        {"player_count": 2, "ai": "random", "seed": 103, "timeout_seconds": None}
    )
    # 票 14：先取一次增量把引擎推到人类的第一个询问（建局响应止于 GAME_START）。
    registry.advance_clock(session)

    def _forbidden(*args: object, **kwargs: object) -> str:
        raise AssertionError("view() 不许把记录流做 JSON 文本往返（派生通道只读属性）")

    monkeypatch.setattr(projection_module, "record_json", _forbidden)

    body = registry.view(session, after=-1, logs_after=0)

    kinds = {record["kind"] for record in body["records"]}
    assert "header" in kinds and "query" in kinds, f"视图必须照常返回记录：{kinds}"
    assert body["snapshot"] and body["pending"], "视图载荷不得因禁用文本往返而残缺"


def test_an_abandoned_session_is_pruned_when_a_new_one_is_created(tmp_path: Path) -> None:
    """票 01：中途放弃的局不再常驻内存——建新局时回收"久未访问的未终局会话"。

    旧口径只在 `save_if_finished` 里回收 ⇒ 只有**打到终局**的局才会被回收；中途放弃
    （关掉标签页、输了就跑）的局永远留在 `GameRegistry.sessions` 里，实测每局峰值
    +9~23 MB（RSS 47→64→87→101→110 MB / 4 局）——这是"同一进程第二局也卡"的机制。

    判据 = **最后访问时刻**：久未访问且未终局 ⇒ 下一次 `create` 时回收（`get()` 抛
    `KeyError`，HTTP 层 404）。近期还访问过的不回收——同一个进程里可能还有页面在轮询。
    """
    from sgs_web.serve import ABANDONED_SESSION_SECONDS, GameRegistry

    registry = GameRegistry(runs_dir=tmp_path)
    abandoned = registry.create(
        {"player_count": 2, "ai": "random", "seed": 11, "timeout_seconds": None}
    )
    keeper = registry.create(
        {"player_count": 2, "ai": "random", "seed": 12, "timeout_seconds": None}
    )
    # 放弃的那局：没有终局，也没人再来轮询 —— 最后访问时刻停在很久以前。
    abandoned.last_access = keeper.last_access - ABANDONED_SESSION_SECONDS - 1.0

    fresh = registry.create(
        {"player_count": 2, "ai": "random", "seed": 13, "timeout_seconds": None}
    )

    assert abandoned.session_id not in registry.sessions, "久未访问的未终局会话必须被回收"
    with pytest.raises(KeyError):
        registry.get(abandoned.session_id)
    assert keeper.session_id in registry.sessions, "近期访问过的未终局会话不许回收"
    assert fresh.session_id in registry.sessions


def test_the_view_only_derives_the_new_narrative_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """票 01：叙事只派生**新增的那一段**，不再从头重建再按 seq 过滤（176–201 ms/次）。

    判据落在真实的 `view()` 上：首屏取全量（建缓存），之后每批只把**新记录**喂给生成器。
    这里数 `narrative._payload` 的调用次数——它就是"一条记录 → 叙事"的唯一入口
    （旧实现每请求调用 N 次，新实现只调用本批条数次）。
    """
    import sgs_web.narrative as narrative_module
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir=tmp_path)
    session = registry.create(
        {"player_count": 2, "ai": "random", "seed": 103, "timeout_seconds": None}
    )
    first = _settle(registry, session)
    assert first["narrative"], "前置：首屏必须有叙事条目"
    cursor = first["cursor"]
    session.submit_answer(session.pending.legal_actions[0])
    expected = narrative_module.narrative_after(
        session.records(),
        after=cursor,
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    assert expected, "前置：这一批必须真的有新叙事（否则本条测不到东西）"

    seen: list[object] = []
    original = narrative_module._payload

    def _counting(record: object) -> dict[str, object]:
        seen.append(record)
        return original(record)

    monkeypatch.setattr(narrative_module, "_payload", _counting)

    body = registry.view(session, after=cursor, logs_after=0)

    assert body["narrative"] == expected, "增量叙事必须与整份重建的结果逐条相同"
    assert len(seen) == len(session.records_after(cursor)), (
        f"只派生新增的那一段：喂了 {len(seen)} 条，本批 {len(session.records_after(cursor))} 条"
    )


def test_the_event_log_keeps_a_bounded_number_of_nodes() -> None:
    """票 01：`#t-log` 只留最近 `LOG_ITEM_LIMIT` 条（垫片里数 `#t-log` 子节点）。

    旧实现每条记录一枚 `<li>` 且只增不减（一局 4671 条 ≈ 4671 个节点），每一步的
    `scrollIntoView` 都随子树线性变贵。这里把**真的** `log.js` 放进最小 DOM 垫片，走
    **生产入口**（`appendNarrativeEntry` 简易档 / `appendLog` 完整档）各喂 2×上限条数，
    再数 `#t-log` 的子节点：必须停在同一个上限，且留下的是**最新**的那几条。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    probe = REPO_ROOT / "tests" / "support" / "log_cap_probe.mjs"
    assert probe.is_file(), f"缺少事件流上限探针：{probe.relative_to(REPO_ROOT)}"

    result = subprocess.run(
        [node, str(probe.relative_to(REPO_ROOT))],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, (
        f"事件流上限探针失败（exit {result.returncode}）：\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    payload = json.loads(result.stdout)
    limit = payload["limit"]
    appended = payload["appended"]

    assert isinstance(limit, int) and 0 < limit < appended, (
        f"事件流必须有上限（喂了 {appended} 条）：limit={limit}"
    )
    assert payload["narrativeNodes"] == limit, (
        f"叙事档必须停在 {limit} 条：{payload['narrativeNodes']}"
    )
    assert payload["logNodes"] == limit, (
        f"完整档必须停在 {limit} 条：{payload['logNodes']}"
    )
    assert payload["newestKept"] is True, "留下的必须是最新的那几条（从头部摘）"


def test_the_replay_api_carries_the_queries_and_zone_moves_the_page_draws(tmp_path: Path) -> None:
    """W4-6：回放页的询问面板 / 手牌 / 装备 / 判定 / 处理区**只能**从这份 API 读。

    记录流是**全知**的（上帝视角），故回放页不需要第二份投影：``query`` 记录带询问文案与
    候选，``card_move`` 记录带 ``from_zone`` / ``to_zone``，手牌与装备 / 判定 / 处理区都能
    由增量重建。这里钉的是"API 不把这些字段裁掉"——裁掉时页面会静默变成空壳。
    """
    # 换池历史：神吕蒙移动版进池（57 → 58）后 seed 1 的 2 人局不再走过"带槽位的选牌"；
    # 按同一判据（终局 + 至少一条带非空 slots 的 SELECT_CARDS + 牌移动覆盖
    # hand / equip / judge / processing）从 1 重扫到 **seed 3**。
    # sp5-mayunlu-panjun 票 01 / 02（池 98 → 100）后 seed 3 没有判定区的牌移动 ⇒ 按同一
    # 判据重扫，取 **seed 9**（终局、slots 非空、四个区都覆盖）。
    # doudizhu 票 01：默认档翻到 160 会换牌堆（seed 9 不再有装备区的牌移动）⇒ 显式钉
    # standard_108——本用例测的是回放 API 的字段，不是产品默认档。
    session = _finished_session(seed=9, pack=load_content_pack(deck_profile="standard_108"))
    save_run(tmp_path, session)
    name = next(tmp_path.glob("*.jsonl")).name[: -len(".jsonl")]

    loaded = load_run(tmp_path, name)
    records = loaded["records"]

    queries = [record["query"] for record in records if record["kind"] == "query"]
    assert queries, "回放页要画询问面板，记录流里必须有 query 记录"
    assert any(query["prompt"] for query in queries), "询问记录必须带文案（回放页直接显示它）"
    assert any(query["legal_actions"] for query in queries), "询问记录必须带候选（回放页列出它们）"
    assert all(query["view"]["players"] for query in queries), (
        "询问记录必须带逐座位公开事实（回放页的体力 / 存活初值读它）"
    )
    assert any(query.get("slots") for query in queries), (
        "选择面询问必须带 slots（回放页画槽位与区域）"
    )

    moves = [record for record in records if record.get("delta_type") == "card_move"]
    zones = {
        zone
        for record in moves
        for zone in (record["from_zone"]["zone"], record["to_zone"]["zone"])
    }
    assert {"hand", "equip", "judge", "processing"} <= zones, (
        f"回放页要画手牌 / 装备 / 判定 / 处理区，记录流里的牌移动必须覆盖这些区；实得 {sorted(zones)}"
    )

    assert loaded["meta"]["player_count"] == session.rule_config.player_count
    assert loaded["meta"]["human_seat"] == session.human_seat, "回放页靠它标出「本局人类」"


def test_the_three_hero_pool_states_stay_distinguishable() -> None:
    """``"enabled"``（标准局）/ ``None``（无武将）/ 序列，三态必须分得开（否则侧车会重放错局）。"""
    enabled = Session(seed=107, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    none = Session(seed=107, ai="random", timeout_seconds=None, hero_pool=None, **TWO_PLAYERS)
    explicit = Session(
        seed=107, ai="random", timeout_seconds=None, hero_pool=("liubei", "sunquan"), **TWO_PLAYERS
    )

    assert all(hero is not None for hero in enabled.hero_assignments)
    assert none.hero_assignments == (None, None)
    assert explicit.hero_assignments == ("liubei", "sunquan")


# ---------------------------------------------------------------------------
# 7. 技能清单（刀 4 后端片）：只给自己的、名称/类型/锁定/可用性都可核
# ---------------------------------------------------------------------------


def test_the_session_view_carries_the_human_seats_skills() -> None:
    """**响应体**必须带本人技能清单——引擎下发的可见面里没有技能，前端无从画按钮。

    注意这条打的是 `GameRegistry.view`（HTTP 层真正下发的那个 dict）这一**缝**，
    不是直接调 `build_skills`：直接调函数会漏掉"接线断了"这一类回归。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    # 判据（未放宽）：人类座位发到**标准版**武将（界将的显示归票 19，名称解析仍读内容包表）。
    # M6 票 18 换池（版本 50 → 54）后 20261001 的人类是界夏侯惇，按同一判据
    # （人类座位发到**标准版**武将）重扫到 20261002；神吕蒙移动版进池（57 → 58）后
    # 20261002 的人类是**非主公的曹操**（缺【护驾】）⇒ 按同一判据重扫到 20260991（吕蒙）。
    # lin-batch 票 03 再把默认池加到 86 / 57（加林包移动版徐晃）后，20260991 的人类成了
    # **界吕蒙**（非标准版）⇒ 按同一条判据重扫（20260990 … 20260952 各自落在别的扩展版
    # 武将上），**20260989** 是首个命中（标准版许褚【裸衣】）。替换只换种子，不换判据。
    session = registry.create(
        {"player_count": 8, "ai": "heuristic", "seed": 20260989, "timeout_seconds": None}
    )
    payload = registry.view(session, after=-1, logs_after=0)

    assert "skills" in payload, "响应体里没有 skills（接线断了）"
    assert payload["skills"], "本人应当有技能"
    skills = payload["skills"]

    hero_id = session.hero_assignments[session.human_seat]
    assert hero_id is not None
    from sgs.data import load_heroes

    expected = {skill.name for skill in load_heroes(session.pack.pack_id).by_id(hero_id).skills}
    assert {skill["name"] for skill in skills} == expected, "技能清单必须与该武将的武将面一致"


def test_the_session_view_keeps_a_suppressed_skill_for_the_button_icon() -> None:
    """HTTP 响应里的按钮清单不能把失效技能整条吃掉（否则前端没有地方画禁止图标）。

    打的是 ``GameRegistry.view`` 这条真实缝：先建一局，再让引擎写一条座位级失效记录，
    响应体的 ``skills`` 仍要保留该技能，并带 ``state = suppressed`` / ``available = false``。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {
            "player_count": 2,
            "ai": "heuristic",
            "human_seat": 0,
            "seed": 20261012,
            "timeout_seconds": None,
            "my_hero": "guanyu",
        }
    )
    assert session.hero_assignments[0] == "guanyu", "点将未生效，失效技能没有对照"

    def wusheng(payload: dict) -> dict:
        return next(entry for entry in payload["skills"] if entry["skill_id"] == "hero.guanyu.wusheng")

    assert wusheng(registry.view(session, after=-1, logs_after=0))["state"] == "active"

    session.engine.suppress_skills(0, "hero.jie_machao.tieqi")
    suppressed = wusheng(registry.view(session, after=-1, logs_after=0))
    assert suppressed["state"] == "suppressed", "响应体没有失效态，前端画不出禁止图标"
    assert suppressed["available"] is False


def test_the_marker_own_effect_is_not_listed_as_a_skill() -> None:
    """「营」的**标记自身效果**不是技能：按钮区 / 武将详情都不列它（lei-shenganning 票 01）。

    它的效果由 `Marker.effect` 指向的那条定义**照常生效**，但持有者并没有"学会"任何东西——
    列进按钮区就会出现一个点不动的幻影技能（名字还只能是短 id `jieying_mark`）。
    """
    from sgs_web.projection import build_skills, seat_skill_display

    session = Session(
        seed=7,
        ai="heuristic",
        timeout_seconds=None,
        player_count=8,
        my_hero="shen_ganning",
    )
    seat = session.human_seat
    session.engine.add_marker(
        None,
        seat,
        name="营",
        source_seat=seat,
        source_skill_id="hero.shen_ganning.jieying",
        count=1,
        effect="hero.shen_ganning.jieying_mark",
    )

    listed = {entry["skill_id"] for entry in build_skills(session, seat)}
    assert "hero.shen_ganning.jieying" in listed, "构造：这一座位真的拥有【劫营】（标记的来源）"
    assert "hero.shen_ganning.jieying_mark" not in listed, "标记自身效果不进技能按钮区"
    assert {entry["skill_id"] for entry in seat_skill_display(session, seat)}.isdisjoint(
        {"hero.shen_ganning.jieying_mark"}
    ), "武将详情也不列它"


def test_every_skill_entry_carries_type_lock_and_availability() -> None:
    """可操作清单的**键集合**（界面按它摆按钮）。

    ``owner``（bug-batch 票 01 / R12）是那次收口新加的一格：清单按 `(owner, skill_id)`
    去重，条目必须说清"这是谁的实例"（跨座位授予的【黄天】与本人技能同列）。
    """
    # jie-shan-batch 票 03：界姜维进池（177 → 178）后种子 7 的发将面含「跨座位授予」的
    # 技能（清单里出现别人的 owner）⇒ 按同一条判据从 1 起重扫、只换失效的那一颗 = 1。
    session = Session(seed=1, ai="heuristic", timeout_seconds=None, player_count=8)
    base_keys = {
        "skill_id",
        "name",
        "skill_type",
        "locked",
        "carrier",
        # R12：实例持有者（去重键的另一半）
        "owner",
        # M6 票 19 / 用户报障：☆ 标记 + 三态（失效保留在按钮清单，失去不列）
        "star",
        "state",
        "available",
        "preactivated",
        "description",
        # skill-detail-ux 票 03：术语分段（与 /api/heroes 同一份形状，前端零解析）
        "description_segments",
        "ui",
    }
    for entry in build_skills(session, session.human_seat):
        # mo-guanyu 票 01：人签面轮到达人有等级技能的武将（【武魔】level_max=4）——投影对
        # `level_max > 1` 的技能**多给 `level` / `level_max` 两个键**（`projection.skill_entry`），
        # 其余键集不变；两键成对出现。
        level_keys = {"level", "level_max"} if "level" in entry else set()
        # skill-detail-ux 票 03：覆盖层里有逐级文案时才多 `levels` + `level_segments`
        # （这一局没有覆盖层 ⇒ 两格都不出现）；成对出现。
        text_keys = {"levels", "level_segments"} if "levels" in entry else set()
        assert set(entry) == base_keys | level_keys | text_keys
        assert ("level_segments" in entry) == ("levels" in entry), "逐级文案与逐级分段成对"
        if level_keys:
            assert 1 <= entry["level"] <= entry["level_max"] > 1
        assert entry["owner"] == session.human_seat, "本人实例的 owner 就是座位号"
        assert entry["description"], "U1-04b：每条技能都要带服务端下发的全文"
        assert "".join(part["text"] for part in entry["description_segments"]) == entry[
            "description"
        ], "分段必须能原地拼回描述"
        assert isinstance(entry["locked"], bool)
        assert isinstance(entry["available"], bool)
        assert isinstance(entry["preactivated"], bool)
        # 技能类型的**闭集**（`03`（§4「技能描述模型」））：普通 / 主公 / 限定 / 觉醒。huo-mobile-batch 票 02
        # 之前池里恰好没有落在这名玩家身上的限定技，故这条断言写死成两档——【涅槃】是
        # 第一条会出现在这具身体上的 LIMITED。
        assert entry["skill_type"] in ("NORMAL", "LORD", "LIMITED", "AWAKENING")
        assert entry["carrier"] in ("HERO", "EQUIPMENT")
        # `ui` 是**表现层契约**：改键名必须同时改 app.js 的读法（同候选索引的姿态）。
        assert set(entry["ui"]) == {
            "requirement",
            "passive",
            "convert_sources",
        }, f"技能界面提示的键集合变了：{sorted(entry['ui'])}"
        assert isinstance(entry["ui"]["passive"], bool)
        assert isinstance(entry["ui"]["convert_sources"], list)


def test_equipment_skills_are_listed_under_the_equipment_card_name() -> None:
    """装备技能与武将技能**同列**：中文名 = 装备牌名、``carrier`` = ``EQUIPMENT``。

    报障原文：「将装备技能也按照规则绘制按钮，和武将技能放在一起」。原实现按"武将面里
    有没有这个短 id"取名，装备技能没有中文名 ⇒ 整条被 ``continue`` 掉（地图 D20 的旧登记）。
    判据：给座位装一张【诸葛连弩】，清单里必须出现 ``equip.crossbow`` 且名字为"诸葛连弩"；
    武将技能仍在同一份清单里。
    """
    from types import SimpleNamespace

    pack = _context_pack()
    crossbow = cards_of_type(pack, "crossbow")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="guanyu", equip=(crossbow,))],
    )
    engine = Engine.from_state(state, seed=1)
    entries = build_skills(SimpleNamespace(engine=engine, pending=None), 0)
    by_id = {entry["skill_id"]: entry for entry in entries}

    equip = by_id.get("equip.crossbow")
    assert equip is not None, "装备技能必须出现在清单里（不再因没有中文名被略去）"
    assert equip["name"] == "诸葛连弩", "中文名取装备牌名"
    assert equip["carrier"] == "EQUIPMENT"
    assert equip["locked"] is True, "【诸葛连弩】是锁定技"
    assert equip["available"] is False, "没有 ActivateSkill 候选 ⇒ 不可点"
    assert any(entry["carrier"] == "HERO" for entry in entries), "武将技能与它同列"


def test_the_realm_effect_is_not_in_the_skill_button_list() -> None:
    """mo-realm 票 02：魔境效果（`carrier=REALM`）**不进**技能按钮区。

    同 `MARKER` / `CARD_TAG` 的既有姿态：魔境是引擎级状态（`Player.realm_id`），不是武将牌
    上的技能 ⇒ `build_skills` 把它挡在按钮清单之外（否则会多出一个点不动的幻影按钮），
    它自己的显示面是座位上的**魔境标签**（`hero_tags` 的 `realm` 那一行）。
    """
    from types import SimpleNamespace

    from sgs.skills import MO_YOUSIJING
    from sgs.skills.hero_mo_guanyu import MO_ZHELIE

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="mo_caozhi"), SeatSpec(hero="mo_guanyu")],
    )
    engine = Engine.from_state(state, seed=1)
    assert engine.enter_realm(None, 0, MO_YOUSIJING) is True
    assert engine.enter_realm(None, 1, MO_ZHELIE) is True

    listed = {
        entry["skill_id"]
        for entry in build_skills(SimpleNamespace(engine=engine, pending=None), 0)
    }
    assert MO_YOUSIJING not in listed, "幽思境（魔境效果）不进技能按钮区"
    assert MO_ZHELIE not in listed, "鸷烈境（魔境效果）不进技能按钮区"
    assert "hero.mo_caozhi.shiwei" in listed, "对照：同一座位的武将技能照常在清单里"

    # 显示面照旧在：座位标签给出魔境 id / 名字 / 入境序（前端常驻层单槽的契约）。
    tags = {
        tag["tag"]: tag
        for tag in visible_snapshot(
            SimpleNamespace(engine=engine, human_seat=0, pack=pack)
        )["players"][0]["hero_tags"]
    }
    assert tags["realm"]["label"] == "幽思境"
    assert tags["realm"]["realm_id"] == MO_YOUSIJING
    assert tags["realm"]["realm_order"] == 1


def test_every_seat_carries_the_public_skill_list_for_the_detail_window() -> None:
    """U1-06：详情模态对**每个**座位都要有武将技能 / 装备技能。

    武将牌是公开信息（`PlayerPublic.hero` 的 docstring），故详情里的技能清单也可以对
    所有座位下发；它是**只读展示**清单，不带 `available` / `preactivated` /
    `ui.convert_sources`——那三样读的是**当前询问与本人手牌**，对别人就是暗置信息。
    """
    # 种子的判据（判据未放宽）：快照必须发生在**任何 AI 回合之前**——人类座位是主公、
    # 由他开局，故此刻没有任何座位装备过牌，详情清单里只有武将技能（下面断的就是它）。
    # M6 P0 票 02 换池（启用池 22 名）后原 seed 20261012 的人类不再是主公、AI 回合先跑，
    # 座位 3 已装上两张装备；按同一判据重扫到 20261016（人类主公、四座清单全 HERO）。
    # M6 票 12 起默认池是标 / 界混合池，而详情清单的名称解析仍读内容包表（界将的显示归
    # 票 19）；按**同一判据**再扫到 20261023（人类主公、四座都发到标准版、清单全 HERO）。
    session = Session(seed=20261023, ai="heuristic", timeout_seconds=None, player_count=4)
    snapshot = visible_snapshot(session)

    assert len(snapshot["players"]) == 4
    for payload, player in zip(snapshot["players"], session.engine.state.players, strict=True):
        skills = payload["skills"]
        operable = {entry["skill_id"]: entry for entry in build_skills(session, player.seat)}
        assert skills, f"座位 {player.seat} 的详情没有技能"
        assert {skill["skill_id"] for skill in skills} == set(operable), (
            f"座位 {player.seat} 的详情清单与可操作清单的技能 id 必须一致"
        )
        for skill in skills:
            assert skill["name"] == operable[skill["skill_id"]]["name"], (
                f"{skill['skill_id']} 的名字在两个清单里漂了"
            )
            assert skill["locked"] == operable[skill["skill_id"]]["locked"]
            assert skill["carrier"] == operable[skill["skill_id"]]["carrier"]
        assert [skill["carrier"] for skill in skills] == ["HERO"] * len(skills)
        for skill in skills:
            assert set(skill) == {
                "skill_id",
                "name",
                "skill_type",
                "locked",
                "carrier",
                # M6 票 19：☆ 标记 + 三态（active / suppressed / lost）
                "star",
                "state",
                "description",
                # skill-detail-ux 票 03：术语分段（与可操作清单同一份）
                "description_segments",
                "ui",
            }, f"详情技能的键集合变了：{sorted(skill)}"
            assert skill["star"] is False and skill["state"] == "active", (
                "这一局的四座都在开局，没有 ☆ / 失效 / 失去"
            )
            assert set(skill["ui"]) == {"passive"}
            assert skill["description"] != "暂无描述", f"{skill['skill_id']} 没有描述"


def test_the_detail_skill_list_puts_hero_skills_before_equipment_and_keeps_virtual_grants() -> None:
    """U1-06：「装备技能」= 装备区 + 虚拟装备；顺序武将在前、装备在后。

    合成局面（`build_state`）里给关羽一张【诸葛连弩】+ 一条虚拟【八阵】授予：
    详情清单必须是「武将技能 → 实体装备技 → 虚拟装备技」，且名字取装备牌名。

    hero-portraits 票 05：描述是**裁切版**（`display_skill_description`）——详情与首页右栏
    从此同一份口径；`equip.eight_diagrams` 的原文带「本仓实现」注记，正好当取样。
    """
    from types import SimpleNamespace

    pack = _context_pack()
    crossbow = cards_of_type(pack, "crossbow")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(
                hero="guanyu",
                equip=(crossbow,),
                virtual_equipment=("equip.eight_diagrams",),
            ),
            SeatSpec(hero="sunquan"),
        ],
    )
    engine = Engine.from_state(state, seed=1)

    entries = seat_skill_display(SimpleNamespace(engine=engine), 0)

    assert [entry["skill_id"] for entry in entries] == [
        "hero.guanyu.wusheng",
        "equip.crossbow",
        "equip.eight_diagrams",
    ], "详情必须武将技能在前、装备技能（含虚拟授予）在后"
    assert [entry["carrier"] for entry in entries] == ["HERO", "EQUIPMENT", "EQUIPMENT"]
    by_id = {entry["skill_id"]: entry for entry in entries}
    assert by_id["equip.crossbow"]["name"] == "诸葛连弩"
    assert by_id["equip.crossbow"]["locked"] is True
    assert by_id["equip.eight_diagrams"]["name"] == "八卦阵"
    from sgs_web.descriptions import display_skill_description

    assert by_id["equip.eight_diagrams"]["description"] == display_skill_description(
        "equip.eight_diagrams"
    )
    assert "本仓" in skill_description("equip.eight_diagrams"), (
        "取样装备技的原文要带实现注记，否则这条裁切判据是空转"
    )
    assert "本仓" not in by_id["equip.eight_diagrams"]["description"], (
        "详情下发的描述不许带实现注记（与首页右栏同一份裁切口径）"
    )
    # 名字 / 锁定 / 载体与可操作清单同源（两张清单允许字段不同，但公开事实不能漂）。
    operable = {
        entry["skill_id"]: entry
        for entry in build_skills(SimpleNamespace(engine=engine, pending=None), 0)
    }
    for skill_id, entry in by_id.items():
        assert entry["name"] == operable[skill_id]["name"]
        assert entry["locked"] == operable[skill_id]["locked"]
        assert entry["carrier"] == operable[skill_id]["carrier"]


def test_the_actionable_skill_list_puts_hero_skills_before_equipment() -> None:
    """技能按钮区（U1-06）的排序：武将技能在前、装备技能在后，同组内沿用原稳定键。"""
    from types import SimpleNamespace

    pack = _context_pack()
    crossbow = cards_of_type(pack, "crossbow")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="guanyu", equip=(crossbow,), virtual_equipment=("equip.eight_diagrams",)),
            SeatSpec(hero="sunquan"),
        ],
    )
    engine = Engine.from_state(state, seed=1)

    entries = build_skills(SimpleNamespace(engine=engine, pending=None), 0)

    carriers = [entry["carrier"] for entry in entries]
    assert carriers[0] == "HERO", f"武将技能必须排在最前：{carriers}"
    assert set(carriers[1:]) == {"EQUIPMENT"}, f"装备技能必须排在武将技能之后：{carriers}"
    assert len(entries) == 3


def test_a_dead_hero_still_carries_its_hero_skills_in_the_detail_list() -> None:
    """U1-06：阵亡武将也要能点开详情，故详情清单不能复用「存活实例」那条路。

    ``resolve_instances`` 跳过死者是**派发**口径（死人不能发动技能）；详情读的是
    公开武将面，故与生死无关。这里同时钉住两条口径的差：可操作清单为空，详情不为空。
    """
    from types import SimpleNamespace

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="guanyu", alive=False, hp=0), SeatSpec(hero="sunquan")],
    )
    engine = Engine.from_state(state, seed=1)

    entries = seat_skill_display(SimpleNamespace(engine=engine), 0)

    assert [entry["skill_id"] for entry in entries] == ["hero.guanyu.wusheng"]
    assert entries[0]["name"] == "武圣"
    assert build_skills(SimpleNamespace(engine=engine, pending=None), 0) == [], (
        "可操作清单读存活实例：死者为空；详情若复用它就会开出一张空窗口"
    )

    # 读取方走**真实产出路径**（CODING_STANDARDS §1/§6）：`visible_snapshot` 才是
    # `players[].skills` 的写入者；只测裸 helper 不能证明详情拿到的是这一份。
    snapshot = visible_snapshot(SimpleNamespace(engine=engine, human_seat=0, pack=pack))
    assert [entry["skill_id"] for entry in snapshot["players"][0]["skills"]] == [
        "hero.guanyu.wusheng"
    ], "阵亡武将的详情清单没有从 visible_snapshot 下发到前端"



def test_the_public_detail_list_applies_the_lord_skill_gate() -> None:
    """详情清单也要过主公技门控：非主公的武将牌上看不到主公技。

    与 `build_skills` 的 `resolve_instances` 门控同一口径，但详情读的是公开武将面
    （死者也要列），故门控必须在这里显式再核一次。
    """
    from types import SimpleNamespace

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="caocao", identity=Identity.LOYALIST),
            SeatSpec(hero="liubei", identity=Identity.LORD),
        ],
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine)

    loyalist = {entry["skill_id"] for entry in seat_skill_display(session, 0)}
    lord = {entry["skill_id"] for entry in seat_skill_display(session, 1)}

    assert "hero.caocao.jianxiong" in loyalist
    assert "hero.caocao.hujia" not in loyalist, "非主公不该看到主公技"
    assert "hero.liubei.jijiang" in lord


def test_skills_never_leak_another_seats_inventory() -> None:
    """**可操作**清单只列该座位自己的实例：别座位的可用性 / 转化来源不下发。

    武将详情另有一份**公开只读**清单（`seat_skill_display`，只含武将牌 / 装备区，
    不带可用性）；两者不是同一个面，别把这条测试当成"对手技能完全不下发"。
    """
    # 判据未放宽：人类座位发到标准版武将（界将的显示归票 19）。
    # M6 票 18 换池（版本 50 → 54）后按同一判据重扫到 20261002。
    session = Session(seed=20261002, ai="heuristic", timeout_seconds=None, player_count=8)
    mine = {entry["skill_id"] for entry in build_skills(session, session.human_seat)}

    assert mine, "人类座位应当有技能"
    for seat in range(session.rule_config.player_count):
        if seat == session.human_seat:
            continue
        # 无武将时该座位没有技能；有武将时其技能与我的**不共享 skill_id**（每人一名武将）。
        theirs = {entry["skill_id"] for entry in build_skills(session, seat)}
        assert not (mine & theirs), f"座位 {seat} 的技能与我的重叠：{mine & theirs}"


def test_the_lord_skill_gate_is_inherited_not_reimplemented() -> None:
    """主公技的门控**不在接入层**：清单直接读 `resolve_instances`，身份门控在引擎侧已兑现。

    这里钉两件事：清单里**没有**任何条目是我自己筛出来的——它恰等于 `resolve_instances`
    里 `owner == seat` 的那些（装备技自本轮起也列，故不再有"被略去"的差集）。
    """
    from sgs.skills import resolve_instances

    # 判据未放宽：人类座位发到标准版武将（界将的显示归票 19）。
    # M6 票 18 换池（版本 50 → 54）后按同一判据重扫到 20261002。
    # shiji-zhi-luotong-chenzhen 票 02 加陈震（池 104 → 105）后再扫一次 20261003：
    # 原 20261002 现在让人类座位在中局吃到界马超【铁骑】的"本回合非锁定技失效"——
    # 那一条是**技能失效**（清单照列、实例已被压制），与本测试要钉的"清单不另筛一遍"
    # 是两件事，故按同一判据重扫，不放松断言。
    session = Session(seed=20261003, ai="heuristic", timeout_seconds=None, player_count=8)
    mine = {entry["skill_id"] for entry in build_skills(session, session.human_seat)}
    owners_instances = {
        instance.skill_id
        for instance in resolve_instances(session.engine.state)
        if instance.owner == session.human_seat
    }

    assert mine == owners_instances, "清单必须逐条对应本座位的实例（不多不少）"
    assert mine, "人类座位应当有技能"


def test_availability_follows_the_pending_queries_candidates() -> None:
    """`available` 只由**当前挂起**回答：候选里的骨架 ∪ 随询问下发的两份清单。

    W4-fix-2：转化技的候选已从 ``legal_actions`` 收回，可用性改由
    ``transform_preactivations`` 表达——它同样是"当前挂起里的那份数据"，不另问状态。
    """
    session = Session(seed=20261012, ai="random", timeout_seconds=None, player_count=8)
    for _ in range(300):
        pending = session.pending
        if pending is None:
            break
        offered = {
            action.skill_id
            for action in pending.legal_actions
            if action.kind == "ActivateSkill"
        }
        offered.update((getattr(pending, "preactivations", None) or {}).keys())
        offered.update((getattr(pending, "transform_preactivations", None) or {}).keys())
        for entry in build_skills(session, session.human_seat):
            assert entry["available"] is (entry["skill_id"] in offered), (
                f"{entry['name']} 的 available 与挂起询问的候选不一致"
            )
        session.submit_answer(pending.legal_actions[0])


# ---------------------------------------------------------------------------
# 技能外观组件（shan-baozuoci 票 05）：自见载荷只发给技能的持有者
#
# 「有些技能会记录 / 缓存一些数据，为了直观体现这些数据，有些技能会有独特的用于显示
# 这些数据的外观组件」（用户 2026-11-13 逐字）。本轮只落**化身**一个 kind；数据面是
# **自见载荷**（化身牌只有自己可见，用户同日裁定），故两条通道都只对持有者开口：
#
#   - 技能清单（`build_skills`）给按钮带一份 `appearance`，只发给本人；
#   - 化身①/② 的选择询问（`SELECT_OPTION` + `appearance` 载荷）在**挂起者就是查看者**
#     时才带——别人收到的是抹过的载荷（连选项文本一起，见 `pending_payload`）。
# ---------------------------------------------------------------------------

AVATAR_SKILL = "hero.zuoci.huashen"
XINSHENG_SKILL = "hero.zuoci.xinsheng"


def _avatar_session(seed: int = 7) -> Session:
    """人类座位 = 左慈、两人局：建局止于 ``GAME_START`` ⇒ 挂起的就是化身①的选择询问。

    化身①是**强制段**（不问"是否发动"，直接发选择询问），故建局响应里已经有这一问。
    """
    session = Session(
        seed=seed,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        my_hero="zuoci",
    )
    pending = session.pending
    assert pending is not None, "开局停在 GAME_START：化身① 的选择询问应当挂起"
    assert str(pending.kind) == QueryKind.SELECT_OPTION.value, pending.kind
    assert str(pending.skill_id).startswith(AVATAR_SKILL), pending.skill_id
    return session


def test_the_avatar_appearance_lists_every_held_card_and_its_skills() -> None:
    """技能按钮上的 ``appearance`` = **手里每一张**化身牌 × 该牌列出的**全部**技能。

    `eligible` 是用户 2026-11-13 的 Q4：限定 / 觉醒 / 主公**列出来但置灰**（带完整描述，
    点不动），与【天成】的 `disabled` 同一姿态；☆ 技能觉醒前不在武将牌上，故一条都不列。
    技能全文来自 `descriptions.json`——引擎不抄第二份。
    """
    from sgs.data import SkillType, hero_by_id, hero_skill_id

    session = _avatar_session()
    seat = session.human_seat
    state = session.engine.state
    held = tuple(state.player(seat).avatar_cards)
    assert len(held) == 2, "构造前提：化身① 抽两张化身牌"

    entry = next(
        item for item in build_skills(session, seat) if item["skill_id"] == AVATAR_SKILL
    )
    appearance = entry["appearance"]
    assert appearance["kind"] == "avatar"
    assert [card["hero_id"] for card in appearance["cards"]] == list(held), (
        "第一行 = 手里每一张化身牌（顺序 = 化身库顺序）"
    )
    assert appearance["current"] is None, "开局还没选技能 ⇒ 没有当前化身"
    assert "selectable" not in appearance, (
        "只读面不带 `selectable`——那是**询问**的载荷（本次真正可点的技能）"
    )

    for card in appearance["cards"]:
        hero = hero_by_id(card["hero_id"], pack_id=state.pack_id)
        assert card["name"] == hero.name
        assert [(item["skill_id"], item["eligible"]) for item in card["skills"]] == [
            (hero_skill_id(hero.id, skill.id), skill.skill_type is SkillType.NORMAL)
            for skill in hero.skills
            if skill.granted_by is None
        ], "列出的技能 = 武将面上非 ☆ 的条目；合格 = NORMAL（限定 / 觉醒 / 主公为 False）"
        for item in card["skills"]:
            assert item["text"] == skill_description(item["skill_id"]), (
                "第二行的正文 = descriptions.json 原文（引擎 / 投影都不另写一份）"
            )
            assert item["text"], "每条技能都要有完整描述"
            assert item["selected"] is False

    # 没有外观组件的技能不带这个键：既有清单的键集合一字不改。
    xinsheng = next(
        item for item in build_skills(session, seat) if item["skill_id"] == XINSHENG_SKILL
    )
    assert "appearance" not in xinsheng

    # 自见载荷：别人的按钮清单、以及**公开**的武将详情清单，一条化身数据都不带。
    for other in range(len(state.players)):
        if other == seat:
            continue
        assert all("appearance" not in item for item in build_skills(session, other)), (
            f"座位 {other} 的按钮清单里不该有别人的化身载荷"
        )
    for viewer in range(len(state.players)):
        assert all(
            "appearance" not in item for item in seat_skill_display(session, viewer)
        ), "武将详情是公开只读面，不带外观组件的自见数据"


def _pending_until(session, predicate, *, limit: int = 50):
    """推进到第一个满足 ``predicate`` 的挂起询问（中间的询问按第一个合法动作答掉）。"""
    for _ in range(limit):
        query = session.pending
        assert query is not None, "引擎应当停在人类询问上"
        if predicate(query):
            return query
        session.submit_answer(query.legal_actions[0])
    raise AssertionError("步数上限内没有等到目标询问")


def test_the_avatar_appearance_payload_reaches_only_its_owner() -> None:
    """化身询问的载荷：**挂起者就是查看者**时才带外观组件，别人连选项文本也不给。

    化身①/② 走的是既有的 ``SELECT_OPTION``（选项 id = 技能 id、文本 = "武将·技能"），
    前端按"载荷里有没有 ``appearance``"选面——与 ``heroPick`` 按 ``ref.zone`` 选面同构，
    故引擎契约一字不改（票 04 的 comment）。

    自见那一半：``selectable`` = 本次询问真正可点的技能集合（= 候选里的 ``SelectOption``），
    前端因此不再判一次"合格 ∩ 本次候选"。当前视为拥有的那条在 ``current`` 上、行内
    ``selected`` 同时为真（② 的弹窗里"当前那张高亮"）。
    """
    session = _avatar_session()
    seat = session.human_seat
    pending = session.pending

    payload = pending_payload(session)
    appearance = payload["appearance"]
    assert appearance["kind"] == "avatar"
    assert appearance["selectable"] == [
        action.choice for action in pending.legal_actions if action.kind == "SelectOption"
    ], "selectable = 本次询问的候选（与 legal_actions 同源，不另判一次）"
    assert appearance["current"] is None and not any(
        row["selected"] for card in appearance["cards"] for row in card["skills"]
    ), "化身① 还没答：没有当前化身"

    # 答掉化身①，下一秒就是化身②（自己的回合开始）——同一个组件，这时"当前那张"要高亮。
    session.submit_answer(
        next(action for action in pending.legal_actions if action.kind == "SelectOption")
    )
    # shanbao-jiangwei 票 01：化身牌从**启用池**里抽 ⇒ 加武将就会换一批化身牌，答完化身①
    # 之后可能先插进别的询问（例如抄到 ☆【观星】后的排列、或别的阶段技）。本测试只关心
    # 化身② 的载荷，故**推进到下一个 ``:skill`` 询问**，不假设"下一问就是它"。
    again = _pending_until(
        session, lambda query: str(getattr(query, "skill_id", "") or "").endswith(":skill")
    )
    again_payload = pending_payload(session)
    again_appearance = again_payload["appearance"]
    chosen = session.engine.state.player(seat).granted_skills[-1]
    assert again_appearance["current"]["skill_id"] == chosen
    selected = [
        row["skill_id"]
        for card in again_appearance["cards"]
        for row in card["skills"]
        if row["selected"]
    ]
    assert selected == [chosen], "当前视为拥有的那条在行内也标 selected（只标一条）"
    assert again_appearance["current"]["hero_id"] in {
        card["hero_id"] for card in again_appearance["cards"]
    }, "current.hero_id 必须是手里某张化身牌"
    assert chosen in again_appearance["selectable"]

    # 非持有者的载荷：这条询问的**内容整份**不发（`projection._mask_private_ask`）。
    foreign = pending_payload(again, human_seat=1 - seat)
    assert "appearance" not in foreign, "别人的载荷里不该有化身牌"
    assert "option_details" not in foreign
    assert not foreign["option_texts"], "选项文本逐条点名了别人的化身牌，同样不发"
    assert not foreign["options"] and not foreign["legal_actions"], (
        "选项 id 本身就是 hero.<化身牌>.<技能>：候选面也必须抹"
    )
    assert not foreign.get("prompt_display"), "提示条的默认动作里也是那条选项 id"
    dumped = json.dumps(foreign, ensure_ascii=False)
    for card in again_appearance["cards"]:
        assert card["name"] not in dumped, f"化身牌名 {card['name']} 泄露给了非持有者"
        assert card["hero_id"] not in dumped, f"化身牌 id {card['hero_id']} 泄露给了非持有者"
        for row in card["skills"]:
            assert row["text"] not in dumped, f"技能全文 {row['skill_id']} 泄露给了非持有者"
            assert row["skill_id"] not in dumped, f"技能 id {row['skill_id']} 泄露给了非持有者"


# ---------------------------------------------------------------------------
# jie-shan-batch 票 04：界左慈【化身】② 的两个新询问面
#   - 「选择一项」（jie_huashen:choice）：**不挂**外观组件（选项不是技能行）；
#   - 「移去至多两张未亮出的化身牌」（jie_huashen:avatar）：多选面，选项 = 武将显示名、自见。
# ---------------------------------------------------------------------------


def _jie_zuoci_session() -> Session:
    """人类座位 = 界左慈、两人局：建局止于 ``GAME_START`` ⇒ 挂起的是界版化身① 的选择询问。"""
    session = Session(
        seed=7,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        my_hero="jie_zuoci",
    )
    pending = session.pending
    assert pending is not None, "开局停在 GAME_START：界版化身① 的选择询问应当挂起"
    assert str(pending.kind) == QueryKind.SELECT_OPTION.value, pending.kind
    assert str(pending.skill_id).startswith("hero.jie_zuoci.huashen"), pending.skill_id
    return session


def _submit_first(session: Session, query) -> None:
    """按第一合法动作答掉一次询问（推进用的最小应答）。"""
    session.submit_answer(query.legal_actions[0])


def _reach_jie_choice(session: Session):
    """推进到界左慈【化身】② 的「选择一项」（**不提交**，留给调用方看载荷再答）。"""
    for _ in range(60):
        query = session.pending
        assert query is not None, "引擎应当停在人类询问上"
        if str(getattr(query, "skill_id", "") or "") == "jie_huashen:choice":
            assert str(query.kind) == QueryKind.SELECT_OPTION.value
            return query
        _submit_first(session, query)
    raise AssertionError("步数上限内没有等到界左慈的「选择一项」")


def _answer_jie_choice(session: Session, query, choice: str) -> None:
    """在「选择一项」上选 ``choice`` 提交。"""
    session.submit_answer(
        next(
            action
            for action in query.legal_actions
            if action.kind == "SelectOption" and action.choice == choice
        )
    )


def test_the_jie_zuoci_choice_question_never_carries_the_avatar_component() -> None:
    """「选择一项」的两项**不是技能行** ⇒ 不能挂 AVATAR 组件（否则组件里一行都点不了）。"""
    session = _jie_zuoci_session()
    choice = _reach_jie_choice(session)
    payload = pending_payload(session)

    assert "appearance" not in payload, "选项步不挂外观组件"
    assert payload["options"] == ["huashen_again", "huashen_swap"]
    details = payload.get("option_details") or []
    texts = {row["text"] for row in details if isinstance(row, dict) and row.get("text")}
    assert {
        "重新进行一次“化身”",
        "移去至多两张不为亮出的“化身”牌，然后获得等量的新“化身”牌",
    } <= texts, "两项的显示文本逐字下发"
    _answer_jie_choice(session, choice, "huashen_again")
    assert str(getattr(session.pending, "skill_id", "")).startswith(
        "hero.jie_zuoci.huashen:"
    ), "选了「重新进行一次化身」之后悬起的是选技能那一问"


def test_the_jie_zuoci_again_choice_still_opens_the_avatar_component() -> None:
    """选项 1 ⇒ 走标版那一问：``SELECT_OPTION`` + ``appearance``，候选 = 合格技能。"""
    session = _jie_zuoci_session()
    _answer_jie_choice(session, _reach_jie_choice(session), "huashen_again")
    skill = _pending_until(
        session, lambda query: str(getattr(query, "skill_id", "") or "").startswith(
            "hero.jie_zuoci.huashen:"
        )
    )
    payload = pending_payload(session)

    assert payload["appearance"]["kind"] == "avatar"
    assert payload["appearance"]["selectable"] == [
        action.choice for action in skill.legal_actions if action.kind == "SelectOption"
    ], "selectable = 这一问的候选（与 legal_actions 同源）"

    foreign = pending_payload(skill, human_seat=1 - session.human_seat)
    assert "appearance" not in foreign, "非持有者连外观组件都不给"
    assert not foreign["options"] and not foreign["legal_actions"], "候选面（技能 id）也抹掉"


def test_the_jie_zuoci_swap_pick_is_a_multi_select_self_only_query() -> None:
    """选项 2 ⇒ 多选勾选面（``SELECT_OPTIONS``）：选项 = 未亮出的化身牌显示名、只有本人看得到。"""
    session = _jie_zuoci_session()
    _answer_jie_choice(session, _reach_jie_choice(session), "huashen_swap")
    query = _pending_until(
        session,
        lambda pending_query: str(getattr(pending_query, "skill_id", "") or "")
        == "hero.jie_zuoci.huashen:avatar",
    )
    assert str(query.kind) == QueryKind.SELECT_OPTIONS.value
    payload = pending_payload(session)

    assert "appearance" not in payload, "多选面不挂外观组件（载荷只有选项）"
    names = list(payload["options"])
    assert len(names) == 2, "三张化身牌 − 亮出的那一张 = 2 个候选"
    state = session.engine.state
    from sgs.data import hero_by_id

    held = tuple(state.player(session.human_seat).avatar_cards)
    revealed_name = next(
        name
        for name in (
            hero_by_id(hero, pack_id=state.pack_id).name for hero in held
        )
        if name not in names
    )
    assert revealed_name not in names, "亮出的那张不进候选"
    assert payload["min_selected"] == 1 and payload["max_selected"] == 2

    foreign = pending_payload(query, human_seat=1 - session.human_seat)
    assert not foreign["options"], "选项就是化身牌名 ⇒ 候选面整份不发"
    assert not foreign["legal_actions"]
    assert not foreign["candidate_index"] and not foreign["virtual_index"]
    dumped = json.dumps(foreign, ensure_ascii=False)
    for name in names:
        assert name not in dumped, f"化身牌名 {name} 泄露给了非持有者"


def test_jie_zuoci_option_labels_are_chinese_on_both_sides() -> None:
    """【化身】② 两项的按钮文案：前端 `OPTION_LABELS` 与引擎 `JIE_HUASHEN_OPTION_TEXTS` 同文。"""
    from sgs.skills import zuoci as zuoci_module

    source = (
        REPO_ROOT / "tools" / "sgs_web" / "static" / "options.js"
    ).read_text(encoding="utf-8")
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))

    for option, text in zuoci_module.JIE_HUASHEN_OPTION_TEXTS.items():
        assert option in labels, f"前端 OPTION_LABELS 缺 {option}（按钮会回落成 id 原文）"
        assert labels[option] == text, "前端与引擎的两项文案必须逐字一致"
        assert text != option and re.search(r"[\u4e00-\u9fff]", text), "按钮上应是中文"


# ---------------------------------------------------------------------------
# 分步技能的**逐步文案**（票 01 的【离间】样板 / 票 02 的【青囊】）
# ---------------------------------------------------------------------------


def _skill_step_cards_query(state, *, zones: tuple[Zone, ...], optional: bool = False):
    return SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请从选择面里选择一张牌。",
        legal_actions=(),
        view=project(state, 0),
        spec=SelectionSpec(zones=zones, total=(1, 1), optional=optional),
        slots=(),
    )


def _skill_step_option_query(state, *, skill_id: str, options: tuple[str, ...]):
    return SelectOptionQuery(
        seq=2,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请选择一项。",
        legal_actions=(),
        view=project(state, 0),
        skill_id=skill_id,
        options=options,
    )


def test_query_context_walks_the_lijian_steps_with_their_own_wording() -> None:
    """【离间】三步各有各的问法：先"弃置1张牌"，再分别"决斗使用者 / 决斗目标"。

    步 1 是 ``SELECT_CARDS``（询问自带不了步骤名），步 2/3 是 ``SELECT_OPTION``（步骤名在
    ``skill_id`` 冒号后）。两处都只读**询问里已有的标识** ⇒ 询问协议与 Golden Replay 不动。

    W4-fix-3：步 2/3 不再逐字相同（旧文案两键一模一样，界面分不出谁是使用者）——使用者
    与目标各自写明。
    """
    engine, state = _context_fixture(
        [SeatSpec(hero="diaochan"), SeatSpec(), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "hero.diaochan.lijian", "source": 0},
    )

    cards_query = _skill_step_cards_query(
        state, zones=(Zone.HAND, Zone.EQUIP), optional=True
    )
    assert query_context(engine, cards_query)["requirement"] == (
        "弃置1张牌（手牌 / 装备区）"
    )

    wording = {}
    for step in ("user", "victim"):
        option_query = _skill_step_option_query(
            state, skill_id=f"lijian:{step}", options=("seat:1", "seat:2")
        )
        wording[step] = query_context(engine, option_query)["requirement"]
    assert "使用者" in wording["user"], f"步 2 的问法：{wording['user']!r}"
    assert "目标" in wording["victim"], f"步 3 的问法：{wording['victim']!r}"
    assert wording["user"] != wording["victim"], "两问的文案必须能分辨"


def test_query_context_walks_the_qingnang_steps_with_their_own_wording() -> None:
    """【青囊】两步各有各的问法（票 02）：先"弃置1张手牌"，再"选择一名已受伤角色…"。

    键的取法完全复用【离间】那一套：``SELECT_CARDS`` 读 ``"card"``、``SELECT_OPTION``
    读询问 ``skill_id`` 冒号后那段（执行器发的是 ``qingnang:seat``）。
    """
    engine, state = _context_fixture(
        [SeatSpec(hero="huatuo"), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "hero.huatuo.qingnang", "source": 0},
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND,), optional=True)
    assert query_context(engine, cards_query)["requirement"] == "弃置1张手牌"

    option_query = _skill_step_option_query(
        state, skill_id="qingnang:seat", options=("seat:0", "seat:1")
    )
    assert query_context(engine, option_query)["requirement"] == "选择一名已受伤角色回复1点体力"


def test_query_context_reads_the_fankui_step_wording_for_a_damage_frame() -> None:
    """【反馈】是**被动技**：它的选牌步文案要在 ``DAMAGE`` 帧上取到（票 07）。

    被动技没有 ``SKILL`` 帧，技能的归属由派发环写的帧内 ``running_skill`` 给出（与【遗计】
    同一条链）；步骤键仍是 ``"card"``（``SELECT_CARDS`` 的既有约定）。这条钉的是"逐步文案
    不是主动技专属"——迁到流水线之后，被动技的每一步照样报得出"需要做什么"。
    """
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(hero="simayi")],
        frame_kind=FrameKind.DAMAGE,
        frame_data={
            "source": 0,
            "target": 1,
            "targets": (1,),
            "running_skill": "hero.simayi.fankui",
            # **不**注 ``skill_id``：被动帧从不写这个键（全仓只有 SKILL 帧与 JUDGE 帧写它），
            # 归属只由派发环写的 ``running_skill`` 给出 —— 这就是真实帧形状（票 12 §1）。
        },
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND, Zone.EQUIP))

    assert query_context(engine, cards_query)["requirement"] == "获得伤害来源的一张牌"


def test_query_context_walks_the_liuli_steps_with_their_own_wording() -> None:
    """【流离】（票 08）两步各有各的问法：先"弃置一张牌"，再"选择转移给谁"。

    它是第二条走流水线的**被动技**（票 07 的【反馈】之后）：归属由派发环写的帧内
    ``running_skill`` 给出（被动技没有 ``SKILL`` 帧）。步 2 是 ``SELECT_OPTION``、
    ``skill_id`` = ``liuli:seat``（票 08 的交互变更），文案按冒号后那段取。
    """
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(hero="daqiao")],
        frame_kind=FrameKind.USE,
        frame_data={
            "source": 0,
            "targets": (1,),
            "running_skill": "hero.daqiao.liuli",
            # 被动帧没有 ``skill_id``（真实帧形状；票 12 §1）。
        },
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND, Zone.EQUIP))
    assert query_context(engine, cards_query)["requirement"] == "弃置一张牌（手牌 / 装备区）"

    option_query = _skill_step_option_query(
        state, skill_id="liuli:seat", options=("seat:2",)
    )
    assert query_context(engine, option_query)["requirement"] == "选择将此【杀】转移给哪名其他角色"


def test_query_context_walks_the_jieyin_steps_with_their_own_wording() -> None:
    """【结姻】两步各有各的问法（票 03）：先"弃置2张手牌"，再"选择一名已受伤男性角色…"。

    键的取法完全复用【离间】/【青囊】那一套：``SELECT_CARDS`` 读 ``"card"``、
    ``SELECT_OPTION`` 读询问 ``skill_id`` 冒号后那段（执行器发的是 ``jieyin:seat``）。
    """
    engine, state = _context_fixture(
        [SeatSpec(hero="sunshangxiang"), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "hero.sunshangxiang.jieyin", "source": 0},
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND,), optional=True)
    assert query_context(engine, cards_query)["requirement"] == "弃置2张手牌"

    option_query = _skill_step_option_query(
        state, skill_id="jieyin:seat", options=("seat:1",)
    )
    assert query_context(engine, option_query)["requirement"] == (
        "选择一名已受伤男性角色回复1点体力"
    )


def test_query_context_reads_the_equipment_cost_steps_own_wording() -> None:
    """【青龙偃月刀】/【贯石斧】的成本步也报得出"需要做什么"（票 09）。

    两条是**装备接缝**（``SeamKind.SLASH_CANCELED``）上的被动技：迁移后成本从发动候选
    下沉成 ``SELECT_CARDS`` 步，归属仍由派发环写的帧内 ``running_skill`` 给出（与
    【反馈】/【流离】同一条链），步骤键仍是 ``SELECT_CARDS`` 的既有约定 ``"card"``。
    """
    engine, state = _context_fixture(
        [SeatSpec(equip=(cards_of_type(_context_pack(), "axe")[0],)), SeatSpec()],
        frame_kind=FrameKind.USE,
        frame_data={
            "source": 0,
            "targets": (1,),
            "running_skill": "equip.axe",
            # 被动帧没有 ``skill_id``（真实帧形状；票 12 §1）。
        },
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND, Zone.EQUIP))

    assert query_context(engine, cards_query)["requirement"] == (
        "弃置两张牌（手牌 / 装备区）令此【杀】依然造成伤害"
    )


def test_query_context_reads_the_qilin_bow_and_ice_sword_step_wording() -> None:
    """【麒麟弓】/【寒冰剑】的选牌步也报得出"需要做什么"（票 10）。

    两条都是 ``DAMAGE_DEAL`` 上的装备钩子：归属由派发环写的帧内 ``running_skill`` 给出
    （与【反馈】/【流离】/票 09 两条接缝同一条链），步骤键仍是 ``SELECT_CARDS`` 的既有
    约定 ``"card"``。【麒麟弓】迁上流水线、【寒冰剑】按票 10 的裁定保持手写，但逐步文案
    同落一处（:attr:`~sgs.skills.catalog.SkillDef.step_requirements`）。

    U2-13：寒冰剑从"至多两张"改为**两张**——轮内没有收手出口（``optional=False``、
    两轮强制），文案必须与规则一致；这是同一批改动的落点，不是回归。
    """
    engine, state = _context_fixture(
        [SeatSpec(equip=(cards_of_type(_context_pack(), "qilin_bow")[0],)), SeatSpec()],
        frame_kind=FrameKind.DAMAGE,
        frame_data={
            "source": 0,
            "target": 1,
            "targets": (1,),
            "running_skill": "equip.qilin_bow",
            # 被动帧没有 ``skill_id``（真实帧形状；票 12 §1）。
        },
    )
    cards_query = _skill_step_cards_query(state, zones=(Zone.EQUIP,))
    assert query_context(engine, cards_query)["requirement"] == (
        "弃置目标装备区里的一匹坐骑（只能选坐骑）"
    )

    engine, state = _context_fixture(
        [SeatSpec(equip=(cards_of_type(_context_pack(), "ice_sword")[0],)), SeatSpec()],
        frame_kind=FrameKind.DAMAGE,
        frame_data={
            "source": 0,
            "target": 1,
            "targets": (1,),
            "running_skill": "equip.ice_sword",
            # 被动帧没有 ``skill_id``（真实帧形状；票 12 §1）。
        },
    )
    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND, Zone.EQUIP))
    assert query_context(engine, cards_query)["requirement"] == (
        "依次弃置目标的两张牌（手牌 / 装备区）"
    )


def test_the_bange_club_discard_prompt_says_two_cards() -> None:
    """【悲歌】♣ 分支的提示区问法 = 「伤害来源弃置两张牌」（用户 2026-12-19 实机报障）。

    成因：♣ 那一问是手写 ``ask_selection``，原先没带 ``skill_id`` 的步骤段 ⇒ 投影按
    ``SELECT_CARDS`` 的兜底键 ``card`` 取到**成本步**那一行「弃置一张牌」。补上
    ``:discard`` 段后读 ``step_requirements["discard"]``。两条都在真投影上读：
    带段读对；不带段（修复前的询问形状）就是报障那条旧文案。
    """
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(), SeatSpec()],
        frame_kind=FrameKind.DAMAGE,
        frame_data={
            "source": 1,
            "target": 2,
            "targets": (2,),
            "running_skill": "hero.caiwenji.bange",
        },
    )

    def query(skill_id):
        return SelectCardsQuery(
            seq=1,
            actor=1,
            timing=Timing.DAMAGE_AFTER_TAKE,
            prompt="请从选择面里选择一张牌。",
            legal_actions=(),
            view=project(state, 1),
            spec=SelectionSpec(
                zones=(Zone.HAND, Zone.EQUIP), total=(2, 2), optional=False
            ),
            slots=(),
            skill_id=skill_id,
        )

    assert query_context(engine, query("hero.caiwenji.bange:discard"))["requirement"] == (
        "伤害来源弃置两张牌"
    )
    assert query_context(engine, query(None))["requirement"] == "弃置一张牌", (
        "没有 `:discard` 段时读的是成本步那一行——修复前的报障形状"
    )


def test_query_context_reads_the_double_sword_step_wording() -> None:
    """【雌雄双股剑】的手写钩子也报得出选牌步自己的问法（票 11）。

    与票 10 的【寒冰剑】同姿态：**不迁流水线不代表没有逐步文案**——逐步文案是投影侧的
    声明（:attr:`~sgs.skills.catalog.SkillDef.step_requirements`），与执行路径无关。
    选取面是**目标自己的手牌**（应答者 = 目标），步骤键仍是 ``SELECT_CARDS`` 的既有约定
    ``"card"``；归属由帧内 ``running_skill`` 给出。

    另一步（``discard_one`` / ``draw_one`` 的 ``SELECT_OPTION``）的询问 ``skill_id`` 是
    **裸技能 id**（``equip.double_sword``，没有冒号），投影按现有键约定取不到步骤名，
    故它照读一句话的 summary —— 那是记录流的一部分，票 11 不动（见票的 ``## Answer``）。
    """
    engine, state = _context_fixture(
        [SeatSpec(equip=(cards_of_type(_context_pack(), "double_sword")[0],)), SeatSpec()],
        frame_kind=FrameKind.USE,
        frame_data={
            "source": 0,
            "targets": (1,),
            "running_skill": "equip.double_sword",
            # 被动帧没有 ``skill_id``（真实帧形状；票 12 §1）。
        },
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND,))

    assert query_context(engine, cards_query)["requirement"] == "由目标选择弃置一张手牌"


def test_the_double_sword_option_payload_names_the_source_seat() -> None:
    """【雌雄双股剑】的选项步：载荷要下发"令谁摸牌"的展示事实（来源座位 + 武将名）。

    M5-bugfix（用户验收）：目标**没有手牌**时引擎只发一条 ``draw_one``（付不起的组合
    不进候选），界面却要把左侧的两条一次性选项都画出来——「弃置 1 张手牌」是**禁用**
    控件，「令座位号 N <name>摸一张牌」可点并提交那条 ``SelectOption(draw_one)``。

    "N 是谁"不能由前端按"谁的回合 / 谁用了【杀】"推（那是第二份规则）：它是投影从结算栈
    顶帧（这次使用的 ``source``）派生的展示事实，故由 ``option_source`` 随载荷下发。
    它**不进记录流**、不参与合法性；目标有手牌时两条选项都在，来源仍是同一个座位。
    """
    empty = _double_sword_option_session()
    pending = empty.pending
    assert pending is not None and pending.kind == QueryKind.SELECT_OPTION
    assert pending.actor == 1, "选择权在目标"
    assert pending.options == ("draw_one",), "无手牌 ⇒ 引擎不发 discard_one"

    payload = pending_payload(empty)

    assert [action["choice"] for action in payload["legal_actions"]] == ["draw_one"]
    assert payload["option_source"] == {"seat": 0, "name": "张飞"}, (
        "选项步的来源座位 / 名称 = 雌雄双股剑的持有者（展示事实，不是前端规则）"
    )
    assert payload["option_seats"] == {}, "一次性二选一不是选座位形态"

    with_hand = _double_sword_option_session(
        target_hand=(cards_of_type(_iron_pack(), "peach")[0],)
    )
    both = pending_payload(with_hand)
    assert [action["choice"] for action in both["legal_actions"]] == [
        "discard_one",
        "draw_one",
    ]
    assert both["option_source"] == {"seat": 0, "name": "张飞"}, (
        "有手牌时两条都可提交，来源不变"
    )


class _DoubleSwordDriver:
    """把座位 0 推到"用【杀】指定异性目标 + 发动雌雄双股剑"，不测规则本身。"""

    def __init__(self, slash: int) -> None:
        self.slash = slash

    def respond(self, query):  # noqa: ANN001 - Participant 协议
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self.slash:
                    return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill):
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _double_sword_option_session(*, target_hand: tuple[int, ...] = ()):
    """2 座构造局面：座位 0（张飞）用【杀】指定座位 1（异性目标、人类）⇒ 挂起 SELECT_OPTION。

    与 :func:`_iron_session` 同一姿态：引擎行为真跑，只有人类座位（= 目标）的询问被挂起。
    """
    from sgs.data import Gender, RuleConfig as _RuleConfig

    pack = _iron_pack()
    slash = cards_of_type(pack, "slash")[0]
    sword = cards_of_type(pack, "double_sword")[0]
    used = {slash, sword, *target_hand}
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(slash,), equip=(sword,), gender=Gender.MALE, hero="zhangfei"),
            SeatSpec(hand=tuple(target_hand), gender=Gender.FEMALE),
        ],
        deck=tuple(i for i in range(len(pack.deck.cards)) if i not in used),
        turn_seat=0,
        rule_config=_RuleConfig(player_count=2, first_seat=0),
    )
    from sgs_web.session import Session as _Session

    session = _Session(
        seed=1,
        player_count=2,
        ai="random",
        human_seat=1,
        hero_pool=None,
        timeout_seconds=None,
        pack=pack,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = (_DoubleSwordDriver(slash), _HaltSeat())
    session.drive()
    return session


def test_query_context_walks_the_yiji_steps_with_their_own_wording() -> None:
    """【遗计】分配两步各有各的问法（票 11 / 票 15）：先"从亮出的牌里选择一至两张"，再"给谁"。

    两条的键都按**询问里已有的标识**取，不动询问协议：

    - 选牌步是 ``SELECT_CARDS``（步骤键 = ``"card"``；帧内有 ``running_skill``）；
    - "给谁"步是 ``SELECT_OPTION``，执行器发的 ``skill_id`` 带**点号 + 轮号**
      （``yiji:give:<点>:<轮>``，票 05 的逐轮缓存键）——投影去掉末尾的 ``:<数字>`` 段
      （可多段）后命中 ``"give"``。这一段的形状就是真实询问里的形状，不是合成键。
    """
    engine, state = _context_fixture(
        [SeatSpec(), SeatSpec(hero="guojia")],
        frame_kind=FrameKind.DAMAGE,
        frame_data={
            "source": 0,
            "target": 1,
            "targets": (1,),
            "running_skill": "hero.guojia.yiji",
            # 被动帧没有 ``skill_id``（真实帧形状；票 12 §1）。
        },
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND,), optional=False)
    assert query_context(engine, cards_query)["requirement"] == "从亮出的牌里选择一至两张"

    give_query = _skill_step_option_query(state, skill_id="yiji:give:0:1", options=("seat:1",))
    assert query_context(engine, give_query)["requirement"] == "选择将这些牌交给哪名角色"


# ---------------------------------------------------------------------------
# 票 12 §1 的真会话回归：读取方在**真实帧**下真的读到了分步文案
# ---------------------------------------------------------------------------


class _ScriptedSeat:
    """真会话里的脚本参与者：有技能发动候选就发动，否则取第一个候选。"""

    def respond(self, query):
        for action in query.legal_actions:
            if getattr(action, "kind", None) == "ActivateSkill":
                return action
        return query.legal_actions[0]


def _advance_to_the_yiji_card_step(session: Session, *, limit: int = 20_000) -> None:
    """逐步把**真引擎**推到【遗计】的 ``SELECT_CARDS`` 询问（不到就炸，不静默退化）。"""
    engine = session.engine
    for _ in range(limit):
        pending = engine.pending
        if pending is not None and pending.kind == "SELECT_CARDS":
            return
        if pending is None:
            engine._step()  # noqa: SLF001 - 与 tests/test_hero_damage_after.py 同一推进手法
            if engine.finished:
                break
            continue
        engine.submit(session.participants[pending.actor].respond(pending))
    raise AssertionError("真会话没有走到【遗计】的选牌步")


def _yiji_real_session() -> Session:
    """一条**真会话**：真引擎 + 真 ``DAMAGE`` 帧 + 真派发环，停在【遗计】的选牌步。

    随机建局走不到【遗计】（武将与挨打都随机），故引擎换成人为局面；但会话壳、派发环、
    ``pending_payload`` / ``query_context`` 这条**读取方**链路一字不换 —— 这正是票 12 §1
    要的证据：不是合成帧上的读数，而是网页真会走到的那份数据。
    """
    pack = _context_pack()
    slash = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec(hero="guojia")],
        deck=tuple(card_id for card_id in range(len(pack.deck.cards)) if card_id != slash),
        processing=(slash,),
    )
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(_ScriptedSeat() for _ in range(2))
    session.engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": state.card(slash),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": state.card(slash),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _advance_to_the_yiji_card_step(session)
    return session


def test_a_real_session_reaches_the_yiji_card_step_wording() -> None:
    """票 12 §1 的关键回归：生产帧形状下，【遗计】选牌步的**分步文案真的被读到**。

    这条钉的是 ``CODING_STANDARDS.md`` §1 的读取方：旧判据读 ``frame.data["skill_id"]``，
    而被动帧**从不写**这个键（派发环只写 ``running_skill``）⇒ 逐步文案全部退回一句话
    summary，合成用例却因为把引擎从不写的键注进了帧而全绿（M4 同型错）。故这里

    - 跑**真引擎**到【遗计】的 ``SELECT_CARDS``（真 DAMAGE 帧 + 真派发环写 ``running_skill``）；
    - 先断言帧里**没有** ``skill_id``（真实形状，合成注入无从混入）；
    - 再断言读取方拿到的 ``context.requirement`` 是**分步文案**而不是 summary
      （summary 是 "观看牌堆顶两张牌，然后交给任意角色"）。
    """
    session = _yiji_real_session()
    query = session.pending

    assert query is not None and query.kind == "SELECT_CARDS"
    assert query.skill_id is None, "【遗计】选牌步的询问不带 skill_id（真实形状）"
    data = session.engine.stack.frames[-1].data
    assert data.get("running_skill") == "hero.guojia.yiji"
    assert "skill_id" not in data, "被动帧从不写 skill_id —— 这正是旧判据读不到的原因"

    # 载荷这一段的断言（dialog / 不可放弃 / 超时文案）要以**挂起者本人**的视角看：默认的
    # 人类座位 0 不是挂起者，那份载荷会把亮牌与弹窗提示一起抹掉（票 15 的私密收口）。
    session.human_seat = int(query.actor)
    payload = pending_payload(session)

    assert payload is not None and payload["context"] is not None
    assert payload["context"]["requirement"] == "从亮出的牌里选择一至两张", (
        "读取方必须真的读到分步文案；退回一句话 summary 就说明判据又读错了键"
    )
    # U2-12：这一步的表面是**亮牌弹窗**，由服务端以**形状**标记（SELECT_CARDS + 授予牌面），
    # 前端不抄技能 id。同一份载荷还钉了「不可放弃」与超时文案。
    assert payload["dialog"] == "reveal"
    assert all(action["kind"] != "Pass" for action in payload["legal_actions"]), (
        "选牌步不可放弃（U2-12 / D9.1）：界面因此没有『放弃』键"
    )
    assert payload["spec"]["optional"] is False
    assert payload["prompt_display"]["default_label"] == "超时将自动选择第一张亮牌"


def _guixin_real_session() -> Session:
    """一条**真会话**：真引擎 + 真 ``DAMAGE`` 帧，停在【归心】逐座位的选牌步（lin-batch 票 01）。

    与 :func:`_yiji_real_session` 同一条理由：随机建局走不到【归心】，但会话壳、派发环、
    ``pending_payload`` 这条读取方链路一字不换 —— 要证的是"**手写询问**（没有 ``SkillFlow``
    的钩子）也一样读得到 ``step_requirements``"，这是票面 §1 询问剧本第三条明写的口径。
    """
    pack = _context_pack()
    slash = cards_of_type(pack, "slash")[0]
    given = cards_of_type(pack, "slash")[1]
    armor = cards_of_type(pack, "eight_diagrams")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(equip=(armor,), hand=(given,)),
            SeatSpec(hero="shen_caocao_mobile"),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {slash, given, armor}
        ),
        processing=(slash,),
    )
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(_ScriptedSeat() for _ in range(2))
    session.engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": state.card(slash),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": state.card(slash),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    _advance_to_the_yiji_card_step(session)
    return session


def test_a_real_session_reaches_the_guixin_card_step_as_an_unknown_zone_dialog() -> None:
    """【归心】的三区选牌面在生产帧形状下真的走到读取方（lin-batch 票 01）。

    钉三件事（``CODING_STANDARDS.md`` §6 的读取方纪律）：

    1. **手写询问**也读得到逐步文案 —— 询问不带 ``skill_id``、帧上只有派发环写的
       ``running_skill``，``projection._step_requirement`` 的 ``SELECT_CARDS`` 分支照样命中
       ``step_requirements["card"]``（票面 §1“手写询问也读得到”）；
    2. **未知区域弹窗**的两个前提都在载荷里：`spec.zones` = 手牌 / 装备 / 判定三区、
       全部槽位来自**同一个别的座位**、`total` 上界 1（`modal.js:isUnknownZoneStep` 逐条读）；
    3. 发动后**不可逐座放弃**（Q2 = A）⇒ 候选里没有 ``Pass``。
    """
    session = _guixin_real_session()
    query = session.pending

    assert query is not None and query.kind == "SELECT_CARDS"
    assert query.skill_id is None, "手写询问的选牌步不带 skill_id（真实形状）"
    data = session.engine.stack.frames[-1].data
    assert data.get("running_skill") == "hero.shen_caocao_mobile.guixin"
    assert "skill_id" not in data

    session.human_seat = int(query.actor)
    payload = pending_payload(session)

    assert payload is not None and payload["context"] is not None
    assert payload["context"]["requirement"] == "获得一名其他角色区域里的一张牌", (
        "手写询问的逐步文案必须真的被读到（退回一句话 summary 就说明判据又读错了键）"
    )
    assert payload["spec"]["zones"] == ["hand", "equip", "judge"], "三区选取面"
    assert payload["spec"]["total"] == [1, 1], "恰好一张"
    assert payload["spec"]["optional"] is False
    seats = {slot["ref"]["seat"] for slot in payload["slots"]}
    assert seats == {0}, "每一槽都来自同一个别的座位（未知区域弹窗的判据）"
    assert all(action["kind"] != "Pass" for action in payload["legal_actions"]), (
        "Q2 = A：发动后不可逐座放弃，界面没有『放弃』键"
    )


def _yinghun_real_session() -> Session:
    """**真会话**：座位 0 = 孙坚移动版（1/4 体力 ⇒ X = 3），停在【英魂】的弃置选牌步。

    与 :func:`_guixin_real_session` 同一条理由：随机建局走不到【英魂】，但会话壳、派发环、
    ``pending_payload`` 这条读取方链路一字不换 —— 要证的是**阶段体帧 + 手写询问**的
    ``SELECT_CARDS`` 也读得到 ``step_requirements["card"]``（lin-batch 票 02 的询问剧本）。
    """
    pack = _context_pack()
    hand = tuple(cards_of_type(pack, "slash")[1:5])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="sunjian_mobile", hp=1, hp_max=4),
            SeatSpec(hand=hand),
        ],
        deck=tuple(
            card_id for card_id in range(len(pack.deck.cards)) if card_id not in set(hand)
        ),
        turn_seat=0,
        phase=Phase.PREPARE,
    )
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    session.engine = Engine.from_state(state, seed=1)
    session.participants = (_ScriptedSeat(), _ScriptedSeat())
    _advance_to_the_yiji_card_step(session)
    return session


def test_a_real_session_reaches_the_yinghun_discard_step_with_its_step_wording() -> None:
    """【英魂】的弃置步在生产帧形状下真的走到读取方（lin-batch 票 02）。

    钉四件事（``CODING_STANDARDS.md`` §6 的读取方纪律）：

    1. **阶段体帧 + 手写询问**也读得到逐步文案 —— 选牌步不带 ``skill_id``、阶段体帧上只有
       派发环写的 ``running_skill``，``projection._step_requirement`` 的 ``SELECT_CARDS``
       分支照样命中 ``step_requirements["card"]``；
    2. 选取面 = 目标的**手牌 + 装备区**（Q2 = A：不含判定区）、应答者是**目标本人**；
    3. 恰好 ``1`` 张（选项 1 的弃置段）+ 不可放弃（``optional=False``，发动后必须选一项）；
    4. 这一步不会退回一句话 summary。
    """
    session = _yinghun_real_session()
    query = session.pending

    assert query is not None and query.kind == "SELECT_CARDS"
    assert query.skill_id is None, "阶段体帧的选牌步不带 skill_id（真实形状）"
    frame = session.engine.phase_body_frame()
    assert frame is not None and frame.data.get("running_skill") == (
        "hero.sunjian_mobile.yinghun"
    )

    session.human_seat = int(query.actor)
    payload = pending_payload(session)

    assert payload is not None and payload["context"] is not None
    assert payload["context"]["requirement"] == "令其弃置一张牌 / X张牌", (
        "读取方必须真的读到分步文案（退回一句话 summary 就说明判据又读错了键）"
    )
    assert payload["spec"]["zones"] == ["hand", "equip"], "手牌 + 装备区（不含判定区）"
    assert payload["spec"]["total"] == [1, 1], "选项 1 的弃置段 = 恰好一张"
    assert payload["spec"]["optional"] is False
    assert {slot["ref"]["seat"] for slot in payload["slots"]} == {1}, (
        "铺的是**目标**自己的区（应答者是目标本人）"
    )
    assert all(action["kind"] != "Pass" for action in payload["legal_actions"]), (
        "发动后必须选一项，界面没有『放弃』键"
    )


class _FinishPhaseSeat:
    """真会话里的脚本参与者：出牌阶段**直接结束**、技能一律发动、其余取第一个候选。

    与 :class:`_ScriptedSeat` 的区别只有出牌阶段这一格：本段的被测局面靠"结束阶段的手牌
    颜色"下断言，若脚本在出牌阶段随手打一张牌，手牌就变了（构造前提被脚本吃掉）。
    """

    def respond(self, query):
        if getattr(query, "kind", None) == "PLAY_PHASE":
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        for action in query.legal_actions:
            if getattr(action, "kind", None) == "ActivateSkill":
                return action
        return query.legal_actions[0]


def _advance_to_the_bingyi_seat_step(session: Session, *, limit: int = 20_000) -> None:
    """逐步把**真引擎**推到【秉壹】的 ``SELECT_OPTIONS``（座位多选面）；不到就炸。"""
    engine = session.engine
    for _ in range(limit):
        pending = engine.pending
        if pending is not None and getattr(pending, "kind", None) == "SELECT_OPTIONS":
            return
        if pending is None:
            engine._step()  # noqa: SLF001 - 与 _advance_to_the_yiji_card_step 同一推进手法
            if engine.finished:
                break
            continue
        engine.submit(session.participants[pending.actor].respond(pending))
    raise AssertionError("真会话没有走到【秉壹】的座位多选面")


def _bingyi_real_session() -> Session:
    """**真会话**：座位 0 = 顾雍（两张**同色**手牌），停在【秉壹】的座位多选询问。

    与 :func:`_yinghun_real_session` 同一条理由：随机建局走不到【秉壹】，但会话壳 /
    阶段体派发 / ``pending_payload`` 这条读取方链路一字不换 —— 要证的是 W1 的座位多选面
    在**生产载荷**里的形状（``option_seats`` 非空 ⇒ 牌桌多选、一次提交）与逐步文案
    （``SkillDef.step_requirements["seat"]``，yijiang-2014 票 09 §2.6 的第三个勾选项）。
    """
    pack = _context_pack()
    hand: list[int] = []
    for card_id in range(len(pack.deck.cards)):
        color = color_of_suit(pack.deck.cards[card_id].suit)
        if color is not None and color.value == "red":
            hand.append(card_id)
        if len(hand) == 2:
            break
    assert len(hand) == 2, "构造：需要两张同色（红）手牌"
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="guyong", hp=3, hp_max=3, hand=tuple(hand)), SeatSpec()],
        deck=tuple(
            card_id for card_id in range(len(pack.deck.cards)) if card_id not in set(hand)
        ),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    session.engine = Engine.from_state(state, seed=1)
    session.engine.set_draw_phase_count(0, 0)  # 结束阶段的手牌 = 夹具给的那两张
    session.participants = (_FinishPhaseSeat(), _FinishPhaseSeat())
    _advance_to_the_bingyi_seat_step(session)
    return session


def test_a_real_session_reaches_the_bingyi_seat_multi_select_face() -> None:
    """【秉壹】的「至多 N 名角色」在生产载荷里就是 W1 的座位多选面（yijiang-2014 票 09）。

    钉四件事（``CODING_STANDARDS.md`` §6 的读取方纪律）：

    1. **逐步文案真的被读到**：询问的 ``skill_id`` 是 ``hero.guyong.bingyi:seat``，
       ``projection._step_requirement`` 按冒号后那段命中 ``step_requirements["seat"]``；
    2. **`option_seats` 非空** ⇒ 前端 ``isSeatMultiStep`` 判定进牌桌多选（不是旧勾选弹窗）；
    3. 池 = 全部存活角色**含自己**（座位 0 与 1 都在），区间 ``[1, N]``（N = 手牌数 2）；
    4. 「至多」的放弃出口在候选里（``Pass``），不是"交一个空集合"。
    """
    session = _bingyi_real_session()
    query = session.pending

    assert query is not None and getattr(query, "kind", None) == "SELECT_OPTIONS"
    assert str(query.skill_id) == "hero.guyong.bingyi:seat", "询问带着技能 id + 步骤键"

    session.human_seat = int(query.actor)
    payload = pending_payload(session)

    assert payload is not None and payload["context"] is not None
    assert payload["context"]["requirement"] == "选择令其摸一张牌的角色（可多选，选好后提交）", (
        "读取方必须真的读到座位步的文案（退回一句话 summary 就说明判据读错了键）"
    )
    assert payload["option_seats"] == {"seat:0": 0, "seat:1": 1}, (
        "座位池 = 全部存活角色（**含自己**）⇒ 前端进牌桌多选面"
    )
    assert payload["min_selected"] == 1 and payload["max_selected"] == 2, "至多 N 名（N = 手牌数）"
    assert any(action["kind"] == "Pass" for action in payload["legal_actions"]), (
        "「至多」可放弃：放弃出口是候选里的 Pass"
    )
    assert payload["structural"] is True, (
        "票 21：这一档是**不枚举档**（候选只有骨架）⇒ 投影必须下发 structural，"
        "前端据此自己拼集合、不逐字段自检候选"
    )
    assert len(payload["legal_actions"]) == 2, (
        f"候选只有骨架 + 放弃（旧行为是 1+1+2+1 = 5 条子集）：{payload['legal_actions']}"
    )


def test_the_structural_flag_is_only_projected_for_the_non_enumerating_multi_select() -> None:
    """**键的缺席就是保证**：枚举档的多选面载荷里没有 `structural`（既有面逐字节不变）。

    与 ``default_choice`` 同一姿态：投影只在 ``SELECT_OPTIONS`` ∧ ``structural`` 时补这个键；
    界神速（``enumerate_candidates`` 缺省）的同一类询问因此一个键都不多。
    """
    state = build_state(
        pack=load_content_pack(deck_profile="standard_108"),
        seats=[SeatSpec(hero="caocao"), SeatSpec(hero="liubei")],
    )
    enumerated = SelectOptionsContext(
        skill_id="hero.jie_xiahouyuan_mobile.shensu",
        options=("jie_shensu_1", "jie_shensu_2", "jie_shensu_3"),
        max_selected=3,
    )
    from sgs.effects import legal_actions_for

    actions = legal_actions_for(
        state, 0, QueryKind.SELECT_OPTIONS, answers_seq=1, payload=enumerated
    )
    query = SelectOptionsQuery(
        seq=1,
        actor=0,
        timing=Timing.TURN_START,
        prompt="请选择若干项（可多选）。",
        legal_actions=actions,
        view=project(state, 0),
        skill_id=enumerated.skill_id,
        options=enumerated.options,
        max_selected=3,
    )
    assert "structural" not in pending_payload(query, human_seat=0), (
        "枚举档不多键（金录像 / 既有载荷逐字节不变）"
    )
    assert len(actions) == 8, "对照：枚举档仍是 2³ = 8 条子集"


def _jizhi_nullify_session() -> Session:
    """**真会话**：座位 1 = 界黄月英（回合角色）出【无中生有】⇒【集智】答完 ⇒ 无懈窗口。

    报障 1 的原样局面（M6 实机）：界黄月英是**别人**的座位，她的【集智】答完之后，同一帧
    里开出的无懈窗口在人类屏幕上仍然显示界【集智】的文案。会话壳 / 派发环 / `query_context`
    这条**读取方**链路一字不换——与 :func:`_yiji_real_session` 同一条姿态。
    """
    pack = _context_pack()
    nullify = cards_of_type(pack, "nullify")[0]
    trick = cards_of_type(pack, "ex_nihilo")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="guanyu", hand=(nullify,)),
            SeatSpec(hero="jie_huangyueying", hand=(trick,)),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {nullify, trick}
        ),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    session = Session(pack=pack, seed=1, ai="heuristic", timeout_seconds=None, **TWO_PLAYERS)
    session.engine = Engine.from_state(state, seed=1)
    session.drive()
    return session


def test_a_nullify_window_does_not_inherit_the_wording_of_a_skill_that_just_ran() -> None:
    """报障 1 的根因回归：**跑完的技能不许留在帧上**（M6 实机，界黄月英的【集智】）。

    `running_skill` / `skill_owner` 写的是"**此刻**在跑哪条技能"（派发环在回调前写），故
    回调跑完就必须还原成进入前的事实。旧行为把它们一直留在帧上 ⇒ 同一帧里**后续**开出的
    窗口（无懈 / 取牌 / 【闪】）被 `projection._skill_of_query` 算到上一个技能头上，界面
    拿上一条技能的文案回答这一问（用户看到的是界【集智】的"使用非转化的锦囊牌时摸一张牌…"
    出现在无懈窗口上）。

    判据三段，缺一不可：

    1. 【集智】**真的跑过**（真会话里由派发环派发，不是构造出来的假象）；
    2. 跑完之后栈上**没有任何帧**再带 `running_skill`（根因）；
    3. 读取方拿到的 `context.requirement` 是**这一问**的文案（症状）。
    """
    session = _jizhi_nullify_session()

    asked = [
        str(record.query.skill_id)
        for record in session.records()
        if getattr(record, "kind", None) == "query"
        and getattr(record.query, "kind", None) == QueryKind.SKILL_ACTIVATION
    ]
    assert "hero.jie_huangyueying.jizhi" in asked, (
        f"前置：【集智】的发动询问真的发出过（派发环派发的才是真形状）：{asked}"
    )

    query = session.pending
    assert query is not None and query.kind == "RESPOND"
    assert query.cause is WindowCause.NULLIFY, "这一问是【无中生有】的无懈窗口"
    leftover = {
        frame.frame_id: frame.data[RUNNING_SKILL_KEY]
        for frame in session.engine.stack.frames
        if RUNNING_SKILL_KEY in frame.data
    }
    assert leftover == {}, (
        f"技能跑完帧上不得再带『正在跑哪个技能』：{leftover}（旧行为会把无懈窗口算成集智的）"
    )

    payload = pending_payload(session)
    assert payload is not None and payload["context"] is not None
    assert payload["context"]["requirement"] == "需要使用【无懈可击】", (
        "无懈窗口的『需要做什么』只能是这一问的；出现集智的文案就说明帧上的技能键又漏了"
    )
    assert payload["context"]["skill_hints"] == [], "这一步没有提供任何技能，技能串必须为空"


def test_the_watched_cards_are_private_to_the_pending_seat() -> None:
    """**私密观看**（票 15）：看牌堆顶的牌面只在**挂起者本人**的那份载荷里。

    用户口径（`acceptance.md` §C）："仅此技能拥有者观看，其他人不可见"。引擎侧已经保证
    观看不写 ``PlayerView``、不落带牌面的 delta（见 `test_hero_damage_after.py` 的视角判据）；
    接入层这条"当前挂起"的下发是**读取方**，同一处也要成立：收 ``Session`` 时，挂起者
    不是人类座位 ⇒ ``slots[].card`` / ``revealed`` 必须抹掉（否则任何"人类不是挂起者"的
    下发——陈旧应答的 409 现状等——都会把别人观看的牌面直接送出去）。

    **正反两面都断**（`CODING_STANDARDS.md` §6）：把 ``human_seat`` 换成挂起者本人时，
    同一个载荷必须**带着**牌面——否则"恒抹掉"也会让这条测试变绿，而私密观看就退化成了
    "谁都不能看"。
    """
    session = _yiji_real_session()
    query = session.pending
    assert query is not None and query.kind == "SELECT_CARDS"
    assert query.revealed, "【遗计】的选牌询问带着观看授予（前置）"
    watched = {card.card_id for card in query.revealed}

    stranger = pending_payload(session)
    assert stranger is not None, "人类座位 0 不是挂起者，但载荷仍要给（只是不带牌面）"
    assert stranger["actor"] == 1, "这条询问的挂起者是座位 1（郭嘉）"
    assert len(stranger["slots"]) == len(watched), "位置（有几个）是公开事实，照给"
    assert all(slot["card"] is None for slot in stranger["slots"]), (
        f"别人的载荷里不得出现观看的牌面：{stranger['slots']}"
    )
    assert stranger["revealed"] == [], "观看授予本身就是牌面，别人的载荷里必须为空"
    assert stranger["dialog"] is None, (
        "亮牌弹窗提示也只发给挂起者本人：别人的屏幕连『这是私密亮牌』都不用知道"
    )

    # 反向对照：把人类座位换成挂起者本人 ⇒ 同一个载荷**必须**带牌面。
    session.human_seat = 1
    owner = pending_payload(session)
    assert owner is not None
    assert owner["dialog"] == "reveal", "持有者本人这一步走亮牌弹窗"
    assert {slot["card"]["card_id"] for slot in owner["slots"] if slot["card"]} == watched, (
        "持有者本人必须看得到那两张牌（否则'私密'变成了'谁都不能看'）"
    )
    assert {card["card_id"] for card in owner["revealed"]} == watched


def test_the_409_path_does_not_hand_the_watched_faces_to_a_query_without_a_viewer() -> None:
    """评审 finding ①：票 15 的**私密观看**在 409 那条**裸 ``Query``** 路径上也必须判归属。

    ``serve.py`` 的 409 分支把 :attr:`StaleAnswer.pending`（一份**裸 ``Query``**，不带
    ``session``）交给 :func:`pending_payload`。旧签发把裸 ``Query`` 当"构造时本就只为人类
    座位"**原样放行**，而"当前挂起者是人类座位"这条判据只写在收 ``Session`` 的分支里 ——
    于是两张观看牌面随 409 直接下发（本例在修复前实测泄露：桃园结义 / 万箭齐发）。

    这里走**产品的 409 机制本身**：真 :meth:`Session.submit_answer` 因序号过期抛
    :class:`StaleAnswer`，其 ``pending`` 就是引擎的当前挂起（带真【遗计】的 ``revealed``）。
    拿不到查看者（裸 ``Query``）时**默认抹掉**（fail-closed）；拿得到且与挂起者同座时才带
    牌面 —— 正反两面都在这里断，免得"恒抹掉"也能变绿。
    """
    session = _yiji_real_session()
    query = session.pending
    assert query is not None and query.kind == "SELECT_CARDS"
    assert int(query.actor) != int(session.human_seat), "前置：挂起者不是人类座位（0）"
    watched = {card.card_id for card in query.revealed}
    assert watched, "【遗计】的选牌询问带着观看授予（前置）"
    stale = query.legal_actions[0].model_copy(update={"answers_seq": -1})

    with pytest.raises(StaleAnswer) as info:
        session.submit_answer(stale)
    error = info.value
    assert error.pending is query, "409 附带的就是引擎当前挂起（原样）"

    payload = pending_payload(error.pending)
    assert payload is not None
    assert len(payload["slots"]) == len(watched), "位置（有几个）是公开事实，照给"
    assert all(slot["card"] is None for slot in payload["slots"]), (
        f"裸 Query（409 路径）拿不到查看者 ⇒ 默认不得带牌面：{payload['slots']}"
    )
    assert payload["revealed"] == [], "观看授予本身就是牌面，拿不到查看者时须为空"
    assert payload["dialog"] is None, "拿不到查看者时也不下发亮牌弹窗提示（fail-closed）"

    # 产品调用点（``serve.py`` 的 409 分支）：查看者 = 这个会话的人类座位（0）≠ 挂起者（1）
    # ⇒ 照样抹掉。异常自己带着 human_seat，那条路径因此判得出归属。
    product = pending_payload(error.pending, human_seat=error.human_seat)
    assert product is not None
    assert all(slot["card"] is None for slot in product["slots"]), (
        "409 的下发方只需原样转交 StaleAnswer.human_seat，不得再漏牌面"
    )
    assert product["dialog"] is None, "非挂起者的 409 载荷同样不带亮牌弹窗提示"

    # 反向对照：把查看者声明成挂起者本人 ⇒ 同一份裸 Query 必须带牌面。
    owner = pending_payload(error.pending, human_seat=int(query.actor))
    assert owner is not None
    assert {slot["card"]["card_id"] for slot in owner["slots"] if slot["card"]} == watched, (
        "持有者本人必须看得到那两张牌（否则'私密'变成了'谁都不能看'）"
    )
    assert owner["dialog"] == "reveal", "持有者本人的 409 载荷照常开亮牌弹窗"


def test_the_hanging_payload_still_shows_the_watched_faces_to_the_owner() -> None:
    """反向（票 15 私密观看的**正常挂起路径**）：人类座位就是挂起者时，牌面必须照给。

    与上一条互补：那条钉"409 拿不到查看者 ⇒ 抹掉"，这条钉"拿得到且同座 ⇒ 不抹"。
    恒抹掉会让私密观看退化成"谁都不能看"。
    """
    session = _yiji_real_session()
    query = session.pending
    assert query is not None and query.kind == "SELECT_CARDS"
    watched = {card.card_id for card in query.revealed}
    session.human_seat = int(query.actor)  # 正常挂起：人类就是挂起者

    payload = pending_payload(session)
    assert payload is not None
    assert {slot["card"]["card_id"] for slot in payload["slots"] if slot["card"]} == watched
    assert {card["card_id"] for card in payload["revealed"]} == watched
    assert payload["dialog"] == "reveal", "正常挂起路径：持有者本人的选牌步走亮牌弹窗"


def test_the_context_fixture_refuses_a_key_that_damage_frames_never_carry() -> None:
    """retro-2 S2 的守卫：合成帧不许注入引擎不写的键。

    正是这一档假绿盖住了票 12 的硬违规（被动帧读 ``skill_id``）。守卫只有几行，钉住它；
    **正反两面都断**，免得"守卫恒抛"也算通过。
    """
    with pytest.raises(AssertionError, match="skill_id"):
        _context_fixture(
            [SeatSpec(), SeatSpec()],
            frame_kind=FrameKind.DAMAGE,
            frame_data={"target": 1, "source": 0, "skill_id": "hero.guojia.yiji"},
        )
    # 正向对照：SKILL 帧本来就写 skill_id，照常放行。
    engine, _ = _context_fixture(
        [SeatSpec(hero="guojia"), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "hero.guojia.yiji", "source": 0},
    )
    assert engine.stack.frames[-1].data["skill_id"] == "hero.guojia.yiji"


def test_query_context_walks_the_zhiheng_step_with_its_own_wording() -> None:
    """【制衡】单步（票 04）也有自己的问法：``SELECT_CARDS`` 读 ``"card"`` 键。

    单步技能没有第二条步骤文案，故只钉这一条；键的取法与【离间】/【青囊】/【结姻】同源。
    """
    engine, state = _context_fixture(
        [SeatSpec(hero="sunquan"), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "hero.sunquan.zhiheng", "source": 0},
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND, Zone.EQUIP), optional=True)
    assert query_context(engine, cards_query)["requirement"] == "弃置任意张牌（手牌 / 装备区）"


def test_query_context_walks_the_rende_steps_with_their_own_wording() -> None:
    """【仁德】两步各有各的问法（票 05）：先"选择任意张要交给其他角色的手牌"，再"交给谁"。

    键的取法完全复用【离间】/【青囊】/【结姻】/【制衡】那一套：``SELECT_CARDS`` 读
    ``"card"``、``SELECT_OPTION`` 读询问 ``skill_id`` 冒号后那段（执行器发 ``rende:seat``）。
    """
    engine, state = _context_fixture(
        [SeatSpec(hero="liubei"), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "hero.liubei.rende", "source": 0},
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND,), optional=True)
    assert query_context(engine, cards_query)["requirement"] == (
        "选择任意张要交给其他角色的手牌"
    )

    option_query = _skill_step_option_query(state, skill_id="rende:seat", options=("seat:1",))
    assert query_context(engine, option_query)["requirement"] == "选择交给哪名其他角色"


def test_query_context_walks_the_fanjian_steps_with_their_own_wording() -> None:
    """【反间】三步各有各的问法（票 06）：步 2/3 的文案要写出**归属**（"由目标…"），
    否则发动者看不懂为什么屏幕跑到别人那儿去了（票面明写的要求）。"""
    engine, state = _context_fixture(
        [SeatSpec(hero="zhouyu"), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "hero.zhouyu.fanjian", "source": 0},
    )

    seat_query = _skill_step_option_query(state, skill_id="fanjian:seat", options=("seat:1",))
    assert query_context(engine, seat_query)["requirement"] == "选择一名其他角色"

    suit_query = _skill_step_option_query(
        state, skill_id="fanjian:suit", options=("heart", "spade")
    )
    assert query_context(engine, suit_query)["requirement"] == "由目标选择一种花色"

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND,))
    assert query_context(engine, cards_query)["requirement"] == "由目标从你的手牌中选择一张"

    repeat_query = _skill_step_option_query(
        state, skill_id="fanjian:seat:1", options=("seat:1",)
    )
    assert query_context(engine, repeat_query)["requirement"] == "选择一名其他角色", (
        "同一步问多次时执行器补的序号（``:1``）只用于答案缓存，不该让文案掉回 summary"
    )


def test_query_context_falls_back_to_the_one_line_requirement_for_other_active_skills() -> None:
    """没有 ``step_requirements`` 的技能仍读一句话的 summary（旧技能一字不改）。

    A 族六条主动技自票 06 起**全部**有了逐步文案，样本因此是**装备技能**；票 11 又把
    【雌雄双股剑】补上了选牌步文案，故样本改用同样没有逐步文案的【丈八蛇矛】
    ——回退面本身是通用的（读 :attr:`~sgs.skills.catalog.SkillDef.requirement`），
    没有理由再绑在某条逐票要补文案的技能上（那会让本用例每票都要跟着改）。
    """
    engine, state = _context_fixture(
        [SeatSpec(equip=(cards_of_type(_context_pack(), "serpent_spear")[0],)), SeatSpec()],
        frame_kind=FrameKind.SKILL,
        frame_data={"skill_id": "equip.serpent_spear", "source": 0},
    )

    cards_query = _skill_step_cards_query(state, zones=(Zone.HAND,))
    assert query_context(engine, cards_query)["requirement"] == "选择两张手牌当【杀】使用或打出"


def test_every_product_pending_payload_call_names_its_viewer() -> None:
    """CODING_STANDARDS §6 的机械半（票 15 私密观看泄露的回归闸）。

    ``pending_payload`` 要知道"这是谁的挂起"才能决定抹不抹掉观看牌面。产品调用点要么传
    ``Session``（查看者从会话里读），要么**显式** ``human_seat=``；裸传一个 ``Query`` 等于把
    判定权交给默认值——票 15 的 409 路径（``serve.py`` 把 ``StaleAnswer.pending`` 原样交出去）
    就是这么把两张牌面吐出去的。测试自己当然可以用裸 ``Query`` 去钉 fail-closed 行为。
    """
    src = (REPO_ROOT / "tools" / "sgs_web" / "serve.py").read_text(encoding="utf-8")

    bad: list[str] = []
    for line in src.splitlines():
        code = line.split("#", 1)[0]
        if "pending_payload(" not in code or code.lstrip().startswith("def "):
            continue
        args = code.split("pending_payload(", 1)[1].strip()
        if "human_seat=" in args or args.startswith("session"):
            continue
        bad.append(code.strip())

    assert not bad, (
        "产品代码里的 pending_payload 调用没有声明查看者"
        "（裸 Query 会 fail-closed 抹掉牌面）：\n  " + "\n  ".join(bad)
    )


# ---------------------------------------------------------------------------
# W4-1：预发动清单走**真会话**下发（主动入口），取消是纯本地态、零 action
# ---------------------------------------------------------------------------

RENDE = "hero.liubei.rende"


def _session_at_rende_play_phase() -> Session:
    """真会话：人类座位 = 刘备，驱动到"出牌阶段且【仁德】有预发动清单"那一刻。"""
    session = Session(
        seed=20261012,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        heroes=("liubei", "zhouyu"),
        human_seat=0,
    )
    for _ in range(400):
        pending = session.pending
        if pending is None:
            raise AssertionError("会话提前结束，没走到【仁德】的出牌阶段")
        if pending.kind == "PLAY_PHASE" and RENDE in pending.preactivations:
            return session
        session.submit_answer(fallback_action(pending))
    raise AssertionError("400 次应答内没走到【仁德】的出牌阶段")


def test_the_pending_payload_carries_the_play_phase_preactivations() -> None:
    """跨线契约：``preactivations`` 必须由 ``pending_payload`` 显式下发（读取方 = app.js）。"""
    session = _session_at_rende_play_phase()

    payload = pending_payload(session)

    assert payload is not None
    assert "preactivations" in payload and "preactivation" in payload, (
        "两个键恒在（没有清单时给空值），读取方不必先判键存在"
    )
    steps = payload["preactivations"][RENDE]
    assert [step["name"] for step in steps] == ["card", "seat"]
    assert [step["order"] for step in steps] == [0, 1]
    # W4-fix-3：`wording` = 声明上的 `step_requirements`（界面据此画这一问的人话）。
    # `kind`（评审 Fix 2）= 这一步**选什么**：类型是规则级事实、由服务端按步骤声明类型
    # 下发，读取方 = `preactivation.js:preactivationStepKind`（不再按 `pool[0].options[0]`
    # 猜——目标由牌名决定的空行排最前时会猜错）。
    assert set(steps[0]) == {"name", "kind", "zones", "min", "max", "pool", "order", "wording"}
    assert [step["kind"] for step in steps] == ["card", "seat"]
    assert steps[0]["wording"] == "选择任意张要交给其他角色的手牌"
    assert steps[0]["zones"] == ["hand"]
    assert steps[0]["max"] >= steps[0]["min"] >= 1
    assert steps[1]["wording"] == "选择交给哪名其他角色"
    assert steps[1]["pool"][0]["options"], "选座位步的候选（seat:N）也下发了"
    assert payload["preactivation"] == [], "主动入口没有单份清单"


def test_the_preactivation_manifest_is_not_written_into_the_journal() -> None:
    """清单是**派生数据**：不进记录流，既有 Golden Replay 因此逐字节不变。"""
    session = _session_at_rende_play_phase()
    record = next(
        record
        for record in reversed(session.engine.records)
        if record.kind == "query" and record.query is session.pending
    )

    raw = record.query.model_dump(mode="json")

    assert "preactivations" not in raw and "preactivation" not in raw


def test_the_pending_payload_forwards_a_passive_activation_manifest() -> None:
    """W4-2：**被动入口**的单份清单也要由 ``pending_payload`` 下发。

    真实产出路径：``Engine._build_query(SKILL_ACTIVATION)`` 把
    ``SkillActivationContext.preactivation``（模型字段）写进询问；这里用**同一个询问模型**
    的形状验投影那一半（投影曾把询问字段读成另一个名字 ⇒ 清单恒空，前端永远进不了被动
    预发动）。读取方 = ``app.js:preactivationManifest``。
    """
    from sgs.state import SkillActivationQuery, Step, StepPool

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(), hero="sunquan"), SeatSpec()],
        turn_seat=0,
    )
    step = Step(name="card", zones=(Zone.HAND,), min=1, max=1,
                pool=(StepPool(when=(), options=("7",)),), order=0)
    query = SkillActivationQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="是否发动该技能？",
        legal_actions=(),
        view=project(state, 0),
        skill_id="equip.green_dragon_blade",
        preactivation=(step,),
    )

    payload = pending_payload(query, human_seat=0)

    assert payload is not None
    assert payload["preactivation"] and payload["preactivation"][0]["name"] == "card"
    assert payload["preactivation"][0]["pool"][0]["options"] == ["7"]
    assert payload["preactivations"] == {}, "被动入口没有「技能 id → 清单」那张表"
    assert payload["preview"] is True, (
        "【青釭剑】有流水线 ⇒ 这一问声明**步骤预览**可用（票 11 的新信息通道）"
    )


def test_a_conversion_manifest_never_declares_step_preview() -> None:
    """转化清单**不是**流水线渲染出来的 ⇒ 整问都不声明 ``preview``（用户 2026-12-08 报障）。

    谋关羽【武圣】是第一条"转化清单 + 出牌阶段开头的座位步流水线"同 id 并存的技能：
    旧判据只看 ``flow_for(skill_id)``，会拿到那条**座位**流水线并声明 ``preview``，玩家一点
    转化清单就发预览、端点拿 ``Step.order`` 回指到座位步 ⇒「取不到候选，请重试」。
    判据因此按**清单来源**（``transform_preactivations`` 这张表）fail-closed。
    """
    from sgs.state import PlayPhaseQuery, Step

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(), hero="mou_guanyu"), SeatSpec()],
        turn_seat=0,
    )
    steps = (
        Step(name="card", zones=(Zone.HAND,), min=1, max=1,
             pool=(), order=0, kind="card"),
        Step(name="product", min=1, max=1, pool=(), order=1, kind="option"),
        Step(name="seat", min=1, max=1, pool=(), order=2, kind="seat"),
    )
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段：使用一张牌，或结束出牌阶段。",
        legal_actions=(),
        view=project(state, 0),
        transform_preactivations={"hero.mou_guanyu.wusheng": steps},
    )

    payload = pending_payload(query, human_seat=0)

    assert payload is not None
    assert "preview" not in payload, (
        "转化清单由转化提供者现算、没有可回指的流水线 ⇒ 整问都不声明预览"
    )


# ---------------------------------------------------------------------------
# 票 11：步骤预览端点——预发动清单一步的**只读**现算（与校验器同一份池回调）
# ---------------------------------------------------------------------------

CHULI = "hero.jie_huatuo.chuli"


def _session_at_chuli_play_phase() -> Session:
    """真会话：4 人局，人类 = 界华佗（群），对面曹操 / 司马懿（魏）、刘备（蜀）。

    停在【除疠】的出牌阶段：清单是**一步多选座位步**（任意名、势力互异），候选池按
    "本步已选的座位"现算——静态清单表达不了这条（`ordered=True, hi>1` 的步不下发候选），
    正是预览要服务的形状。
    """
    session = Session(
        seed=1,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        heroes=("jie_huatuo", "caocao", "simayi", "liubei"),
        human_seat=0,
    )
    for _ in range(400):
        pending = session.pending
        if pending is None:
            raise AssertionError("会话提前结束，没走到【除疠】的出牌阶段")
        if pending.kind == "PLAY_PHASE" and CHULI in (pending.preactivations or {}):
            return session
        session.submit_answer(fallback_action(pending))
    raise AssertionError("400 次应答内没走到【除疠】的出牌阶段")


def _submit_chuli(session: Session) -> None:
    """在【除疠】的出牌阶段里点技能 ⇒ 停在座位多选那一问上。"""
    query = session.pending
    assert query is not None
    action = next(
        (
            candidate
            for candidate in query.legal_actions
            if isinstance(candidate, ActivateSkill) and candidate.skill_id == CHULI
        ),
        None,
    )
    assert action is not None, "前提：出牌阶段候选里有【除疠】"
    session.submit_answer(action)


def test_the_seat_multi_payload_says_when_the_click_order_matters() -> None:
    """票 13：`ordered` 通道的读取方载荷——除疠的座位多选带 ``ordered: True``。

    写方 = 引擎（``PickSeats(preserve_order=True)`` → :meth:`Engine.ask_seats` 的
    ``ordered=True``）；``ordered`` 与 ``structural`` 同一姿态（``exclude=True``，不进记录
    流），故投影在 :func:`pending_payload` 里显式补键。读方 =
    ``pending.js:seatMultiChoices``：只有看到它才按点击序交 ``seat:N``（否则按 ``options``
    原序规范化，即 2026-11-09 的旧口径）。座位面本身不因这一位改变（``option_seats`` 照旧）。
    """
    session = _session_at_chuli_play_phase()
    _submit_chuli(session)
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.SELECT_OPTIONS

    payload = pending_payload(session)

    assert payload["ordered"] is True, "除疠按点击序弃牌 / 摸牌"
    assert payload["option_seats"], "座位多选面必须有 option_seats（前端据此进 seat-multi）"
    assert set(payload["option_seats"]) == set(payload["options"])
    # mo-caozhi 票 01 / FW01：`Kingdom.MO` 落地后势力闭集是 6 项 ⇒ 结构上界跟着 5 → 6
    # （`active.py:_CHULI_MAX_TARGETS = len(Kingdom)`，不是硬编码）。
    assert (payload["min_selected"], payload["max_selected"]) == (1, 6), (
        "下限 1；上限 = 势力闭集大小（结构上界）"
    )


def _registry_with(session: Session):
    """把**已经驱动到目标询问**的会话挂进一个真注册表（HTTP 用例的进入姿势）。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    registry.sessions[session.session_id] = session
    return registry


def _preview(registry, session: Session, body: dict) -> tuple[int, dict]:
    """打真处理器（不开端口）：路由、409 / 400 的映射与 JSON 都是产品代码给出的。"""
    return _post_with_the_real_handler(
        registry, f"/api/sessions/{session.session_id}/preview", body
    )


def test_the_preview_endpoint_returns_the_same_pool_the_validator_uses() -> None:
    """票 11 的同源断言：预览的 ``options`` 与 ``validate_activation`` 的裁决必须一致。

    【除疠】的座位池按"本步已选的座位"现算（势力互异）：先点 1 号位（魏），同势力的
    2 号位必须立刻从候选里消失。判据不是"预览说得像"，而是**同一个** ``_chuli_targets``：
    预览说能点的每个座位，校验器都收；预览说不能点的，校验器就拒。
    """
    from sgs.skills.preactivation import validate_activation

    session = _session_at_chuli_play_phase()
    registry = _registry_with(session)
    pending = session.pending
    state, owner = session.engine.state, pending.actor

    assert pending_payload(session)["preview"] is True, (
        "真载荷声明预览可用：前端只在**带了这个键**的询问上发预览（旧载荷逐字段不变）"
    )

    status, first = _preview(
        registry, session, {"answers_seq": pending.seq, "skill_id": CHULI, "answers": []}
    )
    assert status == 200
    assert first["cursor"] == 0 and first["kind"] == "seat"
    assert {"seat:1", "seat:2"} <= set(first["options"]), (
        f"一开始两名魏将都能选：{first['options']}"
    )
    assert first["can_submit"] is False, "一名目标都还没选 ⇒ 不能提交"

    status, second = _preview(
        registry,
        session,
        {
            "answers_seq": pending.seq,
            "skill_id": CHULI,
            "answers": [{"name": "seat", "values": [1]}],
        },
    )
    assert status == 200
    assert second["cursor"] == 0, "多选座位步：光标停在它上面（还能继续加人）"
    assert "seat:2" not in second["options"], "同势力（魏）的 2 号位必须立刻变灰"
    assert "seat:3" in second["options"], "异势力（蜀）照旧可选"
    assert second["can_submit"] is True, "已经够 1 名 ⇒ 此刻就能提交"

    # **同源**：候选 → 校验器逐个对表（不重算池，也不读另一份实现）。
    for option in second["options"]:
        assert validate_activation(state, owner, CHULI, (), ("seat:1", option)) is None, (
            f"预览说 {option} 能点 ⇒ 校验器必须收"
        )
    assert validate_activation(state, owner, CHULI, (), ("seat:1", "seat:2")) is not None, (
        "预览说 2 号位不能点 ⇒ 校验器必须拒（势力互异）"
    )


def test_the_preview_endpoint_writes_nothing() -> None:
    """只读全停：不建询问、不写记录、不耗序号、不搬牌、不抽随机数。

    与 :meth:`Engine.respond_candidates` 同一条纪律——预览是"每变一次选择问一次"的热路径，
    它一旦有副作用，最轻的症状就是记录流里凭空多一条。
    """
    session = _session_at_chuli_play_phase()
    registry = _registry_with(session)
    pending = session.pending
    records = session.engine.records
    hand_sizes = tuple(len(player.hand) for player in session.engine.state.players)

    for answers in ([], [{"name": "seat", "values": [1]}]):
        status, _body = _preview(
            registry,
            session,
            {"answers_seq": pending.seq, "skill_id": CHULI, "answers": answers},
        )
        assert status == 200

    assert session.engine.records == records, "记录流一条都不能多（含拒绝记录）"
    assert len(session.engine.records) == len(records)
    assert session.pending is pending and session.pending.seq == pending.seq, (
        "当前挂起与它的序号都不许动（没有建询问、没有耗序号）"
    )
    assert tuple(len(player.hand) for player in session.engine.state.players) == hand_sizes, (
        "一张牌都不许搬"
    )


def test_the_preview_endpoint_rejects_a_stale_answers_seq() -> None:
    """``answers_seq`` 对不上当前挂起 ⇒ 409，**与 ``/answer`` 同形**（错误 + 当前挂起）。"""
    session = _session_at_chuli_play_phase()
    registry = _registry_with(session)
    pending = session.pending

    status, body = _preview(
        registry,
        session,
        {"answers_seq": pending.seq + 1, "skill_id": CHULI, "answers": []},
    )

    assert status == 409
    assert set(body) == {"error", "pending"}, "与 /answer 的 409 同一个形状"
    assert body["pending"]["seq"] == pending.seq, "下发的是**当前**那一问"
    assert "过期" in body["error"]


def test_the_preview_endpoint_rejects_a_skill_without_an_issued_manifest() -> None:
    """``skill_id`` 必须是这次询问里**下发过清单**的技能（否则 400，不静默回一份空候选）。"""
    session = _session_at_chuli_play_phase()
    registry = _registry_with(session)

    status, body = _preview(
        registry,
        session,
        {
            "answers_seq": session.pending.seq,
            "skill_id": "hero.liubei.rende",
            "answers": [],
        },
    )

    assert status == 400
    assert "预发动清单" in body["error"]


def test_the_preview_endpoint_rejects_a_malformed_answers_prefix() -> None:
    """``answers`` 必须是**清单步名的前缀**；形状 / 步名 / 长度不对一律 400（不猜、不静默纠正）。"""
    session = _session_at_chuli_play_phase()
    registry = _registry_with(session)
    seq = session.pending.seq

    # 步名不是清单里的那一步（清单只有一步 `seat`）
    status, body = _preview(
        registry,
        session,
        {"answers_seq": seq, "skill_id": CHULI, "answers": [{"name": "card", "values": []}]},
    )
    assert status == 400 and "步名" in body["error"]

    # 前缀比清单还长
    status, body = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": CHULI,
            "answers": [{"name": "seat", "values": []}, {"name": "seat", "values": [1]}],
        },
    )
    assert status == 400

    # `answers` 不是数组
    status, body = _preview(
        registry, session, {"answers_seq": seq, "skill_id": CHULI, "answers": "seat"}
    )
    assert status == 400 and "数组" in body["error"]


def test_the_preview_endpoint_is_cheap_enough_for_every_selection_change() -> None:
    """性能底线：单次预览是本机 **< 5 ms** 的量级（票面口径），且**不碰** ``view()``。

    预览只调这一步骤的派生回调（座位池 / 选项闭集 / 选牌面），**不**建投影、不扫记录流
    ——票 01 之前一次 ``view()`` 要 2.4 s。这里钉一条宽上限（20 ms），实测值写进票面
    ``## Answer``。
    """
    import statistics
    import time

    session = _session_at_chuli_play_phase()
    registry = _registry_with(session)
    pending = session.pending
    body = {
        "answers_seq": pending.seq,
        "skill_id": CHULI,
        "answers": [{"name": "seat", "values": [1]}],
    }
    registry.preview(session, body)  # 预热（首次会填 CATALOG 的惰性缓存）

    samples = []
    for _ in range(200):
        started = time.perf_counter()
        registry.preview(session, body)
        samples.append(time.perf_counter() - started)
    median = statistics.median(samples)
    p95 = statistics.quantiles(samples, n=20)[18]

    assert median < 0.020, f"单次预览中位 {median * 1000:.3f} ms 太慢（票面口径 < 5 ms）"
    assert p95 < 0.020, f"单次预览 p95 {p95 * 1000:.3f} ms 太慢"


# ---------------------------------------------------------------------------
# 票 15：选牌面预览——自家手牌面上的"哪些槽位还点得动"由后端现算（`SELECT_CARDS`）
# ---------------------------------------------------------------------------

YEYAN = "hero.shen_zhouyu_mobile.yeyan"


def _session_at_yeyan_cost_face() -> Session:
    """真会话：4 人局，人类 = 神周瑜（移动版），停在【业炎】的**代价选牌步**。

    【业炎】的代价面是 ``SelectionSpec(zones=(HAND,), total=(4,4), max_per_suit=1)``
    （`skills/active.py:_yeyan_effect`）：候选枚举只留"四花色各一张"的组合，提交是
    fail-closed 的成员判定——正是本票要同源复用的那一条。

    驱动是确定性的（种子 4；其余询问取超时兜底）：出牌阶段发动【业炎】→ 分配弹窗里给
    1 号位计 2 点（计数 ≥ 2 才要付代价）→ 停在四色选牌面。

    牌堆档位显式钉 ``standard_108``（doudizhu 票 01）：下面五条用例的手牌面
    （6 张 ♣♥♥♣♦♠）是 108 档种子 4 的局面；默认档翻到 160 会换牌堆 ⇒ 显式选档，
    不静默跟随产品默认档。
    """
    session = Session(
        seed=4,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        heroes=("shen_zhouyu_mobile", "caocao", "sunquan", "liubei"),
        human_seat=0,
        pack=load_content_pack(deck_profile="standard_108"),
    )
    activated = False
    for _ in range(600):
        pending = session.pending
        if pending is None:
            raise AssertionError("会话提前结束，没走到【业炎】的代价选牌步")
        if pending.kind == "PLAY_PHASE" and not activated:
            action = next(
                (
                    item
                    for item in pending.legal_actions
                    if getattr(item, "skill_id", None) == YEYAN
                ),
                None,
            )
            if action is not None:
                activated = True
                session.submit_answer(action)
                continue
        if pending.kind == "DISTRIBUTE" and activated:
            heavy = next(
                (
                    item
                    for item in pending.legal_actions
                    if item.kind == "Distribute" and dict(item.counts) == {1: 2}
                ),
                None,
            )
            assert heavy is not None, "付得起代价时单座上限必须是 3（计数 2 才进代价步）"
            session.submit_answer(heavy)
            continue
        if pending.kind == "SELECT_CARDS" and getattr(pending, "skill_id", None) == YEYAN:
            return session
        session.submit_answer(fallback_action(pending))
    raise AssertionError("600 次应答内没走到【业炎】的代价选牌步")


def _pick_preview(registry, session: Session, picks: object) -> tuple[int, dict]:
    """打真处理器的选牌预览（body = ``answers_seq`` + ``picks``，**没有** ``skill_id``）。"""
    return _post_with_the_real_handler(
        registry,
        f"/api/sessions/{session.session_id}/preview",
        {"answers_seq": session.pending.seq, "picks": picks},
    )


def test_the_pick_preview_disables_the_slots_the_engine_would_reject() -> None:
    """票 15 的同源断言：预览的 ``disabled`` = 引擎**真提交**会拒的那些槽位。

    判据不是"预览说得像"：``disabled`` 的每个槽位都拿一条**含它的满额组合**去真提交，
    引擎必须拒；反过来，预览说"点得动"的槽位必须存在于某条被接受的组合里
    （``can_submit`` 就是那一档：这组 picks **本身**是合法答案）。

    业炎代价面（真引擎，种子 4）= 6 张手牌 ♣♥♥♣♦♠、4 条"四色各一"的合法组合：

    - 什么都没点 ⇒ 每一槽都在某个合法补全里 ⇒ ``disabled`` 空；
    - 点第 1 张♣ ⇒ 另一张♣（面内位置 3）补不出四色 ⇒ 立刻进 ``disabled``；
    - 再点第 1 张♥ ⇒ 这一组只留在一条组合里 ⇒ 另一张♥也进 ``disabled``；
    - 四张齐 ⇒ ``can_submit`` 真、``disabled`` 仍是那两张被占用的花色。
    """
    from sgs.engine import IllegalActionError

    session = _session_at_yeyan_cost_face()
    registry = _registry_with(session)
    pending = session.pending

    assert pending_payload(session)["pick_preview"] is True, (
        "真载荷声明**选牌预览**可用（前端只在带了这个键的询问上发预览）"
    )

    status, first = _pick_preview(registry, session, [])
    assert status == 200, first
    assert first["disabled"] == [], f"一个都没点时每一槽都点得动：{first}"
    assert first["can_submit"] is False, "0 张不是合法答案（total=(4,4)）"
    assert first["can_advance"] is True, "还没走进死路（凑得出合法的四色）"

    # 点第 1 张♣（面内位置 0）⇒ 另一张♣（位置 3）补不出"四色各一"。
    status, second = _pick_preview(registry, session, [0])
    assert status == 200, second
    assert second["disabled"] == ["slot:3"], (
        f"同花色的另一张必须灰（四色各一凑不出来）：{second['disabled']}"
    )
    assert second["can_submit"] is False and second["can_advance"] is True

    # 再点第 1 张♥（位置 1）⇒ 只剩 (0,1,4,5) 这一条补全，另一张♥（位置 2）也灰。
    status, third = _pick_preview(registry, session, ["slot:0", "slot:1"])
    assert status == 200, third
    assert third["disabled"] == ["slot:2", "slot:3"], (
        f"两条被占用的花色各剩一张都点不动：{third['disabled']}"
    )
    assert third["can_advance"] is True

    # ---- 同源：预览说不能点的，真提交必须被拒（缺满额 / 同花色重复两种形状）----
    without_disabled = [
        slot for slot in range(len(pending.slots)) if f"slot:{slot}" not in third["disabled"]
    ]
    assert without_disabled == [0, 1, 4, 5], "预览说点得动的恰好是那条唯一补全"
    assert pending.legal_actions and any(
        tuple(action.picks) == (0, 1, 4, 5) for action in pending.legal_actions
    ), "那条补全必须是候选里真有的那条"
    for disabled in (2, 3):
        swapped = tuple(sorted((0, 1, 4, disabled)))
        with pytest.raises(IllegalActionError):
            session.engine.submit(SelectCards(picks=swapped, answers_seq=pending.seq))
        assert session.pending is pending, "被拒的提交不改变挂起态"
    with pytest.raises(IllegalActionError):
        session.engine.submit(SelectCards(picks=(0, 1, 4), answers_seq=pending.seq))

    # 四张齐 ⇒ can_submit 真（这一组就是候选里那条），而灰的那两张不变。
    status, fourth = _pick_preview(registry, session, [0, 1, 4, 5])
    assert status == 200, fourth
    assert fourth["can_submit"] is True and fourth["can_advance"] is True
    assert fourth["disabled"] == ["slot:2", "slot:3"]
    session.engine.submit(SelectCards(picks=(0, 1, 4, 5), answers_seq=pending.seq))
    assert session.pending is not pending, "预览说能提交的那组，引擎必须真的收下"


def test_the_pick_preview_rejects_malformed_picks_and_the_wrong_face() -> None:
    """畸形 ``picks`` ⇒ 400；不是选牌面 ⇒ 400（不猜、不静默回一份空 ``disabled``）。

    静默回落会让界面把"看不到来源的面"当成"全都点得动"（spec §6 #5），故形状不对一律
    400——与票 11 的 ``answers`` 前缀同一条纪律。
    """
    session = _session_at_yeyan_cost_face()
    registry = _registry_with(session)
    pending = session.pending

    # 不是数组 / 越界 / 重复 / 布尔 / 小数 / 认不出的写法。
    for malformed in ("slot:0", [len(pending.slots)], [0, 0], [True], [1.5], ["slot:x"], [-1]):
        status, body = _pick_preview(registry, session, malformed)
        assert status == 400, f"{malformed!r} 应当 400：{body}"
        assert body["error"], "400 必须带一句人话（前端据此写重试提示）"

    # 这一问不是选牌面（【除疠】的出牌阶段）：带 picks 的载荷 400，而不是回一份猜的禁用集。
    other = _session_at_chuli_play_phase()
    other_registry = _registry_with(other)
    status, body = _post_with_the_real_handler(
        other_registry,
        f"/api/sessions/{other.session_id}/preview",
        {"answers_seq": other.pending.seq, "picks": []},
    )
    assert status == 400, body
    assert "选牌" in body["error"]


def test_the_pick_preview_writes_nothing() -> None:
    """只读全停：不建询问、不写记录、不耗序号、不搬牌、不抽随机数。"""
    session = _session_at_yeyan_cost_face()
    registry = _registry_with(session)
    pending = session.pending
    records = session.engine.records
    hand_sizes = tuple(len(player.hand) for player in session.engine.state.players)
    deck = tuple(session.engine.state.deck)

    for picks in ([], [0], [0, 1], [0, 1, 4, 5]):
        status, _body = _pick_preview(registry, session, picks)
        assert status == 200

    assert session.engine.records == records, "记录流一条都不能多（含拒绝记录）"
    assert len(session.engine.records) == len(records)
    assert session.pending is pending and session.pending.seq == pending.seq
    assert tuple(len(player.hand) for player in session.engine.state.players) == hand_sizes
    assert tuple(session.engine.state.deck) == deck, "牌堆顺序也不许动（没抽随机数）"


def test_the_pick_preview_rejects_a_stale_answers_seq() -> None:
    """``answers_seq`` 对不上当前挂起 ⇒ 409，**与 ``/answer`` / 票 11 的预览同形**。"""
    session = _session_at_yeyan_cost_face()
    registry = _registry_with(session)
    pending = session.pending

    status, body = _post_with_the_real_handler(
        registry,
        f"/api/sessions/{session.session_id}/preview",
        {"answers_seq": pending.seq + 1, "picks": []},
    )

    assert status == 409
    assert set(body) == {"error", "pending"}, "与 /answer 的 409 同一个形状"
    assert body["pending"]["seq"] == pending.seq
    assert "过期" in body["error"]


def test_the_pick_preview_is_cheap_enough_for_every_pick() -> None:
    """性能底线：单次选牌预览也是 **< 5 ms** 的量级（每次点牌问一次）。

    它只枚举这一面的组合（`effects/actions.py:select_card_picks`，与候选生成同一条），
    **不**建投影、不扫记录流。这里钉一条宽上限（20 ms），实测值写进票面 ``## Answer``。
    """
    import statistics
    import time

    session = _session_at_yeyan_cost_face()
    registry = _registry_with(session)
    pending = session.pending
    registry.preview(session, {"answers_seq": pending.seq, "picks": [0, 1]})  # 预热

    samples = []
    for _ in range(200):
        started = time.perf_counter()
        registry.preview(session, {"answers_seq": pending.seq, "picks": [0, 1]})
        samples.append(time.perf_counter() - started)
    median = statistics.median(samples)
    p95 = statistics.quantiles(samples, n=20)[18]

    assert median < 0.020, f"单次选牌预览中位 {median * 1000:.3f} ms 太慢（票面口径 < 5 ms）"
    assert p95 < 0.020, f"单次选牌预览 p95 {p95 * 1000:.3f} ms 太慢"


# ---------------------------------------------------------------------------
# 票 02：同一时机的激活面——N ≥ 2 条候选时**逐候选**下发各自的预发动清单
# ---------------------------------------------------------------------------

DAWU = "hero.shen_zhugeliang.dawu"
KUANGFENG = "hero.shen_zhugeliang.kuangfeng"


def _session_at_a_two_skill_activation_face() -> Session:
    """真会话：神诸葛亮的结束阶段——【狂风】【大雾】同为 ``PHASE_FINISH`` ⇒ 一张面两条候选。

    ``heroes=("shen_zhugeliang", ...)`` 直接把神诸葛亮钉在人类座位上（不点将也确定）；
    其余询问取超时兜底（排列 = 恒等、技能 = 放弃），故驱动是确定性的。

    **必须钉在 ``PHASE_FINISH``**（lei-shenganning 票 95；table-ux-overhaul 票 17）：本用例
    钉的是"**可选段**的两候选面带 Pass"——同一时机的多段**强制**效果也会合成"先结哪一条"的
    面（面上**没有** Pass，例如【劫营】③ +【镇骨】），那张面不是本用例的判据。神诸葛亮
    ``TURN_START`` 的到期清扫曾在准备阶段摆出这种面，票 17 起它是**簿记段**、不再成面
    （`tests/test_hero_huo.py::test_dawu_and_kuangfeng_are_never_offered_at_turn_start`）。
    """
    session = Session(
        seed=7,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        heroes=("shen_zhugeliang", "zhouyu"),
        human_seat=0,
    )
    for _ in range(400):
        pending = session.pending
        if pending is None:
            raise AssertionError("会话提前结束，没走到结束阶段的激活面")
        if (
            pending.kind == "SKILL_ACTIVATION"
            and getattr(pending, "timing", None) == Timing.PHASE_FINISH
            and sum(1 for action in pending.legal_actions if action.kind == "ActivateSkill") >= 2
        ):
            return session
        session.submit_answer(fallback_action(pending))
    raise AssertionError("400 次应答内没走到「同一时机两条技能」的激活面")


def test_the_activation_face_forwards_a_manifest_per_candidate() -> None:
    """票 02 §3-2：逐候选清单经 ``pending_payload`` 下发（读取方 = ``preactivation.js``）。

    ``SkillActivationQuery.activation_preactivations`` 是**本地面**（``exclude=True``）：
    接入层必须显式转发，否则前端只能看到代表候选那一份（``preactivation``）——
    多候选面上选中另一条时就会展开成**别人的**清单。

    这里是**投影那一半**的判据（与 :func:`test_the_pending_payload_forwards_a_passive_activation_manifest`
    同姿态：用同一个询问模型的形状钉跨线契约；生产侧写方由引擎的
    ``ask_skill_activation`` 负责）。
    """
    from sgs.state import SkillActivationQuery

    state = build_state(
        pack=_context_pack(),
        seats=[SeatSpec(hand=(), hero="sunquan"), SeatSpec()],
        turn_seat=0,
    )
    card_step = Step(name="card", zones=(Zone.HAND,), min=1, max=1,
                     pool=(StepPool(when=(), options=("7",)),), order=0)
    seat_step = Step(name="seat", zones=(), min=1, max=1,
                     pool=(StepPool(when=(), options=("seat:1",)),), order=0)
    query = SkillActivationQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_FINISH,
        prompt="是否发动该技能？",
        legal_actions=(
            ActivateSkill(skill_id="demo.alpha", answers_seq=1),
            ActivateSkill(skill_id="demo.beta", answers_seq=1),
            Pass(answers_seq=1),
        ),
        view=project(state, 0),
        skill_id="demo.alpha",
        skill_ids=("demo.alpha", "demo.beta"),
        preactivation=(card_step,),
        activation_preactivations={"demo.alpha": (card_step,), "demo.beta": (seat_step,)},
    )

    payload = pending_payload(query, human_seat=0)

    assert payload is not None
    manifests = payload["activation_preactivations"]
    assert set(manifests) == {"demo.alpha", "demo.beta"}, (
        "两条候选各自的那一份都要到得了（键 = 候选的技能 id）"
    )
    assert manifests["demo.alpha"][0]["name"] == "card"
    assert manifests["demo.beta"][0]["name"] == "seat", "选中 beta 时不能读到 alpha 的清单"
    assert payload["preactivation"][0]["name"] == "card", (
        "单值 `preactivation` 仍是代表候选（第一条）那份——旧读取方一字不改"
    )


def test_the_real_two_skill_face_carries_the_key_and_both_candidates() -> None:
    """**生产路径**的一条 N = 2 激活面（神诸葛亮：狂风 / 大雾，同为结束阶段）。

    ``ask_skill_activation`` 的逐候选清单只对**已翻预发动**的技能渲染；狂风 / 大雾都不是
    （它们的步骤由钩子里的 ``SkillFlow`` 逐步问），故这张面上 ``activation_preactivations``
    是**空表**。这里钉两件事：键恒在（读取方不必先判键存在）、候选集合本来就在
    ``legal_actions``（含那条 `Pass` 出口）。
    """
    session = _session_at_a_two_skill_activation_face()

    payload = pending_payload(session)

    assert payload is not None and payload["kind"] == "SKILL_ACTIVATION"
    candidates = [
        action["skill_id"]
        for action in payload["legal_actions"]
        if action["kind"] == "ActivateSkill"
    ]
    assert sorted(candidates) == sorted([DAWU, KUANGFENG]), candidates
    assert [action["kind"] for action in payload["legal_actions"]].count("Pass") == 1, (
        "「都不发动」的入口由这条 Pass 决定，不是界面自己加的"
    )
    assert payload["activation_preactivations"] == {}, (
        "两条都是钩子驱动的触发技（未翻预发动）⇒ 没有逐候选清单；键仍在"
    )


def test_the_engine_writes_a_manifest_per_candidate_on_the_activation_face(monkeypatch) -> None:
    """复核修复 F3（`CODING_STANDARDS.md` §6）：逐候选清单的**写方在引擎**，投影只是转发。

    相邻两条用例各占一半：手搭 :class:`SkillActivationQuery` 的那条只证明投影会转发，
    真会话那条又恰好是空表（狂风 / 大雾未翻预发动）。于是"引擎写过这个键"从未与
    "投影转发了这个键"在**同一形状**上配对（§6 的 M4 同型错）。

    这里让两条**合成**技能翻到预发动、各带一条非空 flow，由
    ``Engine.ask_skill_activation`` 真的渲出逐候选清单，再把**引擎产出的**那条询问交给
    ``pending_payload``——本用例里一个手搭询问都没有。
    """
    from types import MappingProxyType

    import sgs.engine.game as game_module
    from sgs.effects import CarrierKind
    from sgs.skills import Hook, PickOption, SkillDef, SkillFlow
    from sgs.skills import catalog as catalog_module
    from sgs.skills import preactivation as preactivation_module

    alpha, beta = "hero.fake.face_alpha", "hero.fake.face_beta"

    def declared(skill_id: str, option: str) -> SkillDef:
        """一条已翻预发动的合成技能：``GAME_START`` 上一条单步 flow ⇒ 清单渲得出来。"""
        flow = SkillFlow(
            name=f"fake_manifest_{option}",
            steps=(PickOption(options=(option,), key=option),),
            effect=lambda host, frame, answers: None,
        )
        return SkillDef(
            skill_id=skill_id,
            locked=False,
            preactivated=True,
            carrier=CarrierKind.HERO,
            hooks=(Hook(Timing.GAME_START, flow=flow),),
        )

    declarations = {alpha: declared(alpha, "only_alpha"), beta: declared(beta, "only_beta")}
    # 三处都按**生产形状**注入：目录里的声明、`preactivated` 开关、由声明派生的 flow 登记表。
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**catalog_module.CATALOG, **declarations}),
    )
    monkeypatch.setattr(
        preactivation_module,
        "FLOWS",
        MappingProxyType(
            {
                **preactivation_module.FLOWS,
                alpha: ((Timing.GAME_START, declarations[alpha].hooks[0].flow),),
                beta: ((Timing.GAME_START, declarations[beta].hooks[0].flow),),
            }
        ),
    )
    monkeypatch.setattr(
        game_module, "preactivated_skill_ids", lambda: frozenset({alpha, beta})
    )

    engine = Engine.new_game(
        seed=7, rule_config=RuleConfig(player_count=2), pack=_context_pack()
    )
    engine.grant_skill(0, alpha)
    engine.grant_skill(0, beta)
    for _ in range(400):
        if engine.pending is not None:
            break
        engine._step()

    query = engine.pending
    assert query is not None and query.kind == QueryKind.SKILL_ACTIVATION, (
        f"开局应当停在两条技能的那张面上：实得 {getattr(query, 'kind', None)}"
    )
    face = tuple(
        action.skill_id for action in query.legal_actions if isinstance(action, ActivateSkill)
    )
    assert face == (alpha, beta), f"同一时机两条候选在一张面上（同档按 id）：实得 {face}"

    manifests = query.activation_preactivations
    assert set(manifests) == {alpha, beta}, (
        f"引擎给**每条**候选都渲了清单；实得 {sorted(manifests)}"
    )
    assert [step.name for step in manifests[alpha]] == ["only_alpha"]
    assert [step.name for step in manifests[beta]] == ["only_beta"]

    payload = pending_payload(query, human_seat=0)

    assert payload is not None
    forwarded = payload["activation_preactivations"]
    assert set(forwarded) == {alpha, beta}, (
        "投影把引擎写下的两条都转发（读取方 = preactivation.js）；"
        f"实得 {sorted(forwarded)}"
    )
    assert [step["name"] for step in forwarded[alpha]] == ["only_alpha"]
    assert [step["name"] for step in forwarded[beta]] == ["only_beta"]

    raw = json.loads(query.model_dump_json())
    assert "activation_preactivations" not in raw and "skill_ids" not in raw, (
        "两个本地面仍不进记录流：读取方读到 ≠ 记录流里有"
    )


def test_the_per_candidate_manifests_stay_out_of_the_record_stream() -> None:
    """票 02 §5：逐候选清单**不进记录流**（否则 47 条金录像一起变红）。"""
    from sgs.state import SkillActivationQuery

    state = build_state(
        pack=_context_pack(),
        seats=[SeatSpec(hand=(), hero="sunquan"), SeatSpec()],
        turn_seat=0,
    )
    step = Step(name="card", zones=(Zone.HAND,), min=1, max=1,
                pool=(StepPool(when=(), options=("7",)),), order=0)
    query = SkillActivationQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_FINISH,
        prompt="是否发动该技能？",
        legal_actions=(
            ActivateSkill(skill_id="demo.alpha", answers_seq=1),
            ActivateSkill(skill_id="demo.beta", answers_seq=1),
        ),
        view=project(state, 0),
        skill_id="demo.alpha",
        skill_ids=("demo.alpha", "demo.beta"),
        preactivation=(step,),
        activation_preactivations={"demo.alpha": (step,), "demo.beta": (step,)},
    )

    raw = json.loads(query.model_dump_json())

    assert "activation_preactivations" not in raw and "skill_ids" not in raw, (
        "两个本地面都不进序列化面（候选集合本来就在 legal_actions）"
    )


def test_a_foreign_viewer_does_not_get_the_actors_hand_from_a_per_candidate_manifest() -> None:
    """逐候选清单与 ``preactivation`` 是**同一条泄露面**：换一个查看者也要抹掉牌面候选。"""
    from sgs.state import SkillActivationQuery

    state = build_state(
        pack=_context_pack(),
        seats=[SeatSpec(hand=(), hero="sunquan"), SeatSpec()],
        turn_seat=0,
    )
    card_step = Step(name="card", zones=(Zone.HAND,), min=1, max=1,
                     pool=(StepPool(when=(), options=("7",)),), order=0)
    seat_step = Step(name="seat", zones=(), min=1, max=1,
                     pool=(StepPool(when=("7",), options=("seat:1",)),), order=1)
    query = SkillActivationQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_FINISH,
        prompt="是否发动该技能？",
        legal_actions=(ActivateSkill(skill_id="demo.alpha", answers_seq=1),),
        view=project(state, 0),
        skill_id="demo.alpha",
        skill_ids=("demo.alpha",),
        preactivation=(card_step, seat_step),
        activation_preactivations={"demo.alpha": (card_step, seat_step)},
    )

    payload = pending_payload(query, human_seat=1)

    masked = payload["activation_preactivations"]["demo.alpha"]
    assert masked[0]["zones"] == ["hand"], "区域 / 张数这些公开形状仍下发"
    assert all(not row["options"] for row in masked[0]["pool"]), "选牌候选被抹掉"
    assert all(not row["when"] for row in masked[1]["pool"]), (
        "座位步的前序答案（可能含被选中的牌 id）也必须抹掉"
    )
    assert masked[1]["pool"][0]["options"], "公开的目标候选照常保留"


def test_the_skill_entry_is_available_through_the_manifest_and_carries_the_switch() -> None:
    """W4-2：可用性只剩清单（骨架候选已删），且技能条目带上 `preactivated` 供界面分流。"""
    session = _session_at_rende_play_phase()

    entry = next(item for item in build_skills(session, 0) if item["skill_id"] == RENDE)

    assert entry["available"] is True
    assert entry["preactivated"] is True, "界面据这个键把入口切到清单驱动（读取方 = app.js）"
    assert not any(
        action.kind == "ActivateSkill" and action.skill_id == RENDE
        for action in session.pending.legal_actions
    ), "已翻预发动：不再以骨架候选表达可用性"


def test_a_foreign_viewer_does_not_get_the_actors_hand_from_the_manifest() -> None:
    """清单里的选牌候选 = **询问者**的手牌 id：换一个查看者就不能原样下发。"""
    session = _session_at_rende_play_phase()
    foreign = (session.human_seat + 1) % session.rule_config.player_count

    payload = pending_payload(session.pending, human_seat=foreign)

    steps = payload["preactivations"][RENDE]
    assert steps, "步骤形状（区域 / 张数 / 顺序）是公开的，仍然下发"
    assert all(not row["options"] for row in steps[0]["pool"]), "选牌候选被抹掉"
    assert all(not row["when"] for row in steps[1]["pool"]), (
        "座位步的 when 可能含被选中的牌 id，也必须抹掉；候选（seat:N）保留"
    )
    assert steps[1]["pool"][0]["options"], "公开的目标候选照常保留"


# ---------------------------------------------------------------------------
# M6 票 23 报障：界【清俭】的询问带了清单，技能条目却没标 `preactivated`
#
# 读方 = `preactivation.js:preactivatedSkill`（`pending.kind === "SKILL_ACTIVATION"`
# ∧ 条目 `preactivated`）。缺这个键 ⇒ 「进入预发动」的浮动按钮不画，提示条退化成
# "点技能【hero.jie_xiahoudun.qingjian】进入预发动"——而被动技按钮按 U1-06 本来就不接
# click（只悬停看描述），这条时机因此没有入口，玩家只能「放弃」。
#
# 不变量（两条一起才不打架）：**清单 ⇔ 开关**——询问带了清单，这一问就必须给出清单入口；
# 没翻开关的技能，引擎就别下发清单（界面退回「将提交：发动【X】」的直提态）。清俭与突袭
# 各钉一条：前者翻了开关、清单两步；后者没翻，清单必须为空。
# ---------------------------------------------------------------------------


JIE_QINGJIAN = "hero.jie_xiahoudun.qingjian"
TUXI = "hero.zhangliao.tuxi"


class _FallThroughPlayer:
    """把整局推到目标询问为止的最小应答：座位 0 手里有【五谷丰登】就先打出去，其余取第一条候选。"""

    def __init__(self) -> None:
        self.played = False

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE and query.actor == 0 and not self.played:
            for action in query.legal_actions:
                if getattr(action, "kind", None) != "UseCard":
                    continue
                if getattr(action.card, "type", None) == "harvest":
                    self.played = True
                    return action
        return query.legal_actions[0]


def _ask_session(state, stop_skill_id: str, *, seats: int):
    """跑到「``stop_skill_id`` 被问」那一刻；返回的 `pending` 就是玩家看到的那一问。"""
    from types import SimpleNamespace

    from support import run_until

    engine = Engine.from_state(state, seed=7)
    run_until(
        engine,
        [_FallThroughPlayer() for _ in range(seats)],
        lambda e: e.pending is not None
        and getattr(e.pending, "skill_id", None) == stop_skill_id,
    )
    assert engine.pending is not None and engine.pending.skill_id == stop_skill_id, (
        f"没走到 {stop_skill_id} 的时机：局面构造漂了"
    )
    return SimpleNamespace(engine=engine, pending=engine.pending)


def _qingjian_ask_session():
    """真局面：座位 1 的界夏侯惇在别人的回合里经【五谷丰登】获得牌 ⇒ 停在【清俭】询问。

    停住的时刻 = 玩家看到的那一问（引擎已 `pending`、还没收到应答），故清单与技能条目
    都从同一次**真产出**读，不用合成载荷。
    """
    from support import SeatSpec, build_state, cards_of_type, deck_excluding

    pack = _context_pack()
    harvest = cards_of_type(pack, "harvest")[0]
    basic = cards_of_type(pack, "slash")[0]
    trick = cards_of_type(pack, "dismantlement")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(harvest,)),
            SeatSpec(hand=(basic, trick), hero="jie_xiahoudun"),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, harvest, basic, trick),
        turn_seat=0,
    )
    return _ask_session(state, JIE_QINGJIAN, seats=4)


def _tuxi_ask_session():
    """真局面：座位 0 的【张辽】摸牌阶段 ⇒ 停在【突袭】的"是否发动"询问（没翻预发动）。"""
    from support import SeatSpec, build_state, cards_of_type, deck_excluding

    pack = _context_pack()
    mine = tuple(cards_of_type(pack, "slash")[:2])
    theirs = tuple(cards_of_type(pack, "dodge")[:2])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=mine, hero="zhangliao"),
            SeatSpec(hand=theirs),
        ],
        deck=deck_excluding(pack, *mine, *theirs),
        turn_seat=0,
    )
    return _ask_session(state, TUXI, seats=2)


def test_the_qingjian_ask_offers_the_preactivation_entry_instead_of_dead_ending() -> None:
    """报障（M6 票 23）：界【清俭】常态下点不进预发动。

    清单本身没丢（两步：选牌 / 选人），丢的是**条目的 `preactivated`**——界面据此找技能
    来画入口，找不到就只剩一句"点技能【…】"的死路。
    """
    session = _qingjian_ask_session()

    payload = pending_payload(session.pending, human_seat=1)

    assert [step["name"] for step in payload["preactivation"]] == ["card", "seat"], (
        "引擎侧两步清单照常下发（这一半今天就是对的，说明缺口不在引擎）"
    )
    entry = next(
        item for item in build_skills(session, 1) if item["skill_id"] == JIE_QINGJIAN
    )
    assert entry["available"] is True, "这一问确实是给它的（入口候选 / 清单都在）"
    assert entry["preactivated"] is True, (
        "界面据这个键把这一问切到清单入口；缺它 ⇒ 被动技按钮不接 click、浮动按钮也不画"
    )


def test_an_unflipped_triggered_ask_carries_no_manifest_so_the_ui_keeps_the_direct_entry() -> None:
    """同一个死路的另一半：没翻预发动的触发技**不该**收到清单。

    【突袭】的首步是座位步（池由 `available` 门保证非空），所以清单渲得出来；但它的声明
    没翻 `preactivated`，界面按开关找技能找不到 ⇒ 浮动按钮不画、被动技按钮不接 click。
    引擎因此不下发清单，界面退回「将提交：发动【突袭】」，后续座位 / 暗手牌逐步问。
    """
    session = _tuxi_ask_session()

    payload = pending_payload(session.pending, human_seat=0)

    assert payload["preactivation"] == [], (
        "没翻预发动 ⇒ 不下发清单；否则界面切到入口面、却找不到能点的技能（死路）"
    )
    entry = next(item for item in build_skills(session, 0) if item["skill_id"] == TUXI)
    assert entry["available"] is True, "骨架候选还在：直提态点得动"
    assert entry["preactivated"] is False, "这条技能本轮不翻开关（直提态 + 逐步问）"



# ---------------------------------------------------------------------------
# W4-3：转化技的**本地入口清单**也要按 app.js 的键下发
#
# 写方 = 引擎的 ``_build_query``（``transform_preactivations``，`exclude` 不进记录流），
# 读方 = ``app.js:preactivationManifest`` → ``pending.preactivations[skill_id]``。
# 两侧各由这里的真产出路径与 ``ui_smoke`` 的合成载荷钉一次（`CODING_STANDARDS.md` §1）。
# ---------------------------------------------------------------------------

WUSHENG = "hero.guanyu.wusheng"
JIJIU = "hero.huatuo.jijiu"


def _session_at_wusheng_play_phase() -> Session:
    """真会话：人类座位 = 关羽，驱动到"出牌阶段且【武圣】有转化入口清单"那一刻。"""
    session = Session(
        seed=1,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        heroes=("guanyu", "zhouyu"),
        human_seat=0,
    )
    for _ in range(200):
        pending = session.pending
        if pending is None:
            raise AssertionError("会话提前结束，没走到【武圣】的出牌阶段")
        if pending.kind == "PLAY_PHASE" and WUSHENG in pending.transform_preactivations:
            return session
        session.submit_answer(fallback_action(pending))
    raise AssertionError("200 次应答内没走到【武圣】的出牌阶段清单")


def test_the_pending_payload_forwards_the_transform_preactivation_manifest() -> None:
    """转化技的入口清单：来源步（红牌）+ 目标步（seat:N），按 app.js 的键下发。"""
    from sgs.data import color_of_suit, Color

    session = _session_at_wusheng_play_phase()
    state = session.engine.state
    player = state.player(session.human_seat)
    red_sources = {
        str(card_id)
        for card_id in (*player.hand, *player.equip)
        if color_of_suit(state.card(card_id).suit) is Color.RED
    }

    payload = pending_payload(session)

    assert payload is not None
    steps = payload["preactivations"][WUSHENG]
    assert [step["name"] for step in steps] == ["card", "seat"]
    assert [step["order"] for step in steps] == [0, 1]
    assert steps[0]["min"] == steps[0]["max"] == 1, "一张红牌"
    # ``zones`` 列的是**此刻这些来源所在的区**（清单从候选派生）；装备区的红牌同样会成为
    # 来源——那条由 ``tests/test_hero_transform.py`` 的国色 / 龙胆用例钉住。
    assert steps[0]["zones"] == ["hand"]
    assert set(steps[0]["pool"][0]["options"]) == red_sources, (
        f"来源候选 = 此刻的红牌（手牌 / 装备）：{steps[0]['pool'][0]['options']}"
    )
    assert steps[0]["pool"][0]["when"] == []
    assert steps[1]["pool"][0]["options"], "目标候选（seat:N）也下发了"


def test_the_pending_payload_forwards_a_multi_target_transform_manifest() -> None:
    """W7-01b 跨线契约：目标步 ``1..max``、逐来源组全部目标、``wording`` 都**原样转发**。

    写方 = ``conversion_preactivations``（本测试直接给一份与它同形的 ``Step``；多目标候选的
    生成归 W7-02），读方 = ``app.js`` 的清单渲染 + 座位多选。接入层不重算池、不改键。
    """
    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=tuple(range(len(pack.deck.cards))),
        turn_seat=0,
    )
    source = cards_of_type(pack, "dodge")[0]
    steps = (
        Step(
            name="card",
            zones=(Zone.HAND,),
            min=1,
            max=1,
            pool=(StepPool(when=(), options=(str(source),)),),
            order=0,
        ),
        Step(
            name="seat",
            min=1,
            max=3,
            pool=(
                StepPool(
                    when=(str(source),),
                    options=("seat:2", "seat:1", "seat:3"),
                ),
            ),
            order=1,
            wording="选择【杀】的目标",
        ),
    )
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段：使用一张牌，或结束出牌阶段。",
        legal_actions=(),
        view=project(state, 0),
        transform_preactivations={"hero.zhaoyun.longdan": steps},
    )

    payload = pending_payload(query, human_seat=0)

    assert payload is not None
    forwarded = payload["preactivations"]["hero.zhaoyun.longdan"]
    assert forwarded == [step.model_dump(mode="json") for step in steps], (
        "接入层原样转发：不重算池、不改键"
    )
    target = forwarded[1]
    assert (target["min"], target["max"]) == (1, 3), "目标步 = 1..max"
    assert target["pool"] == [
        {"when": [str(source)], "options": ["seat:2", "seat:1", "seat:3"]}
    ], "逐来源组的全部目标（首项 = 候选排序的自然首条，借刀窗口里就是 Bn）"
    assert target["wording"] == "选择【杀】的目标", "Step.wording 原样下发"


def test_the_source_groups_are_masked_for_a_foreign_viewer() -> None:
    """票 10 的不泄露面：``Step.groups`` 里全是**询问者的手牌 id**，别人拿到时整格抹掉。

    写方 = ``_manifest_steps``（来源步的合法来源组合），读方 = 前端置灰判据。它与
    ``pool[*].options`` 是**同一条泄露面**（W4-1 的 :func:`_mask_foreign_preactivations`）：
    查看者不是询问者 ⇒ 两份都不能留；询问者自己那份原样带出。座位 / 选项步兜底也抹（组合
    只该出现在选牌步上，但多留一条分支就多一条泄露面）。
    """
    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec(), SeatSpec(), SeatSpec()],
        deck=tuple(range(len(pack.deck.cards))),
        turn_seat=0,
    )
    left, right = cards_of_type(pack, "dodge")[:2]
    steps = (
        Step(
            name="card",
            zones=(Zone.HAND,),
            min=2,
            max=2,
            pool=(
                StepPool(
                    when=(),
                    options=(str(left), str(right)),
                    # 票 12：源牌级置灰的 id 也是询问者的手牌 ⇒ 与 options 同一条泄露面。
                    disabled=(str(right),),
                ),
            ),
            order=0,
            groups=((str(left), str(right)),),
        ),
        Step(
            name="seat",
            min=1,
            max=1,
            pool=(StepPool(when=(str(left),), options=("seat:1",)),),
            order=1,
            groups=((str(left),),),
        ),
    )
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段：使用一张牌，或结束出牌阶段。",
        legal_actions=(),
        view=project(state, 0),
        transform_preactivations={"hero.yuanshao_mobile.luanji": steps},
    )

    own = pending_payload(query, human_seat=0)
    own_steps = own["preactivations"]["hero.yuanshao_mobile.luanji"]
    assert own_steps[0]["groups"] == [[str(left), str(right)]], (
        "询问者自己那份原样带出（界面据此把不同花色的牌置灰）"
    )
    assert own_steps[0]["pool"][0]["disabled"] == [str(right)], (
        "票 12 的源牌级置灰原样带出（询问者自己的手牌，可以露）"
    )

    foreign = pending_payload(query, human_seat=None)
    masked_card, masked_seat = foreign["preactivations"]["hero.yuanshao_mobile.luanji"]
    assert masked_card["pool"][0]["options"] == [], "候选照旧清空（来源牌 id 不能露）"
    assert masked_card["pool"][0].get("disabled") == [], (
        "票 12：置灰的源牌 id 同样是询问者的手牌 ⇒ 一并清空"
    )
    assert "groups" not in masked_card, (
        f"来源组合也不能露：{masked_card.get('groups')}"
    )
    assert masked_seat["pool"][0]["when"] == [], "座位步的前序答案（牌 id）照旧清空"
    assert "groups" not in masked_seat, "座位 / 选项支路兜底也抹（组合只该在选牌步上）"


def test_the_pending_payload_forwards_a_variable_count_source_step() -> None:
    """票 05 跨线契约：来源步的张数区间 ``1..2`` 与按张数分组的 ``groups`` 原样下发。

    写方 = ``_manifest_steps``（候选里同时有 1 张与 2 张来源组——票 08【龙魂】的形状），
    读方 = ``preactivation.js`` 的来源步上下限（``Step.min`` / ``Step.max``）+ 合法组合
    （``Step.groups``，界面不自己判"选几张"）。接入层不重算张数、不改键。
    """
    from sgs.effects import TargetCount, TargetRule
    from sgs.skills.heroes import _manifest_steps

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec()],
        deck=tuple(range(len(pack.deck.cards))),
        turn_seat=0,
    )
    first, second, third = cards_of_type(pack, "dodge")[:3]
    # 每张都能单用；只有 first/second 能配成一对（第三张配不出同花色对）。
    per_source = {
        (first,): [(1,)],
        (second,): [(1,)],
        (third,): [(1,)],
        (first, second): [(1,)],
    }
    steps = _manifest_steps(
        per_source,
        {first: Zone.HAND, second: Zone.HAND, third: Zone.HAND},
        # 目标由牌本身决定（全体存活）⇒ 每一组来源都判"没有可问目标"。
        {sources: {TargetRule(count=TargetCount.ALL_ALIVE)} for sources in per_source},
    )
    assert steps is not None and len(steps) == 1, "目标由牌本身决定 ⇒ 只有来源步"
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段：使用一张牌，或结束出牌阶段。",
        legal_actions=(),
        view=project(state, 0),
        transform_preactivations={"hero.shen_zhaoyun.longhun": steps},
    )

    payload = pending_payload(query, human_seat=0)

    assert payload is not None
    forwarded = payload["preactivations"]["hero.shen_zhaoyun.longhun"]
    assert forwarded == [step.model_dump(mode="json") for step in steps], (
        "接入层原样转发：不重算张数 / 组合、不改键"
    )
    source = forwarded[0]
    assert (source["min"], source["max"]) == (1, 2), "来源步的张数区间 = 1..2"
    assert set(source["pool"][0]["options"]) == {str(first), str(second), str(third)}
    assert source["groups"] == [
        [str(first)],
        [str(second)],
        [str(third)],
        [str(first), str(second)],
    ], "合法组合按张数分组、原样下发（界面只读它，不自己判张数）"


# ---------------------------------------------------------------------------
# W7-02：方天 × 转化【杀】的接入层面（清单 1..3 原样转发 / 借刀窗口的候选索引）
# ---------------------------------------------------------------------------


def _halberd_wusheng_play_state():
    """4 人局：关羽手里只剩一张红牌、已装方天（自然局：方天自己也是红色来源）。"""
    pack = _context_pack()
    halberd = cards_of_type(pack, "halberd")[0]
    red = next(
        card_id
        for card_id in cards_of_type(pack, "dodge")
        if pack.deck.cards[card_id].suit in (Suit.HEART, Suit.DIAMOND)
    )
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(red,), equip=(halberd,), hero="guanyu"),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {red, halberd}
        ),
        turn_seat=0,
    )
    return state, red, halberd


def test_the_pending_payload_forwards_a_halberd_transformed_slash_manifest() -> None:
    """W7-02 跨线契约：出牌阶段转化【杀】的清单（方天 ⇒ 目标步 1..3）原样转发。

    写方 = 引擎同形的构造（``legal_actions_for`` → ``transform_candidates`` →
    ``conversion_preactivations``；多目标候选来自 W7-02 的 ``virtual_card_use``），
    读方 = ``app.js`` 的清单多选（W7-01b）。接入层不重算池、不改键。
    """
    from sgs.effects import legal_actions_for
    from sgs.skills import (
        conversion_preactivations,
        is_transformed_action,
        transform_candidates,
    )
    from sgs.state import QueryKind as _QueryKind

    state, red, halberd = _halberd_wusheng_play_state()
    candidates = legal_actions_for(state, 0, _QueryKind.PLAY_PHASE, answers_seq=1)
    internal = transform_candidates(_QueryKind.PLAY_PHASE, candidates)
    manifests = conversion_preactivations(state, 0, internal)
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段：使用一张牌，或结束出牌阶段。",
        legal_actions=tuple(
            action for action in candidates if not is_transformed_action(action)
        ),
        view=project(state, 0),
        transform_preactivations=manifests,
        transform_actions=internal,
    )

    payload = pending_payload(query, human_seat=0)

    assert payload is not None
    steps = payload["preactivations"]["hero.guanyu.wusheng"]
    assert [step["name"] for step in steps] == ["card", "seat"]
    target = steps[1]
    assert (target["min"], target["max"]) == (1, 3), "目标步 = 1..3"
    # W7-03 / D4：逐来源一行，且行上带该来源的**上限**（`options` 两行相同，说不出上限）。
    assert target["pool"] == [
        {"when": [str(halberd)], "options": ["seat:1", "seat:2", "seat:3"], "max": 1},
        {"when": [str(red)], "options": ["seat:1", "seat:2", "seat:3"], "max": 3},
    ], "目标池按来源 / 候选顺序原样下发，每行带逐来源上限"
    assert set(steps[0]["pool"][0]["options"]) == {str(red), str(halberd)}, (
        "来源步两条：手牌的最后一张红牌 + 装备区的方天"
    )


def test_the_candidate_index_for_a_halberd_transformed_borrow_window_keeps_bn_in_every_combo() -> None:
    """W7-02：借刀窗口的**转化【杀】**候选索引 = 1..3 目标，且 combo 恒含 Bn。

    与 W7-01 的真【杀】用例同形，只是候选来自``virtual_card_use``（龙胆：【闪】当【杀】）。
    """
    from sgs.effects import legal_actions_for
    from sgs.skills import transformed_card
    from sgs.state import QueryKind as _QueryKind
    from sgs.state import RespondContext, RespondMode

    pack = _context_pack()
    borrowed = cards_of_type(pack, "borrowed_sword")[0]
    dodge = cards_of_type(pack, "dodge")[0]
    halberd = cards_of_type(pack, "halberd")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(dodge,), equip=(halberd,), hero="zhaoyun"),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {borrowed, dodge, halberd}
        ),
        turn_seat=0,
    )
    query = RespondQuery(
        seq=1,
        actor=1,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="【借刀杀人】：对 0 号位使用【杀】，或交出武器。",
        legal_actions=legal_actions_for(
            state,
            1,
            _QueryKind.RESPOND,
            answers_seq=1,
            payload=RespondContext(
                cause=WindowCause.BORROWED_SWORD,
                required="slash",
                mode=RespondMode.USE,
                use_targets=(0,),
            ),
        ),
        view=project(state, 1),
        cause=WindowCause.BORROWED_SWORD,
        required="slash",
        target=1,
    )
    virtual_id = str(transformed_card(state, (dodge,), "slash").card_id)

    entry = candidate_index(query)[virtual_id]

    assert entry["min_targets"] == 1
    assert entry["max_targets"] == 3, "方天在最后一张手牌时放宽到 3"
    assert all(0 in combo for combo in entry["combos"]), "每一组组合都含 Bn"
    assert {len(combo) for combo in entry["combos"]} == {1, 2, 3}
    assert entry["pool"] == [0, 2, 3], "完整 check_targets 池（含额外目标）"
    assert entry["card"]["virtual_sources"] == [dodge], "键仍是那张虚拟【杀】（负 id）"


def test_the_pending_payload_forwards_the_card_preactivation_manifest() -> None:
    """W5-02b 跨线契约：借刀的**两步清单**由 ``pending_payload`` 显式下发。

    写方 = 引擎的 ``_build_query``（``card_preactivations``，`exclude` 不进记录流），
    读方 = ``app.js`` 的手牌入口（点借刀 ⇒ 按这张表进入两步清单）。键 = ``card.type``
    （``borrowed_sword``，不是中文名），接入层**原样转发**、不另算一遍池。
    """
    pack = _context_pack()
    borrowed = cards_of_type(pack, "borrowed_sword")[0]
    weapon = cards_of_type(pack, "double_sword")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(equip=(weapon,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {borrowed, weapon}
        ),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer() for _ in range(4)],
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE",
    )

    payload = pending_payload(engine.pending, human_seat=0)

    assert payload is not None
    assert set(payload["card_preactivations"]) == {"borrowed_sword"}, (
        f"键 = 卡牌类型 id（两张借刀同型）：{set(payload['card_preactivations'])}"
    )
    steps = payload["card_preactivations"]["borrowed_sword"]
    assert [step["name"] for step in steps] == ["seat", "seat"]
    assert [step["order"] for step in steps] == [0, 1]
    assert [step["min"] for step in steps] == [1, 1]
    assert steps[0]["wording"] == "选择持刀者（装备区有武器、且有合法【杀】目标）"
    assert steps[1]["wording"] == "选择【杀】的目标（由你指定）"
    assert steps[0]["pool"] == [{"when": [], "options": ["seat:1"]}]
    assert steps[1]["pool"] == [
        {"when": ["seat:1"], "options": ["seat:0", "seat:2", "seat:3"]}
    ], "Bn 子池按 when='seat:A' 分列"
    assert steps == [
        step.model_dump(mode="json")
        for step in engine.pending.card_preactivations["borrowed_sword"]
    ], "接入层原样转发，不重算池"
    assert not any(
        action.get("kind") == "UseCard"
        and (action.get("card") or {}).get("type") == "borrowed_sword"
        for action in payload["legal_actions"]
    ), "裸借刀候选不在下发候选里（入口 = card_preactivations）"


def test_the_borrowed_sword_prompt_names_bn_even_when_only_a_transform_can_use_it():
    """W5-02b：持刀者只有转化【杀】时，投影的提示行仍写出使用者指定的 Bn。

    真会话（与 ``pending_payload`` 同一条写入面）：座 0 按清单指定 [A=1, Bn=2]；
    座 1 = 赵云、装备武器、手里只有一张【闪】（转化候选已从 ``legal_actions`` 收回）。
    提示行必须从结算帧的 ``designations`` 读 Bn，不能只从候选的 ``targets`` 猜——否则
    这条只可能由【龙胆】提供 a 的窗口会退化成"对合法目标"。
    """
    pack = _context_pack()
    borrowed = cards_of_type(pack, "borrowed_sword")[0]
    weapon = cards_of_type(pack, "crossbow")[0]
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(dodge,), equip=(weapon,), hero="zhaoyun"),
            SeatSpec(),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {borrowed, weapon, dodge}
        ),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    players = [PassPlayer() for _ in range(3)]
    run_queries(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == "PLAY_PHASE",
    )
    play = engine.pending
    designation = next(
        action for action in play.designation_actions if action.designations == (2,)
    )
    engine.submit(designation)
    run_queries(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == "RESPOND"
        and running.pending.cause is WindowCause.BORROWED_SWORD,
    )

    window = engine.pending
    assert window is not None and window.actor == 1
    assert not any(
        getattr(action, "targets", None) for action in window.legal_actions
    ), "前提：这是一个没有真牌 a 的窗口（转化候选不在暴露面）"
    context = query_context(engine, window)
    assert context is not None
    assert context["requirement"] == "对 2 号位使用【杀】，或交出武器", (
        context["requirement"]
    )


def test_a_bystander_gets_the_borrowed_designation_in_the_timing_payload() -> None:
    """票 12：**别人**的借刀，网页载荷里 action 被裁掉，A→B 的数据仍在 timing 上。

    写方 = 引擎（``UseCard.designations`` 的附带指定）。投影对非本人应答只留
    ``{kind, answers_seq}``（spec D13），附带指定因此读不到；装饰
    ``decorate_records_designations`` 扫**未裁剪**的引擎记录，把它贴到
    ``USE_DESIGNATE_TARGET`` 的网页载荷上——旁观者（这里 = 被指定的 Bn）也能拿到。
    读方 = 前端 ``effects.js`` 的 A→B 虚线。

    真会话（不是合成 view）：座 0 用借刀（A=1、Bn=2），座 1 持刀出【杀】；观看者是座 2。
    驱动停在**嵌套【杀】的指定目标时机**落记录之后（`stop_when`），此时两条时机都已在流里。
    """
    from sgs_web.serve import GameRegistry

    class _Borrower:
        """使用者（座位 0）：出牌阶段按清单指定 [A=1, Bn=2]，其余一律放弃。"""

        def __init__(self) -> None:
            self.answers_seq: int | None = None

        def respond(self, query):  # noqa: ANN001 - Participant 协议
            if query.kind == QueryKind.PLAY_PHASE:
                designation = next(
                    (
                        action
                        for action in getattr(query, "designation_actions", ())
                        if action.designations == (2,)
                    ),
                    None,
                )
                if designation is not None:
                    self.answers_seq = query.seq
                    return designation
                return next(
                    action for action in query.legal_actions if isinstance(action, EndPhase)
                )
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]

    class _HolderUsesSlash:
        """持刀者（座位 1）：借刀窗口里对 Bn=2 出【杀】，其余一律放弃。"""

        def respond(self, query):  # noqa: ANN001 - Participant 协议
            if getattr(query, "cause", None) is WindowCause.BORROWED_SWORD:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.targets == (2,):
                        return action
            if query.kind == QueryKind.PLAY_PHASE:
                return next(
                    action for action in query.legal_actions if isinstance(action, EndPhase)
                )
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]

    pack = _context_pack()
    borrowed = cards_of_type(pack, "borrowed_sword")[0]
    weapon = cards_of_type(pack, "double_sword")[0]
    slash = cards_of_type(pack, "slash")[0]
    used = {borrowed, weapon, slash}
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(borrowed,)),
            SeatSpec(hand=(slash,), equip=(weapon,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=tuple(
            card_id for card_id in range(len(pack.deck.cards)) if card_id not in used
        ),
        turn_seat=0,
        rule_config=RuleConfig(first_seat=0),
    )
    session = Session(
        seed=1,
        player_count=4,
        ai="random",
        human_seat=2,  # 旁观者：既不是使用者，也不是持刀者
        timeout_seconds=None,
        pack=pack,
    )
    session.engine = Engine.from_state(state, seed=1)
    borrower = _Borrower()
    session.participants = (
        borrower,
        _HolderUsesSlash(),
        PassPlayer(),
        PassPlayer(),
    )

    def designate_timings():  # noqa: ANN202 - 测试内小工具
        return [
            record
            for record in session.engine.records
            if record.kind == "timing" and record.timing is Timing.USE_DESIGNATE_TARGET
        ]

    session.engine.run(
        session.participants, stop_when=lambda: len(designate_timings()) >= 2
    )
    assert [record.targets for record in designate_timings()] == [(1,), (2,)], (
        "前置：借刀指定持刀者 1、嵌套【杀】指定 Bn 2（两条时机都已落记录）"
    )
    assert borrower.answers_seq is not None

    body = GameRegistry(runs_dir="/tmp/unused").view(session, after=-1, logs_after=0)
    designate_payloads = [
        record
        for record in body["records"]
        if record.get("kind") == "timing"
        and record.get("timing") == "USE_DESIGNATE_TARGET"
    ]
    assert [record["targets"] for record in designate_payloads] == [[1], [2]], (
        "借刀指定持刀者 1；嵌套【杀】指定 Bn 2"
    )
    assert [record.get("designations") for record in designate_payloads] == [[2], []], (
        "附带指定跟着**使用**的那条时机走；嵌套那一刀不继承上一条"
    )

    # 前提：使用者的应答对旁观者被裁成壳——附带指定在网页载荷的 action 上读不到，
    # 所以上面那两份数据只能由装饰补出（否则这条测试证明不了"读取方走真实产出路径"）。
    answer = next(
        record
        for record in body["records"]
        if record.get("kind") == "action"
        and (record.get("action") or {}).get("answers_seq") == borrower.answers_seq
    )
    assert answer["action"] == {
        "kind": "UseCard",
        "answers_seq": borrower.answers_seq,
    }, f"别人的 UseCard 只留壳：{answer['action']}"


def test_the_luanwu_window_prompt_says_use_a_nearest_slash_or_lose_one_hp() -> None:
    """lin-batch2 票 03：贾诩移动版【乱武】的窗口提示条 = 牌面逐字。

    `WindowCause.LUANWU` 在投影里只有一处落点（``_need_text`` 的 ``RESPOND`` 分支）：
    选项 1 = 窗口里的「使用【杀】」候选，选项 2 = ``Pass``（按钮文案「失去1点体力」由
    ``pending.js:alternativeLabel`` 的另一个分支给，`ui_smoke.mjs` ㉿LW1/㉿LW2 验读取方）。
    这一条读**界面真正拿到的那份** ``context.requirement``，不另抄一份文案。
    """
    from sgs.state import Pass

    pack = _context_pack()
    slash = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(slash,)), SeatSpec(), SeatSpec()],
        deck=tuple(
            card_id for card_id in range(len(pack.deck.cards)) if card_id != slash
        ),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    query = RespondQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="对距离最近的另一名角色使用【杀】，或失去1点体力",
        legal_actions=(Pass(answers_seq=1),),
        view=project(state, 0),
        cause=WindowCause.LUANWU,
        required="slash",
        target=0,
    )

    context = query_context(engine, query)

    assert context is not None
    assert context["requirement"] == "对距离最近的另一名角色使用【杀】，或失去1点体力", (
        context["requirement"]
    )


def test_the_pending_payload_forwards_the_jijiu_manifest_in_the_peach_window() -> None:
    """求桃窗口：**急救**的清单 = 红色牌，**无目标步**（濒死者由窗口固定）。

    W4-fix-3 起同一条真会话还钉**收口后的候选面**（写方 = 引擎的 ``_build_query``）：
    只有真【桃】的使用 + 放弃；转化【桃】只经【急救】的技能入口，故 ``virtual_index`` 是
    **空的**（候选里没有虚拟牌），选项也不再出现"使用【桃】→ 座位 1"两条。
    """
    from sgs.data import Color, color_of_suit
    from sgs.state import QueryKind, UseCard

    pack = _context_pack()
    slash = cards_of_type(pack, "slash")[0]
    red_dodge = next(
        card_id
        for card_id in cards_of_type(pack, "dodge")
        if color_of_suit(pack.deck.cards[card_id].suit) is Color.RED
    )
    red_peach = next(
        card_id
        for card_id in cards_of_type(pack, "peach")
        if color_of_suit(pack.deck.cards[card_id].suit) is Color.RED
    )
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(slash,)),
            SeatSpec(hp=1),
            SeatSpec(hand=(red_peach, red_dodge), hero="huatuo"),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in (slash, red_dodge, red_peach)
        ),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)

    def respond(query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == slash:
                    return action
            for action in query.legal_actions:
                if action.kind == "EndPhase":
                    return action
        for action in query.legal_actions:
            if action.kind == "Pass":
                return action
        return query.legal_actions[0]

    query = None
    for _ in range(3000):
        if engine.pending is None:
            engine._step()
            if engine.finished:
                break
            continue
        if engine.pending.kind == QueryKind.PEACH and engine.pending.actor == 2:
            query = engine.pending
            break
        engine.submit(respond(engine.pending))
    assert query is not None, "没走到座位 2（回合外的华佗）的求桃询问"

    payload = pending_payload(query, human_seat=2)

    assert payload is not None
    steps = payload["preactivations"][JIJIU]
    assert [step["name"] for step in steps] == ["card"], "无目标步：濒死者由窗口固定"
    assert steps[0]["pool"][0]["options"] == [str(red_peach), str(red_dodge)], (
        "急救的来源 = 两张红色牌（真【桃】也可以当来源）"
    )
    assert steps[0]["zones"] == ["hand"]

    # 候选面：真【桃】一条 + 放弃；没有虚拟牌 ⇒ ``virtual_index`` 空。
    legal = payload["legal_actions"]
    assert [action["kind"] for action in legal] == ["UseCard", "Pass"], legal
    assert legal[0]["card"]["card_id"] == red_peach
    assert legal[0]["card"]["type"] == "peach"
    assert legal[0]["targets"] == [1], "目标是濒死者"
    assert payload["virtual_index"] == {}, "求桃窗口没有转化候选 ⇒ 来源索引为空（别读它）"
    labels = [
        (action["card"]["name"], tuple(action["targets"]))
        for action in legal
        if action.get("card")
    ]
    assert labels == [("桃", (1,))], f"选项不再重复：{labels}"

    # 【急救】的入口文案：技能名 + "当【桃】"，与手牌真【桃】在界面上分得开。
    context = query_context(engine, query)
    assert context is not None
    hints = [hint for hint in context["skill_hints"] if hint["skill_id"] == JIJIU]
    assert [hint["name"] for hint in hints] == ["急救"]
    assert "当【桃】" in hints[0]["requirement"]
    assert "急救" not in labels[0][0], "手牌真【桃】的选项文案里没有急救"


# ---------------------------------------------------------------------------
# W4-fix-4：【闪电】命中打死被判定者之后，浏览器下一帧拿到的效果区必须是空的
# ---------------------------------------------------------------------------


def _lethal_lightning_session() -> Session:
    """真会话：座位 1 判定区一张【闪电】、牌堆第三张是一张 ♠2~9，3 点雷电恰好打死 3 血的他。

    4 人身份局（模式由座位数派生）：先手是主公（座位 0，也是人类座位），被判定者是**反贼**
    —— 死他一个不终局，回合照常轮转（"非主公在自己回合内阵亡 ⇒ 剩余阶段整体跳过"那一支）。

    推进到**被判定者阵亡之后**人类座位的第一问（此刻浏览器会收到下一份响应体）：

    - 各家一律 :class:`PassPlayer`（出牌阶段结束、其余放弃）：濒死求桃**不许**旁人真去救，
      否则"被判定者阵亡"这个前提不成立；
    - 引擎换成人为局面（随机建局走不到这个形状），但会话壳、``GameRegistry.view`` 与
      ``visible_record`` 这条**下发链路**一字不换（同 :func:`_yiji_real_session` 的手法）。
    """
    pack = _context_pack()
    lightning = cards_of_type(pack, "lightning")[0]
    spade = next(
        index
        for index, card in enumerate(pack.deck.cards)
        if index != lightning and card.suit is Suit.SPADE and 2 <= card.rank <= 9
    )
    others = [index for index in range(len(pack.deck.cards)) if index not in (lightning, spade)]
    # 先手是主公（座位 0，人类）⇒ 它在判定前先摸两张，判定牌必须排在**第三张**。
    deck = tuple(others[:2]) + (spade,) + tuple(others[2:])
    rule_config = validate_rule_config({"player_count": 4})
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, identity=Identity.LORD),
            SeatSpec(hp=3, judge=(lightning,), identity=Identity.REBEL),
            SeatSpec(hp=4, identity=Identity.LOYALIST),
            SeatSpec(hp=4, identity=Identity.RENEGADE),
        ],
        deck=deck,
        phase=Phase.PREPARE,
        rule_config=rule_config,
    )
    session = Session(
        pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=4, human_seat=0
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(PassPlayer() for _ in range(4))
    run_queries(session.engine, session.participants, _after_the_lethal_judgment)
    return session


def _after_the_lethal_judgment(engine: Engine) -> bool:
    """停止条件：被判定者已经阵亡，且引擎停在了人类座位（0）的出牌阶段。"""
    pending = engine.pending
    return (
        not engine.state.player(1).alive
        and pending is not None
        and pending.kind == "PLAY_PHASE"
        and int(pending.actor) == 0
    )


def test_a_real_session_clears_the_effect_area_after_a_lethal_lightning_judgment() -> None:
    """W4-fix-4 的复现（接入层那一半）：命中把人打死时，下发的记录流里也要有"离开处理区"。

    手动验收：**【闪电】判定命中后，这张牌一直留在效果区**。根因在引擎（见
    ``tests/test_judgment.py`` 的
    ``test_lightning_hit_that_kills_the_judged_seat_still_clears_the_processing_zone``），
    但报障看得见的那一层是**下发的响应体**：效果区在等新快照到达时按 ``card_move`` 逐事件
    派生（``app.js::applyEffectDelta``），牌卡住 = 那条 delta 在记录流里根本没出现 / 快照里
    还带着它。故这里钉的是 ``GameRegistry.view`` 这份**浏览器实际收下的 dict**：

    - 快照 ``processing`` 里没有这张【闪电】；
    - 记录流里有一条 ``processing → discard``（``reason = USE``）的 ``card_move``，且它排在
      当前挂起的那条询问**之前** —— 浏览器收到这一批时就会把效果区那张牌拿掉（下一帧清空）。

    修之前这条与引擎用例同时红（快照里还带着那张牌），修之后同时绿：一条复现钉两头。
    """
    from sgs_web.serve import GameRegistry

    session = _lethal_lightning_session()
    lightning = cards_of_type(_context_pack(), "lightning")[0]
    query = session.pending
    assert query is not None and query.kind == "PLAY_PHASE", "停在被判定者阵亡之后的下一问"
    assert int(query.actor) == int(session.human_seat), "停的是人类座位自己的下一问"
    assert not session.engine.state.player(1).alive, "前置：被判定者被这 3 点雷电打死"

    body = GameRegistry(runs_dir="/tmp/unused").view(session, after=-1, logs_after=0)

    processing = [card["card_id"] for card in body["snapshot"]["processing"]]
    assert lightning not in processing, "命中生效后处理区（= 效果区）不得再留着它"

    moves = [
        record
        for record in body["records"]
        if record["kind"] == "delta"
        and record["delta_type"] == "card_move"
        and any(card["card_id"] == lightning for card in record["cards"])
    ]
    assert moves, "下发的记录流里一条【闪电】的 card_move 都没有（接线断了）"
    leaving = [record for record in moves if record["from_zone"]["zone"] == "processing"]
    assert leaving, "没有「离开处理区」的 delta，效果区只能一直挂着它"
    assert leaving[-1]["to_zone"]["zone"] == "discard", leaving[-1]["to_zone"]
    assert leaving[-1]["reason"] == "USE", "命中后的去向与既有约定一致（reason = USE）"
    assert leaving[-1]["seq"] < query.seq, "这条 delta 必须在本批（停在下一问之前）里送达"


# ---------------------------------------------------------------------------
# U1-04 展示契约：座位状态字段（chained / wine_active）
# ---------------------------------------------------------------------------


def test_the_public_seat_exposes_chained_and_wine_defaults() -> None:
    """U1 先下发默认值：新局所有人 ``chained=False`` / ``wine_active=False``。"""
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=5)
    snapshot = visible_snapshot(session)

    assert snapshot["players"], "快照必须有座位"
    for player in snapshot["players"]:
        assert player["chained"] is False, f"座位 {player['seat']} 的横置默认未下发"
        assert player["wine_active"] is False, f"座位 {player['seat']} 的酒状态默认未下发"


def test_the_public_seat_carries_armor_and_the_payload_shape_pins_it() -> None:
    """W7 的第二条体力轴：护甲值随投影 / 网页载荷下发（座位卡要画护甲段）。

    投影里 ``armor`` 与 ``chained`` / ``wine_active`` 同档（公开事实、网页载荷由
    ``seat_display`` 补下）。座位卡的护甲段读的就是 ``player.armor``：0 时一段都不画
    （DOM 与旧版逐字节同形），故这里同时钉住"默认值照发"与"真值走完整下发路径"。

    ``seed``（yijiang-2014-round2 票 01 / W3）：换池会重排默认将池 ⇒ 原 ``61`` 这一局抽到
    **界沮授移动版**（【矢北】开局发 3 点护甲，挨了一刀之后是 2）⇒ "全员默认 0"这条判据
    不再成立。判据不动、换种子（spec §7 的既有处置）：``1`` 这一局没有任何获得护甲的开局
    效果，全员缺省 0。

    被换掉的覆盖由 ``tests/test_armor.py::test_the_simple_narrative_writes_armor_changes_in_chinese``
    接手（真会话跑到【矢北】的护甲吸收，断言简易叙事的中文行；`CODING_STANDARDS.md` §5
    "重选种 = 放弃一条覆盖"）。
    """
    session = Session(seed=1, ai="random", timeout_seconds=None, player_count=5)
    snapshot = visible_snapshot(session)
    assert snapshot["players"], "快照必须有座位"
    for player in snapshot["players"]:
        assert player["armor"] == 0, f"座位 {player['seat']} 的护甲默认未下发"

    target = session.engine.state.players[1]
    target.armor = 3
    snapshot = visible_snapshot(session)
    payload = next(p for p in snapshot["players"] if p["seat"] == target.seat)
    assert payload["armor"] == 3, "护甲是真状态：完整下发路径读得到"
    assert project(session.engine.state, session.human_seat).players[1].armor == 3
    assert "armor" in PlayerPublic.model_fields


def test_the_public_seat_reads_chained_and_wine_from_engine_state() -> None:
    """字段是真状态：引擎状态置真时投影读得到（M5 接状态时只写状态，不改投影）。"""
    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(10)),
    )
    state.players[0].chained = True
    state.players[1].wine_active = True

    view = project(state, 0)

    assert view.players[0].chained is True and view.players[0].wine_active is False
    assert view.players[1].wine_active is True and view.players[1].chained is False
    assert "chained" in PlayerPublic.model_fields
    assert "wine_active" in PlayerPublic.model_fields


# ---------------------------------------------------------------------------
# lei 票 05：被废除的区域（封印）随投影下发，座位卡据此画红色禁止角标
# ---------------------------------------------------------------------------


def test_the_public_seat_exposes_empty_sealed_zones_by_default() -> None:
    """新局每个座位都带 ``sealed_zones`` 空列表：键恒在，界面据此"不画角标"。"""
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=5)
    snapshot = visible_snapshot(session)

    assert "sealed_zones" in PlayerPublic.model_fields, (
        "封印是公开事实，必须进 PlayerPublic；否则网页就只能另拿一份真源"
    )
    assert snapshot["players"], "快照必须有座位"
    for player in snapshot["players"]:
        assert player["sealed_zones"] == [], (
            f"座位 {player['seat']} 的封印默认不是空：{player}"
        )


def test_the_web_snapshot_delivers_sealed_slots_through_the_real_write_entry() -> None:
    """封印前后两侧：``Engine.abolish_slots`` 写入 ⇒ 投影下发 **7 个槽 id**（票 03）。

    票面二选一取**不发 delta**（理由在票的 ``## Answer``）：投影每次从状态重算，记录流
    一字不改；那条纪律的机械面就在本用例末尾——字段只在网页载荷里，不进记录流的序列化。
    """
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(10)),
    )
    engine = Engine.from_state(state, seed=1)
    # 废除区域在**帧内**才允许（弃牌移动要挂帧；本用例两个区都是空的，帧只为满足入口契约）。
    engine.stack.push(Frame(kind=FrameKind.RESOLVE))
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    before = visible_snapshot(session)
    assert before["players"][0]["sealed_zones"] == [], "封印前：空"
    assert before["players"][1]["sealed_zones"] == [], "封印前：空（另一侧）"

    seven = ["judge_1", "judge_2", "judge_3", "weapon", "armor",
             "horse_offense", "horse_defense"]
    assert engine.abolish_slots(None, 0, tuple(seven)) is None

    after = visible_snapshot(session)
    assert after["players"][0]["sealed_zones"] == seven, (
        "封印后：7 个槽 id（判定 3 + 装备 4），不是 judge / equip 两个整区名"
    )
    assert after["players"][1]["sealed_zones"] == [], "封印只属于被点名的座位"
    # 公开事实：**别人**的视角也带它（不是"只有本人知道"的隐藏信息）。
    assert project(engine.state, 1).players[0].sealed_zones == tuple(seven)

    # 投影从状态现算：恢复一个槽 ⇒ 下一次快照就少一项（不需要任何重复计算 / 缓存）。
    assert engine.restore_slots(None, 0, ("judge_1",)) is True
    restored = visible_snapshot(session)
    assert restored["players"][0]["sealed_zones"] == seven[1:]

    # **不进记录流**（PlayerPublic 上的 ``exclude=True``）：47 条金录像逐字节不变。
    serialized = project(engine.state, 0).model_dump(mode="json")
    assert "sealed_zones" not in serialized["players"][0], (
        f"封印字段进了记录流的序列化面：{serialized['players'][0]}"
    )


# ---------------------------------------------------------------------------
# U1-04 展示契约：纯函数（牌面 / 提示条）
# ---------------------------------------------------------------------------


def test_the_card_contract_maps_fire_and_thunder_slashes_to_the_product_name() -> None:
    """火杀 / 雷杀都显示「杀」；属性分开（火焰 / 雷电），转化牌带来源牌。

    标准包还没有军争的 ``fire_slash`` / ``thunder_slash``（U1-04b 只预写描述），
    故这里是**契约单元**的合成牌面；真实载荷路径（普通杀 / 闪 / 桃）由
    ``test_every_visible_card_carries_the_display_contract`` 与
    ``test_the_pending_payload_carries_display_fields...`` 覆盖。
    """
    from sgs.state import CardRef
    from sgs_web.display import card_display

    source = CardRef(card_id=2, type="dodge", name="闪", suit="heart", rank=2, color="red")
    fire = CardRef(
        card_id=-3, type="fire_slash", name="火杀", virtual_sources=(2,)
    )
    thunder = CardRef(card_id=-4, type="thunder_slash", name="雷杀")
    plain = CardRef(card_id=1, type="slash", name="杀", suit="spade", rank=7, color="black")
    peach = CardRef(card_id=5, type="peach", name="桃", suit="heart", rank=3, color="red")

    fire_fields = card_display(fire, lookup={2: source})
    assert fire_fields["display_name"] == "杀", "火杀显示产物名「杀」，不是「火杀」"
    assert fire_fields["attribute"] == "火焰"
    assert fire_fields["kind"] == "transformed"
    assert [card["card_id"] for card in fire_fields["source_cards"]] == [2]
    assert fire_fields["source_cards"][0]["display_name"] == "闪"

    thunder_fields = card_display(thunder)
    assert thunder_fields["display_name"] == "杀"
    assert thunder_fields["attribute"] == "雷电"
    assert thunder_fields["kind"] == "virtual", "无实体来源的虚拟牌是 virtual"

    assert card_display(plain)["display_name"] == "杀"
    assert card_display(plain)["attribute"] == "普通"
    assert card_display(plain)["kind"] == "normal"
    assert card_display(peach)["display_name"] == "桃"
    assert card_display(peach)["source_cards"] == []


def test_the_card_contract_keeps_single_source_suit_and_rank() -> None:
    """单源转化继承原牌的花色 / 点数（引擎构造器已经把两者带上，展示层原样给）。"""
    from sgs.skills import transformed_card
    from sgs_web.display import card_display

    pack = _context_pack()
    source_id = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(source_id,)), SeatSpec()],
        deck=tuple(card_id for card_id in range(len(pack.deck.cards)) if card_id != source_id),
        turn_seat=0,
    )
    source = state.card(source_id)
    virtual = transformed_card(state, (source_id,), "slash")

    fields = card_display(virtual, lookup={source_id: source})

    assert virtual.suit == source.suit and virtual.rank == source.rank, "单源继承花色 / 点数"
    assert virtual.color == source.color
    assert fields["kind"] == "transformed"
    assert fields["source_cards"][0]["suit"] == source.suit
    assert fields["source_cards"][0]["rank"] == source.rank


def test_the_card_contract_shows_a_multi_source_transform_without_suit_or_rank() -> None:
    """多源转化（【丈八蛇矛】）：花色 / 点数恒无，颜色按来源同色派生；来源全列。

    单源形态（继承花色 / 点数）与火 / 雷属性由
    ``test_the_card_contract_maps_fire_and_thunder_slashes_to_the_product_name``
    覆盖；这里补的是**唯一另一条分支** —— 多来源。
    """
    from sgs.state import CardRef
    from sgs_web.display import card_display

    first = CardRef(card_id=2, type="dodge", name="闪", suit="heart", rank=2, color="red")
    second = CardRef(card_id=18, type="slash", name="杀", suit="heart", rank=10, color="red")
    transformed = CardRef(
        card_id=-237,
        type="slash",
        name="杀",
        suit=None,
        rank=None,
        color="red",
        virtual_sources=(2, 18),
    )

    fields = card_display(transformed, lookup={2: first, 18: second})

    assert fields["display_name"] == "杀"
    assert fields["attribute"] == "普通"
    assert fields["kind"] == "transformed"
    assert fields["source_cards"] and [card["card_id"] for card in fields["source_cards"]] == [2, 18]
    assert fields["source_cards"][1]["display_name"] == "杀", "来源牌自己的展示字段也要有"
    assert transformed.suit is None and transformed.rank is None, "多源不继承花色 / 点数"
    assert fields["description"], "产物牌名有描述全文（悬停用）"


def _real_transform_engine() -> tuple[object, Engine, int, int]:
    """真引擎的丈八转化【杀】局面：停在出牌阶段，清单里有两来源。

    返回 ``(pack, engine, first_source_id, second_source_id)``。
    """
    pack = _context_pack()
    first = cards_of_type(pack, "slash")[0]
    second = cards_of_type(pack, "dodge")[0]
    serpent = cards_of_type(pack, "serpent_spear")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(first, second), equip=(serpent,)),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {first, second, serpent}
        ),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    for _ in range(200):
        if engine.pending is not None and engine.pending.kind == QueryKind.PLAY_PHASE:
            break
        engine._step()  # noqa: SLF001 - 与 test_hero_transform.py 同一推进手法
    query = engine.pending
    assert query is not None and "equip.serpent_spear" in query.transform_preactivations
    return pack, engine, first, second


def _real_transform_use_session() -> tuple[Session, int, int]:
    """一个**真引擎**的丈八转化【杀】局面：停在目标的 DODGE 窗口。

    返回 ``(session, first_source_id, second_source_id)``。来源牌已由引擎移入处理区、
    结算栈顶的 USE / RESOLVE 帧带着那张虚拟【杀】——这正是网页载荷要读的产出路径。
    """
    pack, engine, first, second = _real_transform_engine()
    query = engine.pending
    assert query is not None
    engine.submit(
        ActivateSkill(
            skill_id="equip.serpent_spear",
            picks=(first, second),
            choices=("seat:1",),
            answers_seq=query.seq,
        )
    )
    for _ in range(200):
        if engine.pending is not None or engine.finished:
            break
        engine._step()  # noqa: SLF001
    assert engine.pending is not None and engine.pending.kind == QueryKind.DODGE, (
        "真引擎应当停在目标出【闪】的窗口（此时来源牌还在处理区）"
    )
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=4)
    session.engine = engine
    session.human_seat = engine.pending.actor
    return session, first, second


def test_the_pending_payload_lists_the_transform_product_for_each_source() -> None:
    """U1-07 跨线契约：转化清单的来源牌 → 产物（给「将以【X】使用」读）。

    清单只说"选哪些来源牌"；产物牌名 / 颜色由这份**展示派生**给出。同一来源组的两张牌
    指向同一张虚拟【杀】；查看者不是询问者时整份为空（fail-closed）。
    """
    pack, engine, first, second = _real_transform_engine()
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=4)
    session.engine = engine
    session.human_seat = 0

    payload = pending_payload(session)
    assert payload is not None
    products = payload["transform_products"]
    product = next(
        (
            candidate
            for candidate in products
            if {card["card_id"] for card in candidate["source_cards"]} == {first, second}
        ),
        None,
    )
    assert product is not None, f"来源组 {first},{second} 的产物必须下发：{len(products)} 张"
    assert product["kind"] == "transformed"
    assert product["display_name"] == "杀"
    assert product["forced"] is False, "丈八是‘可以’型：产物只用于提示，手牌不画成【杀】"
    assert len({candidate["card_id"] for candidate in products}) == len(products), (
        "同一产物只下发一次"
    )

    assert engine.pending is not None
    foreign = pending_payload(engine.pending, human_seat=1)
    assert foreign is not None and foreign["transform_products"] == [], (
        "别人的转化方向不随询问下发"
    )


def _play_phase_session(hero: str, hand_card: int) -> Session:
    """真引擎：4 人局、座位 0 = ``hero``、停在**座位 0 的出牌阶段**。

    与 :func:`_real_transform_engine` 同一推进手法；``human_seat = 0`` 让挂起载荷
    按"查看者就是询问者"下发（``transform_products`` 只给这个座位）。
    """
    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero=hero, hand=(hand_card,)),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=tuple(
            card_id for card_id in range(len(pack.deck.cards)) if card_id != hand_card
        ),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    for _ in range(400):
        if engine.pending is not None and engine.pending.kind == QueryKind.PLAY_PHASE:
            break
        engine._step()  # noqa: SLF001 - 与 _real_transform_engine 同一推进手法
    assert engine.pending is not None and engine.pending.kind == QueryKind.PLAY_PHASE, (
        "真引擎应当停在座位 0 的出牌阶段"
    )
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=4)
    session.engine = engine
    session.human_seat = 0
    return session


def test_the_pending_payload_marks_the_forced_conversion_product() -> None:
    """报障（2026-10-31）：产物索引要能区分**‘只能’型**与**‘可以’型**转化。

    分界是声明上的**效果类型**（``ConversionSkill.forced``），不是 ``SkillDef.locked``：

    - 武神（‘只能’）：源牌只能当【杀】⇒ 每个产物 ``forced is True``，手牌区默认画产物；
    - 武圣（‘可以’）：源牌保留原用途 ⇒ 产物照发（预发动要写「将以【杀】使用」）但
      ``forced is False``，手牌区**不**画产物。

    两者都不是靠"锁定 / 非锁定"推出来的：锁定技是另一条规则类型（失效 / 形态表读它）。
    """
    pack = _context_pack()
    heart = next(
        card_id
        for card_id in cards_of_type(pack, "peach")
        if pack.deck.cards[card_id].suit == "heart"
    )
    forced_payload = pending_payload(_play_phase_session("shen_guanyu_mobile", heart))
    assert forced_payload is not None
    forced_products = forced_payload["transform_products"]
    assert forced_products, "武神的红桃手牌必须产出【杀】产物（提示条要读它）"
    assert all(product["forced"] is True for product in forced_products), (
        f"武神是‘只能’型：产物都该带 forced=true，实际 {forced_products}"
    )

    red = next(
        card_id
        for card_id in cards_of_type(pack, "peach")
        if pack.deck.cards[card_id].suit in {"heart", "diamond"}
    )
    optional_payload = pending_payload(_play_phase_session("guanyu", red))
    assert optional_payload is not None
    optional_products = optional_payload["transform_products"]
    assert optional_products, "武圣的产物仍要下发（预发动提示要写「将以【杀】使用」）"
    assert all(product["forced"] is False for product in optional_products), (
        f"武圣是‘可以’型：产物都不该带 forced=true，实际 {optional_products}"
    )


def test_a_real_transform_use_shows_the_product_in_the_processing_area() -> None:
    """U1-07：真引擎用过丈八之后，网页处理区画的是**产物**，不是两张来源牌。

    读取方是 ``visible_snapshot`` / ``pending_payload`` 的内嵌视角；两条都查，免得只有
    刷新快照对了、应答载荷还画着来源牌。记录流仍是引擎原有的事实（历史进事件流）。
    """
    session, first, second = _real_transform_use_session()
    product_id = next(
        int(frame.data["card"].card_id)
        for frame in session.engine.stack.frames
        if getattr(frame.data.get("card"), "is_virtual", False)
    )
    assert set(session.engine.state.processing) == {first, second}, "引擎处理区里是来源实体牌"

    snapshot = visible_snapshot(session)
    assert [card["card_id"] for card in snapshot["processing"]] == [product_id]
    product = snapshot["processing"][0]
    assert product["kind"] == "transformed"
    assert product["display_name"] == "杀"
    assert product["attribute"] == "普通"
    source_ids = [card["card_id"] for card in product["source_cards"]]
    assert len(source_ids) == 2 and set(source_ids) == {first, second}, (
        "两组来源牌都在（集合相等；顺序不是这条断言的判据）"
    )
    assert all("display_name" in card for card in product["source_cards"])
    assert {first, second}.isdisjoint({card["card_id"] for card in snapshot["processing"]}), (
        "来源牌不得在处理区重复出现"
    )

    payload = pending_payload(session)
    assert payload is not None
    embedded = payload["view"]["processing"]
    assert [card["card_id"] for card in embedded] == [product_id]
    assert embedded[0]["source_cards"][0]["card_id"] in {first, second}


def test_a_real_pure_virtual_use_shows_as_the_processing_product() -> None:
    """U1-07：纯虚拟牌（【八卦阵】的视为【闪】）没有来源实体牌，结算期间直接进处理区。

    引擎的 ``state.processing`` 仍是空的（虚拟牌不落区域）；展示层从结算栈读出这张牌，
    让中央舞台 / 处理区显示产物。
    """
    from sgs.skills import virtual_dodge

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec()],
        deck=tuple(range(len(pack.deck.cards))),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    virtual = virtual_dodge(state)
    engine.start_use(virtual, source=0, targets=(), use_timing=Timing.RESOLVE_BEFORE_EFFECT)
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=2)
    session.engine = engine
    session.human_seat = 0

    assert engine.state.processing == []
    processing = visible_snapshot(session)["processing"]
    assert [card["card_id"] for card in processing] == [virtual.card_id]
    assert processing[0]["kind"] == "virtual"
    assert processing[0]["display_name"] == "闪"
    assert processing[0]["source_cards"] == []


def test_the_prompt_contract_carries_the_text_and_the_timeout_default() -> None:
    """提示条契约：文本 + 超时默认动作 + 给人看的默认动作说明。"""
    from sgs_web.display import prompt_display
    from sgs_web.timeout import fallback_action

    # 种子重钉（shanbao-sunce 票 01 / 02）：5 号种子的首问在加将后变成 `ARRANGE`
    # （「超时将按当前排列提交」），本测要的是**普通询问**的提示条契约 ⇒ 换到 6 号。
    session = Session(seed=6, ai="random", timeout_seconds=None, player_count=4)
    pending = session.pending
    assert pending is not None

    contract = prompt_display(pending)

    assert contract["text"] == pending.prompt
    assert contract["default_action"]["kind"] == fallback_action(pending).kind
    assert contract["default_label"].startswith("超时将自动")
    if contract["default_action"]["kind"] == "Pass":
        assert "放弃" in contract["default_label"]
    elif contract["default_action"]["kind"] == "EndPhase":
        assert "结束出牌阶段" in contract["default_label"]
    else:
        assert "第一项" in contract["default_label"]


def test_the_arrange_prompt_says_the_timeout_submits_the_current_arrangement() -> None:
    """D9.3 / 票 07：观星到时限 = **前端**提交当前排列，倒计时文案必须这么说。

    反例（本轮评审发现）：通用兜底把 `ARRANGE` 写成「超时将自动选择第一项」，与
    `answer.js:maybeAutoSubmitArrange` 的实际行为相反。服务端 `fallback_action` 仍是
    `ArrangeCards` 候选第一条，所以契约的 `default_action` 照旧由它派生；改的只是给人
    看的那句话。
    """
    from sgs_web.display import prompt_display

    session = _session_at_guanxing_arrange()
    pending = session.pending
    assert pending is not None and pending.kind == "ARRANGE"

    contract = prompt_display(pending)

    assert contract["default_action"]["kind"] == "ArrangeCards"
    assert contract["default_label"] == "超时将按当前排列提交"
    assert "第一项" not in contract["default_label"], (
        "排列到时限提交的是当前排列，不是候选里的第一项"
    )


# ---------------------------------------------------------------------------
# U1-04 展示契约：投影 / 当前挂起真的把展示字段发下去
# ---------------------------------------------------------------------------


def _visible_cards(snapshot: dict) -> list[dict]:
    """快照里所有**看得见的**牌（自己手牌 / 公共区 / 逐座位装备判定区）。"""
    cards: list[dict] = []
    for key in ("self_hand", "discard", "processing"):
        cards.extend(snapshot.get(key) or [])
    for player in snapshot.get("players") or []:
        for key in ("equip", "judge"):
            cards.extend(player.get(key) or [])
    return cards


def test_every_visible_card_carries_the_display_contract() -> None:
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=5)
    snapshot = visible_snapshot(session)

    cards = _visible_cards(snapshot)
    assert cards, "快照里必须有牌，否则这条断言是空转"
    for card in cards:
        assert card["display_name"], f"牌 {card['card_id']} 缺 display_name"
        assert card["attribute"] in CARD_ATTRIBUTES, card
        assert card["kind"] in CARD_KINDS, card
        assert isinstance(card["source_cards"], list), card

    for player in snapshot["players"]:
        assert "chained" in player and "wine_active" in player
        assert "identity_label" in player, "座位身份标签由服务端映射一次，前端不再另抄"
    me = next(p for p in snapshot["players"] if p["seat"] == session.human_seat)
    assert me["identity_label"] in ("主公", "忠臣", "反贼", "内奸"), me


def test_the_pending_payload_carries_display_fields_and_the_prompt_contract() -> None:
    # 种子重钉（shanbao-sunce 票 01 / 02）：同 `test_the_prompt_contract_…`，5 → 6。
    session = Session(seed=6, ai="random", timeout_seconds=None, player_count=4)
    pending = session.pending
    assert pending is not None
    payload = pending_payload(session)

    assert payload["prompt_display"]["text"] == pending.prompt
    assert payload["prompt_display"]["default_label"].startswith("超时将自动")
    assert payload["prompt_display"]["default_action"]["kind"] == fallback_action(pending).kind

    seen = 0
    for entry in payload["candidate_index"].values():
        assert "display_name" in entry["card"]
        seen += 1
    # `legal_actions` 必须保持**可回传**：Action 模型 extra="forbid"，多一个 display_* 键
    # 就会让提交变成 400。展示字段只放只读载体上。
    for action in payload["legal_actions"]:
        card = action.get("card")
        if isinstance(card, dict):
            assert "display_name" not in card, f"候选卡被写了展示字段，回传会 400：{card}"
            seen += 1
    assert seen > 0, "这条询问必须至少有一张牌，否则展示契约没有消费者"

    view = payload["view"]
    for player in view["players"]:
        assert "identity_label" in player
        assert "chained" in player and "wine_active" in player
    for card in view["self_hand"]:
        assert "display_name" in card


def test_the_seat_contract_maps_the_identity_label_and_live_state() -> None:
    """座位展示契约：身份中文标签只映射一次；横置 / 酒读引擎状态。"""
    from sgs_web.display import seat_display

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, identity=Identity.LORD),
            SeatSpec(hp=4, identity=Identity.REBEL),
        ],
        deck=tuple(range(10)),
    )
    state.players[0].chained = True
    state.players[1].wine_active = True
    view = project(state, 0)

    lord = seat_display(view.players[0])
    rebel = seat_display(view.players[1])
    assert lord["identity_label"] == "主公"
    assert lord["chained"] is True and lord["wine_active"] is False
    assert rebel["identity_label"] is None, "查看者 0 看不到反贼的身份 ⇒ 标签也是 None"
    assert rebel["wine_active"] is True


def test_the_seat_contract_names_the_hero_and_kingdom() -> None:
    """座位卡的武将块要写**名称与势力**，不是引擎 id（U1-02）。

    名称来自武将表（`load_heroes`），势力是 ``PlayerPublic`` 已有的公开字段；
    没有武将的座位（无武将模式 / 人为局面）两栏都是 ``None``，界面据此退回"（无武将）"。
    """
    from sgs.data import load_heroes
    from sgs_web.display import seat_display

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="guojia", kingdom=Kingdom.WEI),
            SeatSpec(hp=4, hero="zhaoyun", kingdom=Kingdom.SHU),
            SeatSpec(hp=4),
        ],
        deck=tuple(range(10)),
    )
    view = project(state, 0)
    heroes = load_heroes()

    guojia = seat_display(view.players[0], heroes=heroes)
    zhaoyun = seat_display(view.players[1], heroes=heroes)
    empty = seat_display(view.players[2], heroes=heroes)

    assert guojia["hero_name"] == "郭嘉"
    assert guojia["kingdom"] == "wei"
    assert guojia["kingdom_label"] == "魏"
    assert zhaoyun["hero_name"] == "赵云"
    assert zhaoyun["kingdom_label"] == "蜀"
    assert empty["hero_name"] is None and empty["kingdom"] is None
    assert empty["kingdom_label"] is None


def test_the_web_snapshot_carries_each_seats_hero_name_and_kingdom() -> None:
    """真值走完整 ``visible_snapshot``：前端不需要自己把 id 翻成名称 / 势力。

    M6 票 19：名称解析读**两张武将表**（标准表 + 界版包）的并集。默认池自票 12 起就是
    标 / 界混合池，只看内容包那张表会让界将的 ``hero_name`` 变成 ``None``（界面退回引擎
    id）——本用例钉住混合局里**逐座位**都能翻出名字，且这一局真的含界将（否则判据空转）。
    """
    from sgs.data import hero_by_id

    # seed 20261003：8 席混合局（含 4 名界将）；判据是"逐座位名称与数据表一致"，
    # 与 47 条金录像无关（快照是网页载荷）。
    # yijiang-2013-manchong-caochong 票 01：池 +1（满宠）重排发牌 ⇒ 20261002 → 20261003
    # （纪律：换种子、不放宽判据）。
    session = Session(seed=20261003, ai="heuristic", timeout_seconds=None, player_count=8)
    assignments = session.hero_assignments
    assert any(hero_id and hero_id.startswith("jie_") for hero_id in assignments), (
        f"默认池是标 / 界混合池，本局必须发到界将：{assignments}"
    )

    snapshot = visible_snapshot(session)
    for payload in snapshot["players"]:
        hero_id = assignments[payload["seat"]]
        hero = hero_by_id(hero_id, pack_id=session.pack.pack_id)
        assert hero is not None
        assert payload["hero_name"] == hero.name, f"座位 {payload['seat']} 的武将名"
        if hero_id == "zuoci":
            # yijiang-2014-round3 票 03：默认池 +1 将后本 seed 发到了左慈。他的【化身】牌面写
            # 「性别和**势力视为与化身牌相同**」⇒ 引擎侧的 kingdom 本来就该与武将表不同
            # （载荷读的是引擎状态），这一格只断言翻得出一个合法势力。
            assert payload["kingdom"] in {kindom.value for kindom in Kingdom}
        else:
            assert payload["kingdom"] == hero.kingdom.value
        from sgs_web.display import KINGDOM_LABELS

        assert payload["kingdom_label"] in set(KINGDOM_LABELS.values())


def test_the_two_versions_of_one_true_name_stay_distinguishable_in_the_payload() -> None:
    """spec 用户故事：**“刘备”与“界刘备”在局内必须分得清**（不是同一个名字 / 也不是 id）。

    两局显式发将（其余座位固定）：同真名的两版各占一局，座位 0 的 ``hero_name`` 必须是
    数据里的显示名（``刘备`` / ``界刘备``），而不是引擎 id（``liubei`` / ``jie_liubei``）。
    """
    standard = Session(
        seed=1,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        heroes=("liubei", "sunquan"),
    )
    jie = Session(
        seed=1,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        heroes=("jie_liubei", "sunquan"),
    )

    plain_name = visible_snapshot(standard)["players"][0]["hero_name"]
    jie_name = visible_snapshot(jie)["players"][0]["hero_name"]

    assert plain_name == "刘备", f"标准版刘备的显示名：{plain_name!r}"
    assert jie_name == "界刘备", f"界刘备的显示名：{jie_name!r}（不能退回引擎 id）"
    assert plain_name != jie_name, "同一真名的两版必须分得清"


def test_the_web_snapshot_carries_the_round_and_the_extra_turn_flag() -> None:
    """M6 票 19：顶栏的**轮次与额外回合提示**读服务端的事实，不在前端数回合。

    M6 票 11 立了轮次（``state.round``，额外回合不推进自然指针）与 ``turn_extra``；
    投影把它们作为**网页载荷**下发（``PlayerView`` 一个字段都不加——那会改 47 条金
    录像的记录字节）。这里同时钉住两件事：真快照带这两个键、``PlayerView`` 里没有它们。
    """
    from sgs.state.protocol import PlayerView

    session = Session(seed=20261002, ai="heuristic", timeout_seconds=None, player_count=8)
    state = session.engine.state

    snapshot = visible_snapshot(session)
    assert snapshot["round"] == state.round, "轮次直接读引擎状态"
    assert snapshot["turn_extra"] is False, "自然回合不是额外回合"

    state.round = 4
    state.turn_extra = True
    snapshot = visible_snapshot(session)
    assert snapshot["round"] == 4
    assert snapshot["turn_extra"] is True

    assert "round" not in PlayerView.model_fields, (
        "轮次是网页展示字段，不能塞进 PlayerView（金录像字节会变）"
    )
    assert "turn_extra" not in PlayerView.model_fields


def test_the_web_snapshot_shows_hero_zone_labels_to_all_and_cards_only_to_the_host() -> None:
    """武将牌上的牌区：**标签全体可见、牌只给宿主**（用户口径，2026-10）。

    构造局面：座位 0 = 界陆逊（【谦逊】的区），区里两张牌，区**跨座位**
    （owner = 座位 1 的技能实例，扣在座位 0 的武将牌上）。判据：

    - 每个座位都带 ``hero_zones`` 键（键恒在，空列表 = 没有区）；
    - 区标签（``skill_name``）对**任何**查看者都下发；
    - ``cards`` 只给**宿主本人**（``viewer == 0``）与全知通道；非宿主拿到空数组
      （不是把牌发给客户端再用 CSS 藏）；
    - 区里的牌不进 ``self_hand`` / ``discard``，公开的 ``hand_count`` 仍是 ``len(hand)``；
    - 空区不画（归还后引擎保留区条目，界面不该留一行空框）。
    """
    from types import SimpleNamespace

    from sgs.state import MoveReason

    from sgs_web.projection import visible_snapshot as snapshot_of

    pack = load_content_pack(deck_profile="standard_108")
    peaches = cards_of_type(pack, "peach")
    slashes = cards_of_type(pack, "slash")
    zone_cards = tuple(slashes[:2])
    main_key = hero_card_zone_key(1, "hero.jie_luxun.qianxun")
    empty_key = hero_card_zone_key(2, "hero.jie_luxun.qianxun")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="jie_luxun", hand=(peaches[0],)),
            # 被放置的牌先从**持有者**（座位 1）的手牌起步；多留一张垫底，免得"失去最后
            # 的手牌"把【连营】问出来（本用例不测它）。
            SeatSpec(hp=4, hero="jie_luxun", hand=(*zone_cards, peaches[1])),
            SeatSpec(hp=4, hero="jie_luxun", hand=(peaches[2], slashes[2])),
        ],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    # 主区走**产品写入路径**：键由 hero_card_zone_key 派生、搬牌由 place_on_hero_card 做。
    engine.place_on_hero_card(
        None,
        owner=1,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs(zone_cards),
    )
    # 空区只能来自"放上去又归还"（place_on_hero_card 对空批不建区）：先放一张再移回
    # 持有者手牌，得到规则 15.2 保留区条目的真实形状。owner 2 与主区分开，才能判"空区不画"。
    engine.place_on_hero_card(
        None,
        owner=2,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs((peaches[2],)),
    )
    engine.move_in_frame(
        None,
        engine.state.refs((peaches[2],)),
        to_zone=ZoneRef(Zone.HAND, 2),
        reason=MoveReason.PUT,
        owner=2,
        actor=2,
    )
    assert set(engine.state.player(0).hero_cards) == {main_key, empty_key}, (
        "两个区都经产品写入路径建出（键 = hero_card_zone_key 的派生）"
    )
    assert engine.state.player(0).hero_cards[empty_key].cards == [], (
        "归还后引擎保留区条目、区为空（规则 15.2）"
    )

    for human_seat in (0, 1, 2):
        session = SimpleNamespace(engine=engine, human_seat=human_seat, pack=pack)
        snapshot = snapshot_of(session)
        seat_zero = snapshot["players"][0]
        zones = seat_zero["hero_zones"]
        assert [(zone["skill_id"], zone["owner"]) for zone in zones] == [
            ("hero.jie_luxun.qianxun", 1)
        ], f"座位 0 只有一个**非空**的区（空区不画）；查看者 {human_seat}：{zones}"
        zone = zones[0]
        assert zone["skill_name"] == "谦逊", "区标签取技能中文名（服务端从武将表翻）"
        assert zone["owner"] == 1, "跨座位：区记的是放置技能的持有者"
        if human_seat == 0:
            assert [card["card_id"] for card in zone["cards"]] == list(zone_cards)
            assert all(card.get("display_name") for card in zone["cards"]), (
                "宿主看到的区里的牌也走卡面契约"
            )
        else:
            assert zone["cards"] == [], (
                f"非宿主（查看者 {human_seat}）只拿标签，拿不到区里的牌"
            )
        assert seat_zero["hand_count"] == len(state.player(0).hand), (
            "武将牌上的牌不在手牌区 ⇒ 公开手牌数不变"
        )
        assert seat_zero["hero_zones"] and not (
            set(zone_cards)
            & {card["card_id"] for card in snapshot["self_hand"]}
        ), "区里的牌不能混进查看者的手牌"
        assert snapshot["players"][1]["hero_zones"] == [], "没有区的座位给空列表"


def test_hero_zone_cards_are_host_only_for_non_host_viewers() -> None:
    """区里的牌只给**宿主本人**：放置者 / 第三方都只拿标签（不是整块不下发）。"""
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    peaches = cards_of_type(pack, "peach")
    zone_cards = tuple(cards_of_type(pack, "slash")[:2])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="jie_luxun"),
            SeatSpec(hp=4, hero="jie_luxun", hand=(*zone_cards, peaches[1])),
            SeatSpec(hp=4, hero="zhaoyun"),
        ],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    engine.place_on_hero_card(
        None,
        owner=1,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs(zone_cards),
    )
    key = hero_card_zone_key(1, "hero.jie_luxun.qianxun")
    assert key in engine.state.player(0).hero_cards, "区由产品写入路径建出（键的唯一派生）"

    def zones_for(viewer: int) -> list[dict]:
        session = SimpleNamespace(engine=engine, human_seat=viewer, pack=pack)
        return visible_snapshot(session)["players"][0]["hero_zones"]

    host = zones_for(0)
    owner = zones_for(1)
    foreign = zones_for(2)
    assert host and host[0]["cards"], "宿主本人（座位 0）看得见自己武将牌上的牌"
    assert owner and owner[0]["skill_name"] == "谦逊" and owner[0]["cards"] == [], (
        "放置者（owner = 座位 1）不是宿主 ⇒ 只拿标签，拿不到牌"
    )
    assert foreign and foreign[0]["skill_name"] == "谦逊" and foreign[0]["cards"] == [], (
        "第三方不是宿主 ⇒ 只拿标签，拿不到牌"
    )


def test_an_unregistered_hero_card_zone_defaults_to_label_visible_cards_host_only() -> None:
    """未登记的扣置区：**同一默认**——标签下发、牌只给宿主（fail-closed）。"""
    from types import SimpleNamespace

    from sgs.state import HeroCardZone

    from sgs_web.projection import seat_hero_zones, visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    zone_cards = tuple(cards_of_type(pack, "slash")[:2])
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="jie_luxun"), SeatSpec(hp=4, hero="zhaoyun")],
        deck=tuple(range(40, 50)),
    )
    key = hero_card_zone_key(1, "hero.future.weapon")
    state.player(0).hero_cards[key] = HeroCardZone(
        skill_id="hero.future.weapon",
        owner=1,
        cards=list(zone_cards),
    )
    engine = Engine.from_state(state, seed=1)

    def zones_for(viewer: int | None) -> list[dict]:
        session = SimpleNamespace(engine=engine, human_seat=viewer or 0, pack=pack)
        if viewer is None:
            return seat_hero_zones(session, 0, viewer=None)
        return visible_snapshot(session)["players"][0]["hero_zones"]

    host = zones_for(0)
    foreign = zones_for(1)
    all_knowing = zones_for(None)
    assert host and host[0]["skill_name"] == "hero.future.weapon", (
        "未登记区没有中文名时退回技能 id，标签仍下发"
    )
    assert [card["card_id"] for card in host[0]["cards"]] == list(zone_cards)
    assert foreign and foreign[0]["skill_name"] == "hero.future.weapon"
    assert foreign[0]["cards"] == [], "未登记区默认只给宿主，非宿主拿不到牌"
    assert [card["card_id"] for card in all_knowing[0]["cards"]] == list(zone_cards), (
        "全知通道（回放 / 内部）不裁剪"
    )


def test_the_hero_zone_visibility_predicate_is_host_only() -> None:
    """可见性判据的真值表：**只按宿主**，不看旧 ``visibility`` 声明（用户口径）。"""
    from sgs_web.visibility import hero_zone_visible

    assert hero_zone_visible("public", owner=1, host=0, viewer=2) is False
    assert hero_zone_visible("hidden", owner=1, host=0, viewer=1) is False, (
        "放置者不是宿主 ⇒ 拿不到牌"
    )
    assert hero_zone_visible("hidden", owner=1, host=0, viewer=0) is True
    assert hero_zone_visible("hidden", owner=1, host=0, viewer=2) is False
    assert hero_zone_visible("hidden", owner=1, host=0, viewer=None) is True, (
        "全知通道不裁剪（内部调用 / 录像）"
    )
    assert hero_zone_visible("unregistered", owner=1, host=0, viewer=2) is False
    assert hero_zone_visible("unregistered", owner=1, host=0, viewer=0) is True, (
        "未登记区同一默认：宿主仍可见"
    )


# ---------------------------------------------------------------------------
# 星甘宁票 02：额外手牌区（Q5A / Q7=B）——载荷侧
# ---------------------------------------------------------------------------

JINFAN_ZONE = "hero.fake_xing_ganning.jinfan"
"""合成的手牌等价区载体（真载体是 03 票的星甘宁【锦帆】；本票只测框架）。

与 `tests/test_hand_equivalent_zone.py` 的 `_zone_skill` / `zone_catalog` 同一个做法：
把一条**只声明了 `hand_equivalent_zone`** 的合成定义注入 `CATALOG`（缓存按表对象身份整批
失效）。区本身仍由**产品写入路径** `Engine.place_on_hero_card` 建出来——那条入口读的是
`sgs.engine.game.CATALOG` 的模块级绑定，故夹具两处一起注入。
"""


@pytest.fixture
def hand_equivalent_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """把合成的手牌等价区定义注入两处 `CATALOG`（`is_public_hero_zone` 与放置入口的读面）。"""
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.engine import game as game_module
    from sgs.skills import CATALOG, SkillDef
    from sgs.skills import catalog as catalog_module

    table = {
        **CATALOG,
        JINFAN_ZONE: SkillDef(
            skill_id=JINFAN_ZONE,
            locked=False,
            carrier=CarrierKind.HERO,
            places_on_hero_card=True,
            hand_equivalent_zone=True,
        ),
    }
    patched = MappingProxyType(table)
    monkeypatch.setattr(catalog_module, "CATALOG", patched)
    # `Engine.place_on_hero_card` 的入口闸读 `sgs.engine.game.CATALOG`（import 期绑定）——
    # 不补这一处，合成定义就进不了**真的**写入路径，测试只能手写区（那正是 §6 说的合成夹具）。
    monkeypatch.setattr(game_module, "CATALOG", patched)


def _hand_equivalent_session(zone_cards: tuple[int, ...], *, seat_count: int = 2):
    """0 号位把 ``zone_cards`` 置于**自己的**武将牌上（真写入路径）；返回 session。"""
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="zhaoyun", hand=zone_cards)]
        + [SeatSpec(hp=4, hero="zhaoyun") for _ in range(seat_count - 1)],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    assert engine.place_on_hero_card(
        None,
        owner=0,
        skill_id=JINFAN_ZONE,
        holder=0,
        cards=engine.state.refs(zone_cards),
    ) is None, "放置路径不该挂起（本夹具没有失去牌后的钩子）"
    return SimpleNamespace(engine=engine, human_seat=0, pack=pack)


def test_the_hand_equivalent_zone_payload_carries_the_flag_and_faces_for_others(
    hand_equivalent_catalog: None,
) -> None:
    """Q5A / Q7=B 的载荷面（星甘宁票 02）。

    三件事一起断：

    1. `hand_equivalent: true` **只为声明过的区**下发（其余区不带这个键）——前端据此把牌
       画进额外手牌区；它是服务端结论的原样转发，不是第二份判据。
    2. 非宿主也拿得到 `cards`（Q5A：铃是公开的）；
    3. 同一条 HERO 移动的**网页记录**自带同一个显示事实（`visible_record` 盖章）——回放期
       live view 是按记录长出来的，空区不进快照，缺这一格就会让这一批里的额外手牌区
       看不见新放上去的牌。
    """
    from sgs.state import Zone

    zone_cards = tuple(cards_of_type(load_content_pack(deck_profile="standard_108"), "slash")[:2])
    session = _hand_equivalent_session(zone_cards)

    host = seat_hero_zones(session, 0, viewer=0)
    foreign = seat_hero_zones(session, 0, viewer=1)
    assert host and foreign, "两个视角都要下发这个区"
    assert host[0]["hand_equivalent"] is True, f"声明过的区带 hand_equivalent：{host[0]}"
    assert foreign[0]["hand_equivalent"] is True, "这个键不是只给宿主看的"
    assert [card["card_id"] for card in foreign[0]["cards"]] == list(zone_cards), (
        f"非宿主也要拿得到公开区的牌面（Q5A）：{foreign[0]}"
    )

    # 非 HERO 记录不带键；HERO 记录的决定性一格里才有（同一条判据的另一半）。
    move = next(
        record
        for record in session.engine.records
        if getattr(record, "delta_type", None) == "card_move"
        and getattr(getattr(record, "to_zone", None), "zone", None) is Zone.HERO
    )
    shown = visible_record(move, viewer=1)
    assert shown["to_zone"]["hand_equivalent"] is True, (
        f"网页记录要随记录下发这个显示事实：{shown['to_zone']}"
    )
    assert [card["card_id"] for card in shown["cards"]] == list(zone_cards), (
        "同一份记录对非宿主也要给牌面（与 hero_zone_ref_visible 同源）"
    )


def test_qianxun_zone_stays_host_only() -> None:
    """界陆逊【谦逊】的**反面钉子**（Q7=B；星甘宁票 02）。

    数据里 `PlacementDecl.visibility` 写着 `public`，但本票**不恢复那个读取方**：可见性只
    认"宿主 ∨ `is_public_hero_zone`"，而谦逊没有声明 `hand_equivalent_zone` ⇒ 非宿主仍拿
    空 `cards`、载荷上也没有 `hand_equivalent` 键。这条与
    `tests/test_hand_equivalent_zone.py` 的引擎侧断言分居两侧，钉的是同一句"显示不变"。
    """
    from types import SimpleNamespace

    from sgs.data import hero_placement_decls

    zone_cards = tuple(cards_of_type(load_content_pack(deck_profile="standard_108"), "slash")[:2])
    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="jie_luxun"),
            SeatSpec(hp=4, hero="zhaoyun", hand=zone_cards),
        ],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    assert engine.place_on_hero_card(
        None,
        owner=1,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs(zone_cards),
    ) is None, "放置路径不该挂起（本夹具没有失去牌后的钩子）"
    session = SimpleNamespace(engine=engine, human_seat=1, pack=pack)

    decl = hero_placement_decls()["hero.jie_luxun.qianxun"]
    assert getattr(decl.visibility, "value", decl.visibility) == "public", (
        "数据声明仍是 public（本票不读它；这条只说明钉子钉的是'数据有、实际不读'）"
    )
    host = seat_hero_zones(session, 0, viewer=0)
    foreign = seat_hero_zones(session, 0, viewer=1)
    assert host and host[0]["skill_name"] == "谦逊"
    assert [card["card_id"] for card in host[0]["cards"]] == list(zone_cards), (
        "宿主照旧看得见（2026-10 口径不变）"
    )
    assert foreign and foreign[0]["skill_name"] == "谦逊"
    assert foreign[0]["cards"] == [], "界陆逊【谦逊】非宿主仍是空 cards（显示一个字不变）"
    assert "hand_equivalent" not in foreign[0], "没有声明手牌等价 ⇒ 载荷不带这个键"


def test_the_extra_hand_zone_does_not_add_a_payload_key() -> None:
    """`hand_equivalent` 挂在 `players[].hero_zones[]` 的**条目**里 ⇒ 不新增 `PAYLOAD_KEYS`。

    `test_every_web_payload_key_declares_its_refresh_channel` 逐**顶层键**核登记表；本票
    只往已登记（`delta`）的那一格加字段，刷新通道因此天然覆盖。这条把"不用碰登记表"
    变成一条能读的断言（改法一旦变成新增顶层键就会红）。
    """
    from sgs_web import projection

    keys = {key for (level, key) in projection.PAYLOAD_KEYS if level == "player"}
    assert "hero_zones" in keys
    assert "hand_equivalent" not in keys, (
        "hand_equivalent 是 hero_zones 条目里的字段，不是玩家载荷的顶层键"
    )
    assert projection.PAYLOAD_KEYS[("player", "hero_zones")].channels == ("delta",)


def test_the_replay_all_knowing_view_still_sees_hero_zone_cards() -> None:
    """回放 / 全知日志不被这次宿主裁剪影响：``viewer=None`` 仍拿完整卡面。"""
    from types import SimpleNamespace

    from sgs.state import Zone

    from sgs_web.projection import seat_hero_zones, visible_record

    pack = load_content_pack(deck_profile="standard_108")
    zone_cards = tuple(cards_of_type(pack, "slash")[:2])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="jie_luxun"),
            SeatSpec(hp=4, hero="jie_luxun", hand=zone_cards),
        ],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    engine.place_on_hero_card(
        None,
        owner=1,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs(zone_cards),
    )
    session = SimpleNamespace(engine=engine, human_seat=1, pack=pack)
    all_knowing = seat_hero_zones(session, 0, viewer=None)
    assert [card["card_id"] for card in all_knowing[0]["cards"]] == list(zone_cards), (
        "全知快照仍带完整 hero zone cards"
    )

    move = next(
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "card_move"
        and getattr(getattr(record, "to_zone", None), "zone", None) is Zone.HERO
    )
    shown = visible_record(move, viewer=None)
    assert [card["card_id"] for card in shown["cards"]] == list(zone_cards), (
        "全知记录流（回放）不裁剪"
    )
    hidden = visible_record(move, viewer=1)
    assert hidden["cards"] == [] and hidden["card_count"] == len(zone_cards), (
        "人类非宿主记录流仍只给张数（fail-closed）"
    )


def _run_live_delta_probe(payload: dict[str, object]) -> dict[str, object]:
    """把一份**真载荷**喂给 ``tests/support/live_delta_probe.mjs``（里面跑真的 `session.js`）。

    与 ``log_cap_probe`` / ``action_probe`` 同姿态：前端判据只测一份，不在这里另抄；
    垫片里没有 DOM，故只断"回放期的 live view 长什么样"，重绘归烟测（U-QX-01 / U-IDLE-01）。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    probe = REPO_ROOT / "tests" / "support" / "live_delta_probe.mjs"
    assert probe.is_file(), f"缺少回放派生探针：{probe.relative_to(REPO_ROOT)}"
    result = subprocess.run(
        [node, str(probe.relative_to(REPO_ROOT))],
        cwd=REPO_ROOT,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, (
        f"回放派生探针失败（exit {result.returncode}）：\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


_PLAYBACK_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* bug-batch 票 01 / bug-batch 2026q5 票 09：回放期**判定区牌面**、**舞台项**与
 * **纯虚拟牌飞行**的只读探针。
 *
 * 与 `live_delta_probe.mjs` 同姿态：从 `tools/sgs_web/static/` 读**真文件**，垫片只补
 * `state` / `document` / `$`。本探针起**三份**用到的东西：
 *   - 判定区 / 装备区：`cloneLiveView` + `applyLiveDelta`（`stepPlayback` 的同一条派生口）；
 *   - 舞台：`batchProductMap`（`applyView` 的同一条产物映射口）+ `applyEffectDelta`
 *     （`stepPlayback` 里那一行）；
 *   - 飞行：`pureVirtualUseFlight` + **真** `anim.js` 的 `animPlanFlight`（票 09：纯虚拟牌
 *     没有 `card_move`，合成记录必须被分类成 `use` 并从武将块起飞）。
 * 缺函数时**不抛**（`typeof` 取 undefined），红必须落在断言上。
 */
const STATIC = "tools/sgs_web/static";
const state = {
  effectCards: [], revealedCards: [], processingProducts: {},
  view: null, liveView: null, cardEvents: [],
};
/* 四个锚点各有矩形：飞行层只认 `getBoundingClientRect` 有宽高的节点（真实布局的读数口）。 */
const RECT = { left: 100, top: 100, width: 200, height: 120 };
function shimNode(attrs = {}, children = []) {
  return {
    children,
    style: {},
    textContent: "",
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    appendChild() {},
    setAttribute() {},
    removeAttribute() {},
    getAttribute(name) { return attrs[name] === undefined ? null : attrs[name]; },
    getBoundingClientRect() { return RECT; },
  };
}
const seatNode = shimNode({ "data-seat": "1" });
const shimNodes = {
  "t-seats": shimNode({}, [seatNode]),
  "t-self-seat": shimNode({}, []),
  "t-processing": shimNode({}, []),
  "t-anim-flights": shimNode({}, []),
};
const documentShim = {
  getElementById: () => null,
  documentElement: { setAttribute() {} },
  createElement: () => shimNode({}, []),
};
const context = vm.createContext({
  state,
  document: documentShim,
  $: (id) => shimNodes[id] || null,
  console,
});
context.globalThis = context;
for (const name of ["session.js", "card-view.js", "anim.js"]) {
  vm.runInContext(readFileSync(`${STATIC}/${name}`, "utf8"), context, { filename: name });
}
vm.runInContext(
  `globalThis.__probe = {
     cloneLiveView: typeof cloneLiveView === "function" ? cloneLiveView : null,
     applyLiveDelta: typeof applyLiveDelta === "function" ? applyLiveDelta : null,
     processingProductMap: typeof processingProductMap === "function" ? processingProductMap : null,
     batchProductMap: typeof batchProductMap === "function" ? batchProductMap : null,
     applyEffectDelta: typeof applyEffectDelta === "function" ? applyEffectDelta : null,
     stageLane: typeof stageLane === "function" ? stageLane : null,
     cardKind: typeof cardKind === "function" ? cardKind : null,
     cardCategory: typeof cardCategory === "function" ? cardCategory : null,
     pureVirtualUseEvent: typeof pureVirtualUseEvent === "function" ? pureVirtualUseEvent : null,
     pureVirtualUseFlight: typeof pureVirtualUseFlight === "function" ? pureVirtualUseFlight : null,
     animPlanFlight: typeof animPlanFlight === "function" ? animPlanFlight : null,
   };`,
  context,
);
const probe = context.__probe;

const input = JSON.parse(readFileSync(0, "utf8"));
const now = Number(input.now) || 1_700_000_000_000;
state.cardEvents = input.cardEvents || [];

const judgeOf = (view) => Object.fromEntries(
  ((view && view.snapshot && view.snapshot.players) || []).map((player) => [
    String(player.seat),
    (player.judge || []).map((card) => ({
      card_id: card.card_id,
      name: card.name,
      display_name: card.display_name,
      converted: Boolean(card.converted),
      suit: card.suit,
      rank: card.rank,
      type: card.type,
      slot: card.slot ?? null,
      category: probe.cardCategory ? probe.cardCategory(card).key : null,
      source: card.source ? card.source.card_id : null,
    })),
  ]),
);
const equipOf = (view) => Object.fromEntries(
  ((view && view.snapshot && view.snapshot.players) || []).map((player) => [
    String(player.seat),
    (player.equip || []).map((card) => ({
      card_id: card.card_id,
      name: card.name,
      type: card.type,
      slot: card.slot ?? null,
      category: probe.cardCategory ? probe.cardCategory(card).key : null,
    })),
  ]),
);

function itemOf(item) {
  return {
    card_id: item.card_id,
    name: item.name,
    display_name: item.display_name,
    type: item.type,
    slot: item.slot ?? null,
    category: probe.cardCategory ? probe.cardCategory(item).key : null,
    kind: probe.cardKind ? probe.cardKind(item) : null,
    virtual_sources: (item.virtual_sources || []).map(String),
    lane: item.stage ? item.stage.lane : null,
    frameId: item.stage ? item.stage.frameId : null,
    virtualSeq: item.stage && item.stage.virtualSeq !== undefined ? item.stage.virtualSeq : null,
    visible: probe.stageLane ? probe.stageLane(item, now) === "visible" : null,
  };
}

const frames = [];
state.view = input.base || null;
if (input.base) {
  if (typeof probe.cloneLiveView !== "function") throw new Error("session.js 没有 cloneLiveView");
  state.liveView = probe.cloneLiveView(input.base);
  frames.push({ index: -1, seq: null, judge: judgeOf(state.liveView), equip: equipOf(state.liveView) });
  for (const [index, record] of (input.records || []).entries()) {
    if (typeof probe.applyLiveDelta === "function") {
      probe.applyLiveDelta(record, state.liveView);
    }
    frames.push({
      index,
      seq: record && record.seq,
      judge: judgeOf(state.liveView),
      equip: equipOf(state.liveView),
    });
  }
}

const stage = {};
if (input.stage) {
  const records = input.records || [];
  /* `applyView` 的产物映射口：快照 + **同批 action 记录**（票 01 §要做什么 3）。
   * 新口不在（旧实现）⇒ 退回只有快照那一份：红就落在"舞台画的是源牌"。 */
  const products = typeof probe.batchProductMap === "function"
    ? probe.batchProductMap(input.snapshotProcessing || [], records)
    : (typeof probe.processingProductMap === "function"
      ? probe.processingProductMap(input.snapshotProcessing || [])
      : {});
  let cards = [];
  const stageFrames = [];
  for (const record of records) {
    cards = typeof probe.applyEffectDelta === "function"
      ? probe.applyEffectDelta(record, cards, products, now)
      : [];
    /* 飞行：与 `stepPlayback` 同一行（`animPlanFlight(virtualUse || record, base)`）。
     * 只有 `pureVirtualUseFlight` 认出来的帧才有合成记录；其余记录传原记录。 */
    const virtualUse = typeof probe.pureVirtualUseFlight === "function"
      ? probe.pureVirtualUseFlight(record)
      : null;
    let flight = null;
    if (virtualUse) {
      const plan = typeof probe.animPlanFlight === "function"
        ? probe.animPlanFlight(virtualUse, 100)
        : null;
      flight = plan ? {
        reason: virtualUse.reason,
        from: virtualUse.from_zone.zone,
        fromSeat: virtualUse.from_zone.seat,
        to: virtualUse.to_zone.zone,
        cards: (virtualUse.cards || []).map((card) => card.card_id),
        kind: plan.kind,
        duration: plan.duration,
        count: plan.count,
        sourceWidth: plan.sourceRect ? plan.sourceRect.width : null,
      } : { missing: true };
    }
    stageFrames.push({ seq: record && record.seq, items: cards.map(itemOf), flight });
  }
  stage.products = Object.keys(products).sort();
  stage.frames = stageFrames;
  stage.items = cards.map(itemOf);
}

process.stdout.write(JSON.stringify({ frames, stage }));
"""


def _run_playback_probe(payload: dict[str, object]) -> dict[str, object]:
    """把记录 / 快照喂给**真的** `session.js`：回放期判定区牌面 + 舞台项（bug-batch 票 01）。

    探针源码住本文件（`_PLAYBACK_PROBE`）：它同时要跑 `applyLiveDelta` 与
    `applyEffectDelta` 两个口，而 `tests/support/live_delta_probe.mjs` 只服务前者。
    与 `_DAMAGE_FX_PROBE` 同姿态——从 `static/` 读真文件、垫片只补 `state` / `document` / `$`，
    故红落在断言上（缺函数 = 读数缺席，不是加载期异常）。
    """
    import shutil
    import subprocess
    import tempfile

    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "playback_probe.mjs"
        probe.write_text(_PLAYBACK_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"回放（判定区 / 舞台）探针失败（exit {result.returncode}）：\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def _judge_product_engine() -> tuple[object, object, object, object, object]:
    """一个**真引擎** + 一张进判定区的转化牌（【国色】式）+ **搬牌前**的网页快照。

    返回 ``(engine, pack, base_snapshot, source_id, product)``：``base_snapshot`` 是
    ``visible_snapshot`` 在**这次移动之前**的那一份（判定区空），回放从它起算；来源实体牌
    已按引擎的搬牌口搬进座位 1 的判定区（`reason = PUT`），映射按
    ``Engine.move_used_card_to_judge_zone`` 的同一条口径写进 ``state.virtual_judge``（那是
    这条映射**唯一**的写方，它只多做了一次 ``move_in_frame``）。
    """
    from types import SimpleNamespace

    from sgs.skills import transformed_card
    from sgs.state import MoveReason

    pack = _context_pack()
    # 国色：方块牌当【乐不思蜀】。来源牌取方块【杀】——它在人类手牌里，判定区公开。
    source_id = next(
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card.suit == "diamond" and card.type == "slash"
    )
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(source_id,)), SeatSpec()],
        deck=deck_excluding(pack, source_id),
        turn_seat=1,
    )
    engine = Engine.from_state(state, seed=1)
    base_snapshot = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    )
    product = transformed_card(state, (source_id,), "indulgence")
    engine.move_in_frame(
        None,
        (state.card(source_id),),
        to_zone=ZoneRef(Zone.JUDGE, 1),
        reason=MoveReason.PUT,
        owner=0,
    )
    state.virtual_judge[source_id] = product
    return engine, pack, base_snapshot, source_id, product


def test_a_judge_zone_product_is_displayed_during_record_playback() -> None:
    """判定区的**产物面**随那条记录下发（bug-batch 票 01 §要做什么 1 / R9）。

    报障：`converted` 只在 `_decorate_judge_products` 里补，而它唯一的调用点是快照 ⇒
    回放期判定槽画的是**源实体牌**、没有「转」。修法 = 同一个装饰 pass 也装饰记录。

    三件事一起断：① 记录里的那张牌带 `converted` + 产物牌面 + 源牌；② 真的 `session.js`
    把这条记录写进 live view 的判定区（回放期就读到产物）；③ 没有转化牌时逐字节不变由
    既有快照断言兜住（本用例不重复覆盖）。
    """
    from sgs_web.projection import decorate_records_card_tags

    engine, _pack, base_snapshot, source_id, product = _judge_product_engine()
    state = engine.state
    record = visible_record(engine.records[-1], viewer=0)
    records = [record]
    decorate_records_card_tags(records, state, 0)

    moved = record["cards"][0]
    assert moved["converted"] is True, f"判定区的转化牌要带 converted：{moved}"
    assert moved["name"] == "乐不思蜀", f"牌名要换成产物：{moved}"
    assert moved["display_name"] == "乐不思蜀", f"展示名要是产物：{moved}"
    assert moved["suit"] == product.suit and moved["rank"] == product.rank, (
        f"花色点数继承来源牌（§16.3）：{moved}"
    )
    assert moved["color"] == product.color
    assert moved["card_id"] == source_id, "身份键仍是那张实体牌"
    assert moved["kind"] == "normal", "kind 仍描述实体牌；显示种类由 converted 回答"
    assert moved["source"] is not None and moved["source"]["card_id"] == source_id, (
        f"悬停要画源实体牌：{moved}"
    )

    out = _run_playback_probe(
        {
            "base": {
                "session_id": "judge-product",
                "human_seat": 0,
                "cursor": len(engine.records) - 1,
                "pending": None,
                "skills": [],
                "snapshot": base_snapshot,
            },
            "records": records,
        }
    )
    judged = out["frames"][-1]["judge"]["1"]
    assert [entry["card_id"] for entry in judged] == [source_id]
    assert judged[0]["converted"] is True, (
        f"回放期判定区的这张牌要按产物显示（报障：没有「转」）：{judged}"
    )
    assert judged[0]["name"] == "乐不思蜀", f"回放期牌名要换成产物：{judged}"
    assert judged[0]["source"] == source_id, f"悬停读源牌：{judged}"


def test_a_pure_virtual_card_reaches_the_stage_during_playback() -> None:
    """纯虚拟牌（【八卦阵】判红视为使用【闪】）在舞台上也要有一条项（票 01 §要做什么 2）。

    报障：纯虚拟牌没有来源实体牌 ⇒ 上游没有 `card_move` ⇒ 舞台上一个像素都没有。记录流里
    唯一能看到它的是**同批 action 记录**的 `action.card`（负 id + 空的 `virtual_sources`）。
    前端据此合成一条 `lane="processing"` 的舞台项——**不新增记录**（R9 的纪律）。

    断言走真 `session.js`：`applyEffectDelta` 是 `stepPlayback` 的那一行，产物映射是
    `applyView` 的那一份。
    """
    from sgs.engine import ActionRecord
    from sgs.skills import virtual_dodge

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck_excluding(pack),
        turn_seat=0,
    )
    dodge = virtual_dodge(state)
    assert dodge.virtual_sources == () and dodge.card_id < 0, "前提：这是纯虚拟牌"
    record = ActionRecord(
        seq=10, accepted=True, action=UseCard(card=dodge, targets=(), answers_seq=9)
    )
    payload = visible_record(record, viewer=0, query_actors={9: 0})
    assert payload["action"]["card"]["virtual_sources"] == [], (
        f"自己的应答整条展开，虚拟牌带空来源：{payload['action']['card']}"
    )

    out = _run_playback_probe({"stage": True, "records": [payload]})
    stage = out["stage"]
    assert stage["products"] == [], "纯虚拟牌没有来源组，不进产物映射"
    items = stage["frames"][-1]["items"]
    shown = [item for item in items if item["lane"] == "processing"]
    assert [item["card_id"] for item in shown] == [dodge.card_id], (
        f"回放期舞台的处理组里要有这张虚拟【闪】：{items}"
    )
    assert shown[0]["name"] == "闪", f"画的是这张虚拟牌本身：{shown[0]}"
    assert shown[0]["visible"] is True, "合成项按既有 stageLane 活着（processing 寿命）"

    # 与 `state.effectCards` 同一去重：同一条 action 再来一次不叠第二条（同 card_id 只一条）。
    again = _run_playback_probe({"stage": True, "records": [payload, payload]})
    repeated = [item for item in again["stage"]["items"] if item["lane"] == "processing"]
    assert [item["card_id"] for item in repeated] == [dodge.card_id], (
        f"同一张虚拟牌不许合成两条舞台项：{again['stage']['items']}"
    )


def _real_bazhen_engine():
    """真引擎：【八卦阵】判红 ⇒ 座 1 视为使用一张**纯虚拟**【闪】抵消座 0 的【杀】。

    与 `tests/test_hero_huo.py` 的 `_dodge_state` / `_run_slash` 同一条形状（2 座、先摸两张
    黑牌把判定牌顶到可控位置）。返回 ``(engine, slash_id, virtual_card)``。
    """
    from sgs.data import Color
    from support import run_queries

    pack = _context_pack()
    slash = cards_of_type(pack, "slash")[0]
    eight = cards_of_type(pack, "eight_diagrams")[0]
    drawn = tuple(
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card_id not in {slash, eight}
        and color_of_suit(card.suit) is Color.BLACK
    )[:2]
    red = next(
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card_id not in {slash, eight, *drawn}
        and color_of_suit(card.suit) is Color.RED
    )
    fixed = {slash, eight, *drawn, red}
    deck = (*drawn, red, *(cid for cid in range(len(pack.deck.cards)) if cid not in fixed))
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(slash,)), SeatSpec(equip=(eight,))],
        deck=deck,
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=1)

    class _Attacker:
        def __init__(self) -> None:
            self.used = False

        def respond(self, query):
            if query.kind == QueryKind.PLAY_PHASE and not self.used:
                for action in query.legal_actions:
                    if (
                        isinstance(action, UseCard)
                        and action.card.card_id == slash
                        and tuple(action.targets) == (1,)
                    ):
                        self.used = True
                        return action
                return next(
                    action for action in query.legal_actions if isinstance(action, EndPhase)
                )
            return PassPlayer().respond(query)

    class _Defender:
        def __init__(self) -> None:
            self.used = False

        def respond(self, query):
            if query.kind == QueryKind.DODGE and not self.used:
                for action in query.legal_actions:
                    if (
                        isinstance(action, ActivateSkill)
                        and action.skill_id == "equip.eight_diagrams"
                    ):
                        self.used = True
                        return action
            return PassPlayer().respond(query)

    run_queries(
        engine,
        [_Attacker(), _Defender()],
        lambda e: slash in e.state.discard and not e.stack.frames,
    )
    virtual = next(event.card for event in engine.card_events if event.card is not None)
    return engine, slash, virtual


def _bazhen_stage_payload(engine) -> dict[str, object]:
    """把真引擎这一局序列化成 `_run_playback_probe` 的输入（舞台 + 飞行 + `card_events`）。"""
    from sgs_web.projection import card_events_after

    records = [
        payload
        for record in engine.records
        if (payload := visible_record(record, viewer=1, state=engine.state)) is not None
    ]
    events = card_events_after(
        engine.records, after=-1, state=engine.state, events=engine.card_events
    )
    return {"stage": True, "records": records, "cardEvents": events}


def test_a_real_pure_virtual_use_reaches_the_stage_and_flies_from_the_hero_block() -> None:
    """**真流程**（票 09 / R9）：【八卦阵】的虚拟【闪】→ 处理中舞台项 + 从武将块起飞。

    与上一条合成 `ActionRecord` 的用例不同：这里走**真引擎**——八卦阵的 `ActivateSkill`
    应答里**没有牌**，引擎内部 `start_use` 压 USE 帧、`note_card_use` 记下纯虚拟牌面。
    记录流里没有 action 卡、没有 `card_move`，舞台 / 飞行只能从 `card_events` 的 `card`
    合成（这正是根因：三类载体都缺）。
    """
    engine, slash, virtual = _real_bazhen_engine()
    assert slash in engine.state.discard
    assert engine.state.player(1).hp == 4, "判红 ⇒ 视为使用【闪】⇒ 不掉血"
    assert virtual.is_virtual is True and virtual.virtual_sources == ()

    # 记录层横切：这一次虚拟使用**没有 action 卡、没有 card_move**。
    assert not [
        record
        for record in engine.records
        if record.kind == "action"
        and getattr(getattr(record.action, "card", None), "card_id", None) == virtual.card_id
    ], "八卦阵的应答里不该有牌面（真流程）"
    assert not [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and any(card.card_id == virtual.card_id for card in record.cards)
    ], "纯虚拟牌没有任何 card_move"

    # **逐字节**横切：这一局的 `dump_journal` 与"当前记录 schema"完全一致。哈希原先在
    # HEAD 67ab6a8 上用 `tools/baseline-worktree.sh` 的基线树跑同一条流程取下来（票 09 只往
    # 表现缓冲里加字段，记录流一个字节都不许动）。
    # shan-shenzhaoyun 票 01（spec D1）**有意**动了记录面：每次使用 / 打出一条 `card_event`，
    # 这一局两次使用（真【杀】+ 八卦阵的虚拟【闪】）⇒ 多两条、`event_schema_version` 3 → 4、
    # 其后序号顺移，11326 → 12066 字节。用基线树按同一条流程逐行核过：除这两条 `card_event`
    # 与序号外**没有**别的字节变化（无改行 / 删行 / 换序）。故这里把它重钉成 post-D1 的字节，
    # 仍钉"这一局的记录面不许再变"——钉的是**本测试这条流程**的回归，不是"记录面永不增长"。
    import hashlib

    journal = dump_journal(engine.records)
    assert len(journal.encode("utf-8")) == 12066
    assert hashlib.sha256(journal.encode("utf-8")).hexdigest() == (
        "3b0bca49c8a4b258a4ae68f8265dfbbe4c0c10967ea30908993fda0842038a91"
    ), "记录流与 post-D1 基线逐字节不一致（票 01 之后只许有这一条新 delta）"

    payload = _bazhen_stage_payload(engine)
    events = payload["cardEvents"]
    event = next(item for item in events if item.get("card"))
    assert event["seat"] == 1 and event["card_type"] == "dodge"
    assert event["card"]["kind"] == "virtual"

    out = _run_playback_probe(payload)
    frames = out["stage"]["frames"]
    flights = [frame for frame in frames if frame.get("flight")]
    assert len(flights) == 1, f"恰好一次纯虚拟使用的飞行：{[f.get('flight') for f in frames]}"
    flight = flights[0]["flight"]
    assert flight["kind"] == "use", "复用 anim.js 的 USE → processing 规则（flight_use）"
    assert flight["from"] == "hero" and flight["fromSeat"] == 1, "从使用者武将块起飞"
    assert flight["to"] == "processing"
    assert flight["cards"] == [virtual.card_id]
    assert flight["duration"] > 0 and flight["sourceWidth"] == 200

    items = flights[0]["items"]
    shown = [
        item for item in items
        if item["lane"] == "processing" and item["card_id"] == virtual.card_id
    ]
    assert len(shown) == 1, f"处理组里要有这张虚拟【闪】：{items}"
    assert shown[0]["kind"] == "virtual" and shown[0]["category"] == "basic"
    assert shown[0]["name"] == "闪"
    assert shown[0]["virtualSeq"] == event["seq"], "去重键 = seq（纯虚拟 card_id 会重号）"
    assert shown[0]["visible"] is True

    # 同一条记录喂两遍（回放重入）不叠第二条：去重键是 seq。
    again = _run_playback_probe(
        {**payload, "records": payload["records"] + payload["records"][-1:]}
    )
    repeated = [
        item for item in again["stage"]["items"]
        if item["lane"] == "processing" and item["card_id"] == virtual.card_id
    ]
    assert len(repeated) == 1, f"同一次使用不许合成两条舞台项：{again['stage']['items']}"


def test_the_virtual_use_gate_is_not_bazhen_specific() -> None:
    """第二条真流程：孙茹【影箭】（准备阶段视为使用一张纯虚拟【杀】）走**同一个**合成口。"""
    from sgs.skills.hero_xiuli import YINGJIAN
    from sgs_web.projection import card_events_after
    from support import run_queries

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="sunru", hp=3, hp_max=3), SeatSpec(hp=4)],
        deck=tuple(range(len(pack.deck.cards))),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    skill_id = YINGJIAN

    class _Sunru:
        def __init__(self) -> None:
            self.used = False
            self.seat = False

        def respond(self, query):
            if query.kind == QueryKind.SKILL_ACTIVATION and not self.used:
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == skill_id:
                        self.used = True
                        return action
                return PassPlayer().respond(query)
            if query.kind == QueryKind.SELECT_OPTION and not self.seat:
                for action in query.legal_actions:
                    if getattr(action, "choice", None) == "seat:1":
                        self.seat = True
                        return action
                return PassPlayer().respond(query)
            return PassPlayer().respond(query)

    driver = _Sunru()
    run_queries(
        engine,
        [driver, PassPlayer()],
        lambda e: any(event.card is not None for event in e.card_events),
    )
    event = next(item for item in engine.card_events if item.card is not None)
    assert event.seat == 0 and event.card_type == "slash"
    assert event.card.type == "slash" and event.card.virtual_sources == ()
    assert not [
        record
        for record in engine.records
        if record.kind == "delta"
        and record.delta_type == "card_move"
        and any(card.card_id == event.card.card_id for card in record.cards)
    ], "影箭的虚拟【杀】同样没有 card_move（不是八卦阵专用）"

    records = [
        item
        for record in engine.records
        if (item := visible_record(record, viewer=0, state=engine.state)) is not None
    ]
    events = card_events_after(
        engine.records, after=-1, state=engine.state, events=engine.card_events
    )
    virtual_event = next(item for item in events if item.get("card"))
    out = _run_playback_probe({"stage": True, "records": records, "cardEvents": events})
    frames = out["stage"]["frames"]
    flights = [frame for frame in frames if frame.get("flight")]
    assert len(flights) == 1, "影箭的纯虚拟【杀】也要起飞"
    assert flights[0]["flight"]["from"] == "hero" and flights[0]["flight"]["fromSeat"] == 0
    shown = [
        item for item in flights[0]["items"]
        if item["lane"] == "processing" and item["card_id"] == event.card.card_id
    ]
    assert shown and shown[0]["kind"] == "virtual" and shown[0]["name"] == "杀"
    assert shown[0]["virtualSeq"] == virtual_event["seq"]


def test_a_real_converted_delayed_trick_is_never_drawn_as_an_equipment_card() -> None:
    """票 09b / R10：【国色】把**装备牌**当【乐不思蜀】——逐帧探测**装备区里没有它**。

    诊断（见 `.scratch/bug-batch-2026q5/issues/09-product-first.md`）：引擎的落点是
    ``来源 → 处理区（USE） → 判定区（PUT）``，**从没进过装备区**；"先出现在装备区"是
    **卡面按实体牌类型画**——补丁前的网页载荷把实体装备牌的 ``type`` / ``slot`` /
    ``attack_range`` / ``description`` 原样带在产物上，``cardCategory`` 先读 ``slot`` ⇒
    「装」朱印 + 武器插图 + 「武器 · 范围 1」。修法 = 产物装饰把**展示事实**也换成产物的
    （判定区渲染零改动：``converted`` / ``source`` 一个字没动）。
    """
    from types import SimpleNamespace

    from sgs_web.projection import decorate_records_card_tags, visible_snapshot

    pack = _context_pack()
    equip_types = {ct.id for ct in pack.card_types if ct.category.value == "equipment"}
    diamond = next(
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card.suit == "diamond" and card.type in equip_types
    )
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(), equip=(diamond,), hero="jie_daqiao"),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, diamond),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=5)
    skill_id = "hero.jie_daqiao.guose"
    captured: dict[str, object] = {}
    used = {"n": 0}

    def drive(query):
        if query.kind == QueryKind.PLAY_PHASE and used["n"] == 0:
            manifests = dict(getattr(query, "preactivations", None) or ())
            if manifests.get(skill_id):
                captured["base"] = visible_snapshot(
                    SimpleNamespace(engine=engine, human_seat=0, pack=pack)
                )
                captured["after"] = len(engine.records)
                used["n"] += 1
                return ActivateSkill(
                    skill_id=skill_id,
                    picks=(diamond,),
                    choices=("guose_use_indulgence", "seat:1"),
                    answers_seq=query.seq,
                )
        if query.kind == QueryKind.SELECT_OPTION:
            if str(query.skill_id).endswith(":option"):
                return SelectOption(choice="guose_use_indulgence", answers_seq=query.seq)
            return SelectOption(choice="seat:1", answers_seq=query.seq)
        if query.kind == QueryKind.SELECT_CARDS:
            return SelectCards(picks=(0,), answers_seq=query.seq)
        return PassPlayer().respond(query)

    from support import run_queries

    run_queries(
        engine,
        [SimpleNamespace(respond=drive), PassPlayer()],
        lambda e: diamond in e.state.player(1).judge,
    )
    assert engine.state.player(0).equip == [], "前提：这张装备牌已经离开装备区"

    records = [
        item
        for record in list(engine.records)[captured["after"]:]
        if (item := visible_record(record, viewer=0, state=engine.state)) is not None
    ]
    decorate_records_card_tags(records, engine.state, 0)
    moved = [
        card
        for record in records
        if record.get("kind") == "delta" and record.get("delta_type") == "card_move"
        for card in record.get("cards") or []
        if card.get("card_id") == diamond
    ]
    assert len(moved) == 2, f"两张 card_move（进处理区 / 进判定区）：{moved}"
    for card in moved:
        assert card["converted"] is True
        assert card["type"] == "indulgence", f"产物牌型（不是 crossbow）：{card['type']}"
        assert card["slot"] is None, "装备槽事实不能留在产物上（cardCategory 先读 slot）"
        assert card["attack_range"] is None
        assert "武器" not in card["description"], "描述也必须是产物的"
        assert card["name"] == "乐不思蜀"
    judge_card = moved[-1]
    assert judge_card["source"]["card_id"] == diamond, "悬停仍画源实体牌"

    base = {
        "session_id": "guose",
        "human_seat": 0,
        "cursor": int(captured["after"]) - 1,
        "pending": None,
        "skills": [],
        "snapshot": captured["base"],
    }
    out = _run_playback_probe({"base": base, "records": records, "stage": True})
    frames = out["frames"]
    # ① **离开原位置之后，装备区逐帧都不含它**（它就装在装备区里，"原本位置"是合法的；
    #    从那条 `card_move(equip → processing)` 起，装备区一格都不许再出现它）。
    first_move = next(
        index
        for index, record in enumerate(records)
        if record.get("kind") == "delta"
        and record.get("delta_type") == "card_move"
        and any(card.get("card_id") == diamond for card in record.get("cards") or [])
    )
    for frame in frames[first_move + 1:]:
        assert all(
            str(card["card_id"]) != str(diamond)
            for held in (frame["equip"] or {}).values()
            for card in held
        ), f"回放期它不许在装备区里中转：{frame['equip']}"
    # ② 判定区读产物（判定区渲染零改动：仍靠 converted / source 回答）。
    judged = frames[-1]["judge"]["1"]
    assert [card["card_id"] for card in judged] == [diamond]
    assert judged[0]["converted"] is True
    assert judged[0]["category"] == "delayed", f"画的是延时锦囊：{judged[0]}"
    assert judged[0]["type"] == "indulgence" and judged[0]["slot"] is None
    # ③ 舞台项（中途那一站）也必须是产物，不是装备牌。
    stage_items = [
        item for frame in out["stage"]["frames"] for item in frame["items"]
        if item["card_id"] == diamond
    ]
    assert stage_items, "舞台上要看得到这张正在使用的牌"
    assert all(item["category"] == "delayed" for item in stage_items), stage_items
    assert all(item["slot"] is None for item in stage_items)


def test_a_transformed_response_card_shows_its_product_on_the_stage() -> None:
    """转化响应牌（【龙胆】把【杀】当【闪】）在舞台上演产物、带「转」（票 01 §要做什么 3）。

    报障：舞台项在 `card_move` 进处理区时按**来源实体牌**建，而带产物的 `timing` 记录
    （`RESOLVE_AFTER_END`）在**离场之后**才到 ⇒ `applyConvertedProduct` 要求"还在处理中组"，
    于是台上一直是那张原牌。修法 = `processingProductMap` 也收**同批 action 记录**的
    `虚拟产物 → 来源组`，进处理区那一步就画产物。

    断言读真 `session.js` 的舞台列表：进处理区之后那张舞台项的 `card_id` 是**产物**、
    `kind = transformed`（前端据此画「转」），来源组的键进产物映射；离场后的那条 timing
    记录（产物时机晚于离场）不改变它。
    """
    from sgs.engine import ActionRecord
    from sgs.skills import transformed_card
    from sgs.state import MoveReason

    pack = _context_pack()
    slash = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(slash,)), SeatSpec()],
        deck=deck_excluding(pack, slash),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    product = transformed_card(state, (slash,), "dodge")
    action = ActionRecord(
        seq=10, accepted=True, action=UseCard(card=product, targets=(), answers_seq=9)
    )
    records = [visible_record(action, viewer=0, query_actors={9: 0})]
    # 真搬牌口：来源【杀】手牌 → 处理区（USE），随后离场进弃牌堆。
    engine.move_in_frame(
        None, (state.card(slash),), to_zone=ZoneRef(Zone.PROCESSING),
        reason=MoveReason.USE, owner=0,
    )
    records.append(visible_record(engine.records[-1], viewer=0))
    engine.move_in_frame(
        None, (state.card(slash),), to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.USE, owner=0,
    )
    records.append(visible_record(engine.records[-1], viewer=0))
    # 产物时机：`RESOLVE_AFTER_END` 在离场之后（含产物牌面的那条 timing 记录）。
    records.append(
        {
            "kind": "timing",
            "timing": "RESOLVE_AFTER_END",
            "seq": int(records[-1]["seq"]) + 1,
            "frame_id": 0,
            "actor": 0,
            "targets": [],
            "cards": [product.model_dump(mode="json")],
        }
    )

    out = _run_playback_probe({"stage": True, "records": records})
    stage = out["stage"]
    assert stage["products"] == [str(slash)], (
        f"同批 action 记录要把 `来源组 → 产物` 收进映射：{stage['products']}"
    )

    into_processing = stage["frames"][1]["items"]
    assert [item["card_id"] for item in into_processing] == [product.card_id], (
        f"进处理区那一步就该画产物（不是来源牌）：{into_processing}"
    )
    assert into_processing[0]["kind"] == "transformed", (
        f"产物带来源 ⇒ 前端画「转」：{into_processing[0]}"
    )
    assert into_processing[0]["virtual_sources"] == [str(slash)]
    assert into_processing[0]["lane"] == "processing" and into_processing[0]["visible"] is True

    after_leaving = stage["frames"][2]["items"]
    assert [item["card_id"] for item in after_leaving] == [product.card_id], (
        f"离场只让它淡出，不换回源牌：{after_leaving}"
    )
    assert after_leaving[0]["visible"] is False, "离场后按既有 stageLane 进入淡出"
    assert not any(item["card_id"] == slash for item in stage["items"]), (
        f"来源实体牌不该自己再占一条舞台项：{stage['items']}"
    )


def _qianxun_zones_engine() -> tuple[object, object]:
    """一个**真引擎**：座位 0 = 人类界陆逊（手牌 3 张，其中 2 张待放上武将牌）。

    返回 ``(engine, session)``；``session`` 是投影要的那几个字段的最小外壳（``visible_snapshot``
    只读 ``engine`` / ``human_seat`` / ``pack``）——与投影用例同一个构造口。
    """
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    peaches = cards_of_type(pack, "peach")
    slashes = cards_of_type(pack, "slash")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="jie_luxun", hand=(peaches[0], *slashes[:2])),
            SeatSpec(hp=4, hero="zhaoyun", hand=(peaches[1],)),
        ],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    return engine, SimpleNamespace(engine=engine, human_seat=0, pack=pack)


def test_a_hero_zone_return_is_applied_to_the_live_view_of_the_same_batch() -> None:
    """票 10（spec §1 #11）：【谦逊】的牌回手那一刻，武将牌上的牌区在**同一条记录**上消失。

    报障的形状是"牌已回手、行还在"：`applyLiveDelta` 的 `card_move` 分支只派生
    deck / discard / hand / equip / judge，而 `cloneLiveView` 又深拷贝 `hero_zones`
    ⇒ 回放期那个区停在上一份快照值，要等这一批播完、`commitView` 整桌重建才刷新。
    与票 07 的 `U3-05*` 同一条纪律（`CODING_STANDARDS.md` §7）：寿命断言要在**多步回放**
    里收敛——所以这里断的是"第 k 条之后"，不是"commit 之后"。

    走**真实产出路径**（`CODING_STANDARDS.md` §6）：真引擎的 `place_on_hero_card` /
    `return_hero_card_zones` 产记录，`visible_snapshot` 产底稿，`visible_record` 产人类
    载荷，前端跑真的 `session.js`（`tests/support/live_delta_probe.mjs` 的
    `cloneLiveView` + `applyLiveDelta`，与 `stepPlayback` 同一条派生口）。
    """
    from sgs_web.projection import visible_snapshot

    engine, session = _qianxun_zones_engine()
    hand_cards = tuple(engine.state.player(0).hand)
    placed = hand_cards[1:]
    assert len(hand_cards) == 3 and len(placed) == 2, (
        f"夹具失效：座位 0 应有三张手牌、放上去两张（实际 {hand_cards}）"
    )
    before = visible_snapshot(session)
    assert before["players"][0]["hero_zones"] == [], "底稿：放置之前武将牌上没有区"
    hand_before = before["players"][0]["hand_count"]
    assert hand_before == len(hand_cards) == 3

    # ① 放置：产品写入路径（`place_on_hero_card` = 搬牌 + 一条 hand→hero 的 card_move）。
    engine.place_on_hero_card(
        None,
        owner=0,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs(placed),
    )
    place = next(
        record
        for record in reversed(engine.records)
        if getattr(record, "delta_type", None) == "card_move"
        and getattr(getattr(record, "to_zone", None), "zone", None) is Zone.HERO
    )
    # ② 归还：产品写入路径（回合末的 `return_hero_card_zones` 逐区一条 HERO → HAND）。
    assert engine.return_hero_card_zones() is None, "归还路径不该挂起（本夹具没有获得牌后的钩子）"
    back = next(
        record
        for record in reversed(engine.records)
        if getattr(record, "delta_type", None) == "card_move"
        and getattr(getattr(record, "from_zone", None), "zone", None) is Zone.HERO
    )
    after = visible_snapshot(session)
    assert after["players"][0]["hero_zones"] == [], "终态：归还后投影不再下发这个区"
    assert after["players"][0]["hand_count"] == hand_before, "终态：牌真的回了手牌区"

    payload = _run_live_delta_probe({
        "base": {
            "session_id": "ticket-10-qianxun",
            "human_seat": session.human_seat,
            "cursor": 93,
            "pending": None,
            "skills": before["players"][0]["skills"],
            "snapshot": before,
        },
        "records": [
            visible_record(place, viewer=session.human_seat),
            visible_record(back, viewer=session.human_seat),
        ],
    })
    frames = payload["frames"]
    assert len(frames) == 3, f"应有三帧（底稿 + 放置 + 归还），实际 {len(frames)}"

    key = "0:hero.jie_luxun.qianxun"
    placed_frame = frames[1]["players"]["0"]
    assert frames[0]["players"]["0"]["hero_zones"] == [], "底稿帧没有区"
    assert [zone["key"] for zone in placed_frame["hero_zones"]] == [key], (
        f"放置那一条之后，live view 必须长出区（区键 = zone_ref.skill_instance）："
        f"{placed_frame['hero_zones']}"
    )
    zone = placed_frame["hero_zones"][0]
    assert zone["skill_name"] == "谦逊", (
        "区标签取同一份快照里的技能清单（记录里只有 skill_instance）："
        f"{zone}"
    )
    assert zone["count"] == 2, f"区里两张：{zone}"
    assert zone["card_ids"] == [str(card) for card in sorted(placed)], (
        f"宿主拿得到牌面，增删按牌面走：{zone}"
    )
    assert placed_frame["hand_count"] == hand_before - 2, (
        "同一侧的 hand_count 只由现存的 to/from=hand 两半扣，不重复扣"
    )
    assert frames[1]["self_hand"] == [str(hand_cards[0])], (
        f"自己经手的移动牌面同步：{frames[1]['self_hand']}"
    )

    returned_frame = frames[2]["players"]["0"]
    assert returned_frame["hero_zones"] == [], (
        "归还那一条之后**整行删除**（投影只画有牌的区，空区不下发）——"
        f"不是等 commitView：{returned_frame['hero_zones']}"
    )
    assert returned_frame["hand_count"] == hand_before, (
        f"牌回手牌区的同一步把张数补齐（不重复加）：{returned_frame['hand_count']}"
    )
    assert sorted(frames[2]["self_hand"]) == sorted(str(card) for card in hand_cards), (
        f"两张牌回到自己的手牌面（一张不多、一张不少）：{frames[2]['self_hand']}"
    )


def test_the_idle_repaint_fingerprint_covers_hero_zone_rows() -> None:
    """票 10 第 2 条：空转轮询的**快照指纹**必须看得见武将牌上的牌区。

    票 07 立的出口是「游标与询问序号都没变，但快照指纹变了 ⇒ 只重绘座位块、不清选择」。
    指纹的字段表是**显式**的：座位块读得到的每一格都要登记，否则"快照变了"会被判成
    "什么都没变"，又回到"没有新记录就永不重绘"。这里断两件事：

    - 只把武将牌上的牌区整行拿掉（其余字段逐字段相同）⇒ 指纹**必须**变（空转出口接上）；
    - 同一份内容（服务端原样再回一次）⇒ 指纹不变（它是纯摘要，不是随机标记）。
    """
    from sgs_web.projection import visible_snapshot

    engine, session = _qianxun_zones_engine()
    placed = tuple(engine.state.player(0).hand)[1:]
    engine.place_on_hero_card(
        None,
        owner=0,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs(placed),
    )
    snapshot = visible_snapshot(session)
    assert snapshot["players"][0]["hero_zones"], "前置：这一份快照里必须有武将牌上的牌区"
    base = {
        "session_id": "ticket-10-idle",
        "human_seat": session.human_seat,
        "cursor": 7,
        "pending": None,
        "skills": snapshot["players"][0]["skills"],
        "snapshot": snapshot,
    }
    # "区整行消失、其余逐字段相同"——空转期真会出现的差异（服务端只重算投影，不记新记录）。
    gone = json.loads(json.dumps(snapshot))
    gone["players"][0]["hero_zones"] = []

    changed = _run_live_delta_probe({"base": base, "records": [], "idleSnapshot": gone})
    assert changed["idle"]["isIdle"] is True, (
        "前置：游标与询问序号都没变（否则走的是有新记录的那条路，测不到空转出口）"
    )
    assert changed["fingerprint"]["changed"] is True, (
        "空转期武将牌上的牌区消失 ⇒ 指纹必须变（座位块才会重绘）："
        f"{changed['fingerprint']}"
    )

    same = _run_live_delta_probe({"base": base, "records": [], "idleSnapshot": json.loads(
        json.dumps(snapshot))})
    assert same["fingerprint"]["changed"] is False, (
        f"同一份内容再回一次 ⇒ 指纹不变（纯时钟刷新那条）：{same['fingerprint']}"
    )


def _idle_mutations() -> list[tuple[str, object]]:
    """空转期**真会出现、以前看不出来**的那几格（ui-live-refresh 票 01 的报障面）。

    每一格都是一条独立的"服务端只重算投影、不写记录"的变化：手写字段表漏掉谁，谁就
    只能在 `commitView`（下一次询问）时才刷新。
    """

    def set_player(key: str, value: object):
        def mutate(view: dict) -> None:
            view["snapshot"]["players"][0][key] = value

        return mutate

    def set_snapshot(key: str, value: object):
        def mutate(view: dict) -> None:
            view["snapshot"][key] = value

        return mutate

    def add_skill(view: dict) -> None:
        view["skills"] = [*view["skills"], {"skill_id": "probe.skill", "name": "探测"}]

    return [
        ("hero_tags", set_player("hero_tags", [{"tag": "probe", "label": "探测标签"}])),
        ("hand_limit", set_player("hand_limit", 99)),
        ("distance_bonus", set_player("distance_bonus", {"attack": -1, "defense": 2})),
        ("sealed_zones", set_player("sealed_zones", ["weapon"])),
        ("markers", set_player("markers", [{"name": "探针", "count": 2}])),
        ("round", set_snapshot("round", 9)),
        ("turn_extra", set_snapshot("turn_extra", True)),
        ("relics", set_snapshot("relics", [{"id": "equip.crossbow", "name": "诸葛连弩"}])),
        ("skills", add_skill),
    ]


def test_the_idle_fingerprint_is_a_digest_of_the_whole_view() -> None:
    """空转指纹是**整份视图摘要**，不是一张手写字段表（ui-live-refresh 票 01）。

    报障（2026-11-21）：装备 / 判定区废除、武将牌上的状态标签、化身查看界面"要等到下一次
    询问才更新"。空转这条缝的成因之一是 `snapshotFingerprint` 的字段表漏登记——实测载荷里
    12 个座位键 + 3 个顶层键不在表里，表里还有一个死项 `player.hero`（载荷只有 `hero_name`）。

    判据造在**每一格**上：只改这一格 ⇒ 摘要必须变；同一份内容再回一次 ⇒ 必须不变。
    新增载荷键因此**自动**进摘要，不需要谁再登记一次。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {
            "player_count": 2,
            "ai": "random",
            "seed": 20261121,
            "timeout_seconds": None,
        }
    )
    payload = registry.view(session, after=-1, logs_after=0)
    assert payload["skills"] and payload["snapshot"]["players"], "前置：真载荷要有这两块"

    for name, mutate in _idle_mutations():
        idle = json.loads(json.dumps(payload))
        mutate(idle)
        out = _run_live_delta_probe({"base": payload, "records": [], "idleView": idle})
        assert out["idle"]["isIdle"] is True, (
            "前置：游标与询问序号都没变（否则走的是有新记录的那条路，测不到空转出口）"
        )
        assert out["fingerprint"]["changed"] is True, (
            f"空转期只改了 `{name}` ⇒ 摘要必须变（否则座位块不重绘，要等下一次询问）："
            f"{out['fingerprint']}"
        )

    same = _run_live_delta_probe({
        "base": payload,
        "records": [],
        "idleView": json.loads(json.dumps(payload)),
    })
    assert same["fingerprint"]["changed"] is False, (
        f"同一份内容再回一次 ⇒ 摘要不变（它是纯摘要，不是随机标记）：{same['fingerprint']}"
    )


def test_every_web_payload_key_declares_its_refresh_channel() -> None:
    """网页载荷的**每一条键**都要声明刷新通道（ui-live-refresh 票 02）。

    报障（2026-11-21）：装备 / 判定区废除、武将牌上的状态标签、化身查看界面"要等到下一次
    询问才更新"。根因是载荷里有一批**服务端每帧现算的显示字段**（没有 delta、不进记录流），
    而前端的四条刷新通道（`applyLiveDelta` / 视图摘要 / 批首装终态 / 重绘钩子）全是手写清单，
    新字段一加就漏。

    这张门禁拿**真会话的真载荷**逐键核 `projection.PAYLOAD_KEYS`：
      - 每个载荷键必须登记（漏登记 ⇒ 红，报错里点名是哪个键）；
      - 登记了却产不出来（幽灵登记 / 死项）⇒ 红——旧实现里 `snapshotFingerprint` 就留过
        一个 `player.hero`（载荷只有 `hero_name`），这一条防它再发生；
      - 通道值是闭集里的词；声明了 `fact` 的键必须给构造器。

    技能条目级的**动态字段事实**（`("skills", "dynamics")`，skill-detail-ux 票 03）不新增
    载荷键：它写回两处既有技能清单的**条目**（`view.skills[]` / `players[].skills[]`）。故它
    的"产得出来"由**真采样**核——采样里真有这一条，且值里出现的每个字段名都是真载荷条目上
    的键（写回时不会凭空造出一格）。
    """
    from sgs_web import projection
    from sgs_web.projection import visible_snapshot
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    identity_session = registry.create(
        {"player_count": 4, "ai": "random", "seed": 20261121, "timeout_seconds": None}
    )
    identity = registry.view(identity_session, after=-1, logs_after=0)
    pve_session = Session(seed=20261121, rule_config=_pve_battle_rule_config(), timeout_seconds=None)
    pve_snapshot = visible_snapshot(pve_session)

    pairs: set[tuple[str, str]] = {("view", key) for key in identity}
    pairs |= {("snapshot", key) for key in identity["snapshot"]}
    for payload in (identity["snapshot"], pve_snapshot):
        pairs |= {("player", key) for key in payload["players"][0]}
        for player in payload["players"]:
            pairs |= {("player", key) for key in player}
    # 技能条目只核**登记表里声明过的那几格**（其余键由 `build_skills` 一处产出、随技能
    # delta 走；逐格登记它们会把这张门禁变成噪音）。
    declared_skill_keys = {
        key for (level, key) in projection.PAYLOAD_KEYS if level == "skill"
    }
    # 左慈的第 0 席带【化身】：外观组件这一格只在它的载荷里出现。
    zuoci = registry.view(
        registry.create(
            {
                "player_count": 4,
                "ai": "random",
                "seed": 20261121,
                "timeout_seconds": None,
                "my_hero": "zuoci",
            }
        ),
        after=-1,
        logs_after=0,
    )
    entry_keys = {
        key for entry in (*identity["skills"], *zuoci["skills"]) for key in entry
    }
    pairs |= {("skill", key) for key in declared_skill_keys & entry_keys}

    # 技能条目的**动态字段**（`("skills", "dynamics")`）：值 = 按 (seat, skill_id) 拆开的
    # 字段子集，写回既有条目而不是新增载荷键 ⇒ 拿真采样核它"产得出来"。
    dynamics = [
        value
        for scope, _seat, key, value in projection.display_fact_values(
            identity_session, cadence="step"
        )
        if (scope, key) == ("skills", "dynamics")
    ]
    assert dynamics, (
        "技能动态字段事实没登记 / 每步那一档采不到它（`skills.dynamics` 必须走 fact 通道）"
    )
    payload_entry_keys = {
        key
        for player in (*identity["snapshot"]["players"], *pve_snapshot["players"])
        for entry in player.get("skills") or []
        for key in entry
    }
    for row in dynamics[0]:
        assert set(row["fields"]) <= payload_entry_keys, (
            "技能动态事实里的字段必须在真载荷条目上有同名键（写回不许凭空造键）："
            f"{row} vs {sorted(payload_entry_keys)}"
        )
    pairs |= {("skills", "dynamics")}

    declared = set(projection.PAYLOAD_KEYS)
    missing = sorted(pairs - declared)
    assert not missing, (
        "这些网页载荷键没有在 `sgs_web.projection.PAYLOAD_KEYS` 里声明刷新通道"
        f"（新加一条载荷就必须想清楚它怎么刷新到界面）：{missing}"
    )
    ghosts = sorted(declared - pairs)
    assert not ghosts, (
        f"登记表里有载荷产不出来的键（改名 / 删字段后忘了同步这张表）：{ghosts}"
    )

    for level, key in sorted(declared):
        spec = projection.PAYLOAD_KEYS[(level, key)]
        assert spec.channels, f"{level}.{key} 没有任何刷新通道"
        unknown = set(spec.channels) - projection.PAYLOAD_CHANNELS
        assert not unknown, f"{level}.{key} 的通道不在闭集里：{unknown}"
        assert spec.why, f"{level}.{key} 要写一句为什么走这条通道"
        if "fact" in spec.channels:
            assert spec.build is not None, (
                f"{level}.{key} 声明了显示事实通道却没给构造器：`display_fact_values` 采不到它"
            )

    assert ("skill", "appearance") in declared, "技能外观组件必须在登记表里（化身走这条通道）"


def test_display_fact_values_agree_with_the_payload_they_decorate() -> None:
    """采样值必须**逐值等于**载荷里那一格（ui-live-refresh 票 02）。

    显示事实与载荷是两条读取时机（每步 vs 每次响应），但不是两张真源：构造器共用
    （`seat_hero_tags` / `hand_limit` / `distance_bonus` / `relics` / `build_skills`）。
    这里拿真会话逐值比，防止将来有人在采样侧另写一份。

    `skills.dynamics`（skill-detail-ux 票 03）是**条目动态字段的子集**，不是某一格载荷的整份
    值 ⇒ 两个方向都核：载荷条目上的每个动态字段，事实里得是同一份值；事实里出现的每个字段
    名，都得是真载荷条目上的同名键。
    """
    from sgs_web import projection
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {"player_count": 4, "ai": "random", "seed": 20261121, "timeout_seconds": None, "my_hero": "zuoci"}
    )
    payload = registry.view(session, after=-1, logs_after=0)
    players = payload["snapshot"]["players"]

    appearance = None
    dynamics = None
    for scope, seat, key, value in projection.display_fact_values(session):
        if scope == "player":
            assert value == players[seat][key], (
                f"座位 {seat} 的 `{key}`：采样值与载荷不一致（两张真源漂开了）"
            )
        elif scope == "snapshot":
            assert value == payload["snapshot"][key], f"快照的 `{key}` 采样值与载荷不一致"
        elif scope == "skill":
            assert key == "appearance"
            appearance = value
        elif scope == "skills":
            assert key == "dynamics"
            dynamics = value
    assert appearance is not None, "三层 scope 都要被采到（skill 层缺了它，化身永远不刷新）"
    for skill_id, entry in appearance.items():
        shown = next(item for item in payload["skills"] if item["skill_id"] == skill_id)
        assert shown["appearance"] == entry, (
            f"技能 `{skill_id}` 的外观组件：采样值与载荷不一致"
        )
    assert dynamics is not None, "技能动态字段事实也要被采到（skills 层）"
    detail = {
        (player["seat"], entry["skill_id"]): entry
        for player in players
        for entry in player["skills"]
    }
    sampled = {(row["seat"], row["skill_id"]): row["fields"] for row in dynamics}
    for (seat, skill_id), entry in detail.items():
        row = sampled.get((seat, skill_id))
        assert row is not None, (
            f"载荷条目 (座位 {seat}, {skill_id}) 在动态事实里没有对应的那一行"
        )
        for name, value in entry.items():
            if name not in ("level", "awakened", "limited_used", "state"):
                continue
            assert row.get(name) == value, (
                f"(座位 {seat}, {skill_id}) 的 `{name}`：采样值与载荷不一致"
                f"（{row.get(name)!r} vs {value!r}）"
            )
    for (seat, skill_id), fields in sampled.items():
        entry = detail.get((seat, skill_id))
        if entry is None:
            continue  # 事实可以多列（例如标记 / 失去的外来技能）：前端按 skill_id 找不到条目 = 零动作
        assert set(fields) <= set(entry), (
            f"(座位 {seat}, {skill_id})：事实带了载荷条目上没有的字段 {set(fields) - set(entry)}"
            "（写回会在条目上凭空造出一格）"
        )



def test_a_zone_seal_reaches_the_batch_as_a_display_fact() -> None:
    """废除槽位在**这一批**就以显示事实下发（ui-live-refresh 票 02 的通道）。

    `Engine.abolish_slots` 是废除的**唯一写入口**，它的 docstring 明确"不发 delta"——
    故这条事实只能由显示事实通道送出去。三件事一起断：事实落在这一批、值与载荷终态一致、
    同一批再取一次不重复下发（投递游标是事实**计数**，不是记录序号）。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {"player_count": 2, "ai": "random", "seed": 20261121, "timeout_seconds": None}
    )
    before = registry.view(session, after=-1, logs_after=0)
    engine = session.engine
    engine.abolish_slots(
        engine.push_frame(FrameKind.SKILL, {"skill_owner": 0}, timing=Timing.PHASE_FINISH),
        0,
        ("weapon", "armor"),
    )

    after = registry.view(
        session,
        after=before["cursor"],
        logs_after=before["log_seq"],
        display_after=before["display_seq"],
    )
    facts = [
        fact for fact in after["display_facts"]
        if fact["key"] == "sealed_zones" and fact["seat"] == 0
    ]
    assert facts, f"废除槽位没有随这一批下发显示事实：{after['display_facts']}"
    assert facts[-1]["value"] == ["weapon", "armor"], f"事实值 = 载荷终态：{facts[-1]}"
    assert facts[-1]["scope"] == "player" and facts[-1]["key"] == "sealed_zones"
    assert facts[-1]["seq"] >= before["cursor"], (
        f"事实要落在这一批（seq 不小于上一批游标）：{facts[-1]} vs cursor={before['cursor']}"
    )
    assert after["snapshot"]["players"][0]["sealed_zones"] == ["weapon", "armor"]

    again = registry.view(
        session,
        after=after["cursor"],
        logs_after=after["log_seq"],
        display_after=after["display_seq"],
    )
    assert not [fact for fact in again["display_facts"] if fact["key"] == "sealed_zones"], (
        f"同一批不重复下发（投递游标按事实计数）：{again['display_facts']}"
    )


def _display_facts_payload(session) -> list[dict]:
    """把会话的**显示事实采样**转成服务端 `display_facts` 的载荷形状。

    采样点 = 调用这一刻（服务端在 `Session.drive` 的每一步采一次；这里直接模拟"废除刚发生、
    后面还有记录"的那一拍）：``seq`` = 采样那一刻记录流的末条序号。
    """
    from sgs_web.projection import display_fact_values

    records = session.engine.records
    seq = int(getattr(records[-1], "seq", 0) or 0) if records else 0
    return [
        {"seq": seq, "scope": scope, "seat": seat, "key": key, "value": value}
        for scope, seat, key, value in display_fact_values(session)
    ]


def test_a_zone_seal_shows_up_in_the_live_view_at_the_record_it_happens() -> None:
    """装备区废除：**那一拍**就亮角标，不是等下一次询问（ui-live-refresh 票 03）。

    报障（2026-11-21）：废除的红色禁止角标要等到下一次询问才出现。`Engine.abolish_slots`
    是废除的唯一写入口，且明确"不发 delta" ⇒ 前端过去只能等 `commitView`。这里走真引擎 +
    真 `session.js`：记录流（搬牌）+ `display_facts`（封印事实）一起喂进回放，断
    **事实那一帧之后就变**、且底稿帧不许提前。
    """
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    weapon = cards_of_type(pack, "crossbow")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(0,), equip=(weapon,)), SeatSpec()],
        deck=tuple(range(60, 108)),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack, pending=None)
    before = visible_snapshot(session)
    assert before["players"][0]["sealed_zones"] == [], "底稿：还没废除"

    mark = len(engine.records)
    engine.abolish_slots(
        engine.push_frame(FrameKind.SKILL, {"skill_owner": 0}, timing=Timing.PHASE_FINISH),
        0,
        ("weapon",),
    )
    # 采样点就放在这里（真实服务端是"废除这一步之后"）。之后再加一条记录 ⇒ 这一条事实
    # 落在**批中段**：既不许提前，也不许等到 commit。
    facts = _display_facts_payload(session)
    engine.add_marker(None, 0, name="探针", source_seat=0, source_skill_id="hero.probe.marker")
    records = [visible_record(record, viewer=0) for record in engine.records[mark:]]
    assert len(records) >= 2, f"夹具失效：封印之后应还有记录（实际 {records}）"

    payload = _run_live_delta_probe({
        "base": {
            "session_id": "ui-live-refresh-seal",
            "human_seat": 0,
            "cursor": mark,
            "pending": None,
            "skills": [],
            "snapshot": before,
        },
        "records": records,
        "displayFacts": facts,
    })
    frames = payload["frames"]
    assert frames[0]["sealed"]["0"] == [], "底稿帧还不该有角标"
    sealed = [
        (frame["index"], frame["sealed"]["0"]) for frame in frames if frame["sealed"]["0"]
    ]
    assert sealed, (
        "封印事实没有在回放期落地（前端没吃 `display_facts`）——"
        '这正是"要等到下一次询问才更新"的报障形状：'
        f"{frames}"
    )
    assert sealed[0][0] < len(frames) - 1, (
        "事实必须落在**批中段**（后面还有记录才叫当场更新）："
        f"first={sealed[0][0]} / frames={len(frames)}"
    )
    assert frames[-1]["sealed"]["0"] == ["weapon"], "整批播完仍是封印态"
    # **事实不占回放步**（ui-live-refresh 修复 2）：帧数 = 底稿 + 记录数，事实不另起一帧。
    # 以前每个事实自己是一条 `live_only` 记录 ⇒ 多一个步长（≈100 ms）+ 多一次整桌重建。
    assert len(frames) == 1 + len(records), (
        f"事实不许占回放步：frames={len(frames)} records={len(records)}"
    )

    # 反证（就是报障的形状）：**不给** `display_facts` 这一路时，整批回放里一帧都看不到封印。
    without = _run_live_delta_probe({
        "base": {
            "session_id": "ui-live-refresh-seal",
            "human_seat": 0,
            "cursor": mark,
            "pending": None,
            "skills": [],
            "snapshot": before,
        },
        "records": records,
    })
    assert all(
        frame["sealed"]["0"] == [] for frame in without["frames"]
    ), f"反证失效：没有显示事实时不该看到封印：{without['frames']}"


def test_an_avatar_card_shows_up_in_the_live_view_on_the_record_after_it() -> None:
    """化身查看界面：拿一张化身牌就在**那条记录之后**更新（ui-live-refresh 修复 2）。

    `Engine.gain_avatar_cards` 的 docstring 写明"不发 delta、不进记录流" ⇒ 前端唯一的
    来源是外观组件。事实**不占回放步**：它挂到"它所属的那条记录"上（服务端在某一步之后
    采样），与那条记录共用一次重绘。这里用一条真记录（标记）当锚点，断三件事：
    拿牌那一刻之后的那条记录一播完，live view 的 `skills[].appearance.cards` 就有它；
    底稿帧没有；**帧数不因事实增加**。
    """
    session = Session(
        seed=7, ai="random", timeout_seconds=None, player_count=2, my_hero="zuoci"
    )
    engine = session.engine
    engine.clear_avatar_cards(session.human_seat)
    base_skills = build_skills(session, session.human_seat)
    assert not [
        entry for entry in base_skills if (entry.get("appearance") or {}).get("cards")
    ], "底稿：化身库是空的（没有可显示的外观组件）"

    before_count = len(engine.records)
    engine.gain_avatar_cards(session.human_seat, ("guanyu",))
    assert len(engine.records) == before_count, (
        "`gain_avatar_cards` 不是记录（前置复核：这一格没有 delta 可用）"
    )
    facts = _display_facts_payload(session)
    # 事实挂到"这条之后"：再造一条真记录当锚点（事实的 seq 落在它上面）。
    engine.add_marker(None, session.human_seat, name="探针", source_seat=session.human_seat,
                      source_skill_id="hero.probe.marker")
    records = [
        visible_record(record, viewer=session.human_seat)
        for record in engine.records[before_count:]
    ]
    facts = _display_facts_payload(session) if not facts else facts

    payload = _run_live_delta_probe({
        "base": {
            "session_id": "ui-live-refresh-avatar",
            "human_seat": session.human_seat,
            "cursor": before_count,
            "pending": None,
            "skills": base_skills,
            "snapshot": visible_snapshot(session),
        },
        "records": records,
        "displayFacts": facts,
    })
    frames = payload["frames"]
    assert frames[0]["appearance"].get("hero.zuoci.huashen") in (None, []), (
        f"底稿：还没有化身牌：{frames[0]['appearance']}"
    )
    assert frames[-1]["appearance"].get("hero.zuoci.huashen") == ["guanyu"], (
        "锚点记录之后 live view 的化身牌就该出现："
        f"{frames[-1]['appearance']}"
    )
    assert len(frames) == 1 + len(records), (
        f"事实不许占回放步：frames={len(frames)} records={len(records)}"
    )

    # 反证：不给显示事实时，化身牌在回放期永远不出现（报障的形状）。
    without = _run_live_delta_probe({
        "base": {
            "session_id": "ui-live-refresh-avatar",
            "human_seat": session.human_seat,
            "cursor": before_count,
            "pending": None,
            "skills": base_skills,
            "snapshot": visible_snapshot(session),
        },
        "records": records,
    })
    assert all(
        frame["appearance"].get("hero.zuoci.huashen") in (None, [])
        for frame in without["frames"]
    ), f"反证失效：没有显示事实时化身牌不该出现：{without['frames']}"


def test_the_step_cadence_keeps_the_expensive_display_facts_out() -> None:
    """每步采样只采**便宜**的键（ui-live-refresh 修复 1 的成本纪律）。

    `Session.drive` 的 `stop_when` 每 `_step` 采一次，所以这一档的成本是**乘批长度**的：
    一个 300 步的批会把每次操作多花掉 300 倍。实测把 `build_skills`（≈3.3 ms/次）与
    整桌距离表（≈0.3 ms/次）留在这一档，一次操作从 15 ms 变成 1.7 s。

    三档（bug-batch 票 01 §要做什么 5 把中间那一档加进来）：

    - `cadence="step"`：只采**便宜**的键——**不含** `distance_bonus`（整桌现算）；
    - `cadence="change"`：每步采一次，但每个键只在**它自己的廉价脏签名**变了之后才现算
      （`PayloadKey.signature`；今天两个：`distance_bonus` 的整桌距离输入、`skills` 的
      "本人派生技能 id 集"）——`display_fact_values` 本身不含这条判断，它由
      `Session.sample_display` 比对签名后把 `dirty` 集合传进来；
    - `cadence="view"`：每次响应采全部。三档是**包含关系**（step ⊆ change ⊆ view）。

    新增一个"整桌现算"的显示字段时，把它声明成 `change` / `view`，否则这条会红。
    """
    from sgs_web.projection import PAYLOAD_KEYS, display_fact_values

    step_keys = {key for _level, _seat, key, _value in display_fact_values(
        Session(seed=7, ai="random", timeout_seconds=None, rule_config=RuleConfig(player_count=4)),
        cadence="step",
    )}
    change_keys = {key for _level, _seat, key, _value in display_fact_values(
        Session(seed=7, ai="random", timeout_seconds=None, rule_config=RuleConfig(player_count=4)),
        cadence="change",
    )}
    view_keys = {key for _level, _seat, key, _value in display_fact_values(
        Session(seed=7, ai="random", timeout_seconds=None, rule_config=RuleConfig(player_count=4)),
        cadence="view",
    )}
    assert "distance_bonus" not in step_keys, (
        "整桌现算的距离表不许进每步采样（乘批长度后会把一次操作拖成秒级）"
    )
    assert "distance_bonus" in change_keys, (
        "按变化采样的那一档要在脏签名变了之后现算距离表（R10：批内换马立刻刷新）"
    )
    assert "distance_bonus" in view_keys, "按响应节奏的那一档仍要采它"
    assert step_keys <= change_keys <= view_keys, (
        "三档是包含关系："
        f"step={sorted(step_keys)} change={sorted(change_keys)} view={sorted(view_keys)}"
    )
    assert step_keys < view_keys, f"两档不是同一档：step={sorted(step_keys)}"
    for (level, key), spec in PAYLOAD_KEYS.items():
        if "fact" in spec.channels:
            assert spec.cadence in ("step", "change", "view"), (
                f"{level}.{key} 的采样节奏非法"
            )


def test_the_distance_bonus_fact_lands_on_the_record_that_changed_it() -> None:
    """距离读数**按变化采样**：批内换马 ⇒ 事实落在换马那条记录上（bug-batch 票 01 / R10）。

    报障：坐骑读数"延迟"——`distance_bonus` 挂在 `cadence="view"`（批尾），批内拿到 / 换掉
    一张马要等下一次响应才变。修法 = 新档 `cadence="change"`：每步采一次，但先用**廉价脏
    签名**判断"距离输入可能变了"，变了才整桌现算。**不许**塞进 `cadence="step"`（成本红线，
    上一条用例钉住）。

    判据（票面）：批内换马后，`display_facts` 里 `player.distance_bonus` 的 `seq` **落在换马
    那条记录**上，而不是批尾。采样点 = `Session.drive` 每步一次的同一个口
    （`Session.sample_display`），搬牌走引擎唯一搬牌口 `move_in_frame`。
    """
    from sgs.effects import locate
    from sgs.state import MoveReason

    session = Session(
        seed=12, ai="random", timeout_seconds=None, track_display=True,
        rule_config=RuleConfig(player_count=4),
    )
    engine = session.engine
    state = engine.state
    seat = 1
    horse = next(
        card_id
        for card_id, card in enumerate(session.pack.deck.cards)
        if card.type == "chitu" and locate(state, card_id).zone is Zone.DECK
    )
    before = len(session.display_facts)
    # 驱动里每步先采 `step` 档：它**不**采距离（老实现里距离只在批尾采，正是报障的形状）。
    session.sample_display(cadence="step")
    assert not [
        fact for fact in session.display_facts[before:] if fact["key"] == "distance_bonus"
    ], "距离表不许进每步的便宜档"

    engine.move_in_frame(
        None,
        (state.card(horse),),
        to_zone=ZoneRef(Zone.EQUIP, seat),
        reason=MoveReason.PUT,
        owner=seat,
    )
    moved_seq = engine.records[-1].seq
    # 换马那一步之后的那一拍（驱动里 `stop_when` 的同一次采样）。
    session.sample_display(cadence="change")

    facts = [
        fact for fact in session.display_facts[before:]
        if fact["key"] == "distance_bonus" and fact["seat"] == seat
    ]
    assert facts, "批内换马后距离读数要随这一批下发（不是等下一次响应）"
    assert facts[-1]["seq"] == moved_seq, (
        f"事实的 seq 要落在换马那条记录上（报障：批尾）：{facts[-1]} vs {moved_seq}"
    )
    assert facts[-1]["value"] == {"attack": -1, "defense": 0}, (
        f"值 = 投影现算的那份（攻马 −1）：{facts[-1]}"
    )

    # 批尾再走几条记录（驱动的 `view` 档那一拍）：同一份值不重复下发，事实也不许被挪到批尾。
    engine.add_marker(
        None, seat, name="探针", source_seat=seat, source_skill_id="hero.probe.marker"
    )
    tail_seq = engine.records[-1].seq
    session.sample_display(cadence="view")
    moved_facts = [
        fact for fact in session.display_facts[before:]
        if fact["key"] == "distance_bonus" and fact["seat"] == seat
    ]
    assert tail_seq > moved_seq, "前提：批尾确实又走了记录"
    assert [fact["seq"] for fact in moved_facts] == [moved_seq], (
        f"同值不重复下发，事实停在换马那条记录上：{moved_facts}"
    )


def test_a_derived_skill_change_announces_baobian_once() -> None:
    """体力跨阈值时用**来源技能**【豹变】公告（墨字 + 语音）；4→1 一跳只公告一次。

    判据面 = `Engine.announce_skill` 的同一条显示缓冲（与【咆哮】的只公告钩子同姿态）：
    不进记录流 / 不发 delta ⇒ 金录像不变；前端 `skill_events` 带中文名「豹变」，
    墨字与 `voice/豹变/夏侯霸_豹烈_*.mp3` 都按这一条播。
    """
    session = Session(
        seed=12,
        ai="random",
        timeout_seconds=None,
        track_display=True,
        rule_config=RuleConfig(player_count=4),
        my_hero="xiahouba",
    )
    engine = session.engine
    state = engine.state
    assert state.player(0).hero == "xiahouba", "前提：本人是夏侯霸"
    session.sample_display(cadence="step")
    before = len(engine.skill_activations)

    # 4 → 1（一跳跨三档）：只公告一次，落在体力变化那条记录上。
    state.player(0).hp = 1
    engine.add_marker(
        None, 0, name="探针", source_seat=0, source_skill_id="hero.probe.marker"
    )
    seq = engine.records[-1].seq
    session.sample_display(cadence="change")
    first = [
        activation
        for activation in engine.skill_activations[before:]
        if activation.skill_id == "hero.xiahouba.baobian"
    ]
    assert len(first) == 1, f"4→1 一跳只该有一条【豹变】公告：{first}"
    assert (first[0].seat, first[0].seq) == (0, seq)

    # 1 → 4（反向跨三档）：再公告一次。
    state.player(0).hp = 4
    engine.add_marker(
        None, 0, name="探针2", source_seat=0, source_skill_id="hero.probe.marker"
    )
    session.sample_display(cadence="change")
    both = [
        activation
        for activation in engine.skill_activations[before:]
        if activation.skill_id == "hero.xiahouba.baobian"
    ]
    assert len(both) == 2, f"回血跨阈值也要公告（获得 / 失去对称）：{both}"

    # 同一步再采一次（派生集不变）⇒ 不重复公告。
    session.sample_display(cadence="change")
    assert len(
        [
            activation
            for activation in engine.skill_activations[before:]
            if activation.skill_id == "hero.xiahouba.baobian"
        ]
    ) == 2

    # 事件通道带中文名（前端按它查墨字文本与语音索引）。
    from sgs_web import projection

    events = projection.skill_events_after(
        engine.records,
        after=seq - 1,
        state=state,
        activations=engine.skill_activations,
    )
    baobian = [
        event for event in events if event["skill_id"] == "hero.xiahouba.baobian"
    ]
    assert baobian and baobian[-1]["name"] == "豹变"
    assert baobian[-1]["hero"] == "夏侯霸"


def test_the_derived_skill_fact_lands_on_the_step_that_changes_it() -> None:
    """**视为拥有**的派生技能：过阈值的那一步之后马上下发 `skills` 显示事实。

    用户 2026-12-08 实机报障：回合外被打到 1 血，技能栏没有及时出现【神速】，等到自己的
    回合才出现。根因 = AI 的整回合是**一批**，而 `skills` 只走 `skill_gain` / `skill_lose`
    的"批首装终态"；派生技能的增减**没有 delta**，于是只能等批尾（下一问 = 自己的回合）
    的 commit。修法 = `("view","skills")` 另走 fact，脏签名 = 本人派生技能 id 集：体力变化
    那一步的采样就把它下发给前端（`applyDisplayFact` 的 `view` 落点整份替换）。
    """
    session = Session(
        seed=12,
        ai="random",
        timeout_seconds=None,
        track_display=True,
        rule_config=RuleConfig(player_count=4),
        my_hero="xiahouba",
    )
    engine = session.engine
    state = engine.state
    assert state.player(0).hero == "xiahouba", "前提：本人是夏侯霸"

    session.sample_display(cadence="step")
    before = len(session.display_facts)
    # 直接把体力改成 1（判据只读派生技能集，不认体力是怎么变的），再造一条记录当采样点。
    state.player(0).hp = 1
    engine.add_marker(
        None, 0, name="探针", source_seat=0, source_skill_id="hero.probe.marker"
    )
    seq = engine.records[-1].seq
    session.sample_display(cadence="change")

    facts = [
        fact for fact in session.display_facts[before:] if fact["key"] == "skills"
    ]
    assert facts, "体力过阈值后 `skills` 必须作为显示事实下发（不是等下一次 commit）"
    assert facts[-1]["scope"] == "view" and facts[-1]["seat"] is None
    assert facts[-1]["seq"] == seq, "事实落在体力变化那一步之后"
    ids = {entry["skill_id"] for entry in facts[-1]["value"]}
    assert "hero.xiahouba.shensu" in ids, "【神速】出现在这一份清单里"
    assert {"hero.xiahouba.baobian", "hero.xiahouba.taoxin"} <= ids

    # 同一步再采一次（派生集不变）⇒ 不重复下发。
    count = len(session.display_facts)
    session.sample_display(cadence="change")
    assert len(session.display_facts) == count, "签名没变就不该再追加 skills 事实"


def test_the_suppression_fact_lands_on_the_step_that_clears_it() -> None:
    """【铁骑】失效的**清空**也要在清空那一步下发 `skills` 显示事实（解票 2026-12-16）。

    用户实机报障：被界马超【铁骑】令非锁定技失效之后，技能按钮上的红色禁止图标在**回合
    结束之后**一直留着，直到下一次自己响应（= 下一次 `commitView`）才消失。

    根因与上面那条派生技能报障**同一个**：`("view","skills")` 这一格的**显示事实**通道
    只在**脏签名**变了之后才现算，而签名过去只回答"本人**派生**技能 id 集变了吗"——
    `Player.suppressed_skills` 的增删（含回合末的到期清理）不改派生集，于是批内这一步
    什么都不发，前端只能等下一次 commit。

    修法 = 脏签名改回答"**本人技能清单的三态变了吗**"：`resolve_instances` 含失效解析的
    （skill_id, 是否失效）集合。本用例走**产品写入口**（`Engine.suppress_skills` /
    `Engine.clear_suppression`，两条都真的落 `skill_suppress` delta）与**产品读口**
    （`build_skills` 那一份，事实的 `value` 就是它）。
    """
    from sgs.skills import JIE_TIEQI

    session = Session(
        seed=12,
        ai="random",
        timeout_seconds=None,
        track_display=True,
        rule_config=RuleConfig(player_count=2),
        my_hero="guanyu",
    )
    engine = session.engine
    wusheng = "hero.guanyu.wusheng"
    assert engine.state.player(0).hero == "guanyu", "前提：本人是关羽（武圣是非锁定技）"

    def state_of(value, skill_id: str) -> str:
        entries = {
            entry["skill_id"]: entry["state"]
            for entry in value
            if entry.get("skill_id") == skill_id
        }
        assert skill_id in entries, f"{skill_id} 不在技能清单里：{sorted(entries)}"
        return entries[skill_id]

    session.sample_display(cadence="view")  # 签名基线

    # ---- 失效：那一步就要把 state 刷成 suppressed ----
    before = len(session.display_facts)
    assert engine.suppress_skills(0, JIE_TIEQI) is True
    seq = engine.records[-1].seq
    session.sample_display(cadence="change")
    facts = [
        fact for fact in session.display_facts[before:] if fact["key"] == "skills"
    ]
    assert facts, "【铁骑】令技能失效之后 `skills` 必须作为显示事实下发（不是等下一次 commit）"
    assert facts[-1]["scope"] == "view" and facts[-1]["seat"] is None
    assert facts[-1]["seq"] == seq, "事实落在失效那一刻"
    assert state_of(facts[-1]["value"], wusheng) == "suppressed"

    # ---- 回合末清理：清空那一步同样要下发 ----
    before = len(session.display_facts)
    assert engine.clear_suppression(0, JIE_TIEQI) is True
    cleared = engine.records[-1].seq
    session.sample_display(cadence="change")
    facts = [
        fact for fact in session.display_facts[before:] if fact["key"] == "skills"
    ]
    assert facts, "失效解除之后 `skills` 必须再下发一次（禁止图标要当场消失）"
    assert facts[-1]["seq"] == cleared, "事实落在解除那一刻"
    assert state_of(facts[-1]["value"], wusheng) == "active", (
        "解除之后按钮区必须回到 active——报障的形状就是这里还停在 suppressed"
    )

    # 同一步再采一次（三态没变）⇒ 不重复下发。
    count = len(session.display_facts)
    session.sample_display(cadence="change")
    assert len(session.display_facts) == count, "签名没变就不该再追加 skills 事实"


def test_a_hp_max_change_is_applied_to_the_live_view_ceiling() -> None:
    """票 10 第 3 条（与票 14 共用的那一半）：体力上限变化逐条派生进 live view。

    `hp_max_change` 是**公开事实**（投影里本来就有 `players[].hp_max`），但前端以前没有这条
    分支 ⇒ 整批回放期间血条分母停在上一份快照值（spec §1 #1 的"开局就 5/5"是同一条缝）。
    票 10 落**前端**这一半，票 14 只加服务端 `setup` 底稿 + 删 `openingLiveView` 的倒推。

    记录来自**产品写入口**（`Engine.raise_hp_max` 推一条 `MAXLIFE` 帧，`support.positions.
    maxlife_engine`）；期望值取**引擎状态**（独立真源），不是"代码怎么写就怎么断"。
    """
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot
    from support.positions import M1_DECK_PROFILE, maxlife_engine

    engine = maxlife_engine()
    record = next(
        item
        for item in engine.records
        if getattr(item, "delta_type", None) == "hp_max_change"
    )
    live_hp_max = engine.state.player(record.seat).hp_max
    assert record.after == live_hp_max and record.before != record.after, (
        f"前置：上限真的变了（before={record.before} after={record.after}）"
    )
    session = SimpleNamespace(
        engine=engine, human_seat=0, pack=load_content_pack(deck_profile=M1_DECK_PROFILE)
    )
    snapshot = visible_snapshot(session)
    assert snapshot["players"][record.seat]["hp_max"] == live_hp_max, (
        "前置：投影与引擎同源"
    )
    # 底稿 = **变化之前**的那一份（只改上限这一格，其余字段原样）：这一批里上限还没落。
    before = json.loads(json.dumps(snapshot))
    before["players"][record.seat]["hp_max"] = record.before
    payload = _run_live_delta_probe({
        "base": {
            "session_id": "ticket-10-hpmax",
            "human_seat": session.human_seat,
            "cursor": record.seq,
            "pending": None,
            "skills": snapshot["players"][record.seat]["skills"],
            "snapshot": before,
        },
        "records": [visible_record(record, viewer=session.human_seat)],
    })
    frames = payload["frames"]
    assert len(frames) == 2, f"应有两帧（底稿 + 上限变化），实际 {len(frames)}"
    assert frames[0]["players"][str(record.seat)]["hp_max"] == record.before
    assert frames[1]["players"][str(record.seat)]["hp_max"] == live_hp_max, (
        "同一条记录之后血条分母就变了（不等 commitView）："
        f"{frames[1]['players'][str(record.seat)]}"
    )


# ---------------------------------------------------------------------------
# table-ux-overhaul 票 14：建局止于 GAME_START（L0 边界）+ 服务端开局底稿
# ---------------------------------------------------------------------------


def test_the_create_response_stops_at_the_end_of_game_start() -> None:
    """票 14 第 1 条（spec §1 #1 / §2 Q7）：**建局响应止于"游戏开始时"**。

    报障的形状是"init 没走完 AI 已经在操作"：建局响应原本一次给到**人类第一问**（8 人局
    实测 56 条记录，seq20–54 是 2 号位 AI 主公的整个第一回合、seq55 才是人类的 RESPOND）。
    驱动因此多一个暂停点——引擎的 ``_started`` 由假翻真、回合环还没起跑（``GAME_START``
    派发完）——建局响应停在那里，AI 的回合留给客户端**下一次取增量**（现有的 ``after``
    游标机制，零新增协议；顺序见 spec §2 Q7 的"init 的定义"）。

    判据是次序事实（`CODING_STANDARDS.md` §4）：整批里**没有一条** ``TURN_*`` 时机（回合环
    一条都没跑）、最后一条就是 ``GAME_START``；而紧接着那一次取增量（与真客户端走同一条
    ``advance_clock`` → ``view`` 路）把人类的第一个询问交出来。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    # sp5-mayunlu-panjun 票 01 / 02 把默认池加到 100 / 66：旧种子 12 的下一份增量不再停在
    # 人类询问上（停在了五谷暂停 / 还没轮到人），按同一条判据换种 ⇒ 13。
    # zhujun 票 01：朱儁进池 ⇒ 配将再变一次，种子 13 的下一份增量同样不再停在人类询问上；
    # 按**同一条判据**重扫 10–44（只换失效的那一颗，见上面那张换种记录）⇒ 14。
    # jie-shan-batch 票 01：界蔡文姬进池 ⇒ 种子 14 的建局批里多出了 L0 的加体力上限 / 回复事件
    #（某个游戏开始时的技能）⇒ 按同一条判据（建局响应 pending=None ∧ 最后一条时机 = GAME_START）
    # 从 1 起重扫 ⇒ 1；票 02：界邓艾进池后种子 1 又失效 ⇒ 同一条判据重扫 ⇒ 2。
    session = registry.create(
        {"player_count": 8, "ai": "heuristic", "seed": 2, "timeout_seconds": None}
    )
    body = registry.view(session, after=-1, logs_after=0)

    assert body["finished"] is False, "开局那一批不可能已终局"
    assert body["pending"] is None, "建局响应不许停在询问上（L0 边界之后、人类第一问之前）"
    timings = [
        record["timing"] for record in body["records"] if record.get("kind") == "timing"
    ]
    assert timings[-1] == "GAME_START", f"最后一条时机必须是 GAME_START：{timings}"
    assert [timing for timing in timings if timing.startswith("TURN_")] == [], (
        f"建局响应里不许有回合环的时机：{timings}"
    )
    assert body["records"][-1]["kind"] == "timing", (
        f"最后一条记录必须是那条 GAME_START 时机：{body['records'][-1].get('kind')}"
    )

    # 后续记录由客户端下一次取增量拉——与 HTTP GET 同一条路径（advance_clock → view）。
    registry.advance_clock(session)
    nxt = registry.view(session, after=body["cursor"], logs_after=body["log_seq"])
    assert nxt["cursor"] > body["cursor"], "AI 的第一回合真的落在下一份增量里"
    assert nxt["pending"] is not None, "下一份增量停在人类的第一个询问上"
    assert any(
        record.get("kind") == "timing" and record["timing"].startswith("TURN_")
        for record in nxt["records"]
    ), "回合环是在**下一份增量**里起跑的"


def test_the_create_response_carries_a_pre_game_setup_snapshot() -> None:
    """票 14 第 2 条：**开局底稿由服务端下发**（前端不再从 post-init 快照倒推）。

    底稿 = "发牌前"那一帧：座位 / 武将 / 技能 / 满体力 / 护甲 / 标记 / 手牌上限 / 武将块
    标签，手牌 0、各区空、无阶段无回合无询问。它由 ``Session.__init__`` 在 ``drive()``
    **之前**从 ``build_initial`` 的产物导出（``projection.py:setup_snapshot``），只在
    ``after < 0`` 那份视图里出现，**不进记录流**。

    期望值取自**独立真源**：武将数据表的基础体力上限（主公 +1 的公开规则），以及"发牌前
    与现在的差别"这条局面事实——不是拿服务端算出来的数再比一遍。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {"player_count": 8, "ai": "heuristic", "seed": 12, "timeout_seconds": None}
    )
    body = registry.view(session, after=-1, logs_after=0)
    setup = body["setup"]
    assert setup is not None and setup["players"], "建局响应必须带开局底稿"

    assert body["records"][0]["kind"] == "header", "前置：这一份是首屏那一次（after < 0）"
    assert "setup" not in registry.view(session, after=body["cursor"], logs_after=0), (
        "底稿只随 after < 0 下发：之后的每一份增量都不带这个键（不是 null）"
    )
    assert not [
        record for record in body["records"] if "setup" in json.dumps(record)
    ], "底稿不进记录流（回放逐字节不受影响）"

    assert setup["seat"] == session.human_seat
    assert setup["self_hand"] == [] and setup["discard"] == [] and setup["processing"] == []
    assert setup["deck_count"] == 0, "牌堆张数由首条 deck_shuffle 写回（底稿从 0 起）"
    assert setup["phase"] is None and setup["turn_seat"] is None
    assert setup["turn_extra"] is False and setup["round"] == 1

    for player in setup["players"]:
        seat = player["seat"]
        assert player["hand_count"] == 0, f"座位 {seat} 发牌前手牌为 0"
        assert player["hp"] == player["hp_max"], f"座位 {seat} 发牌前满体力"
        assert player["equip"] == [] and player["judge"] == [] and player["hero_zones"] == []
        assert player["markers"] == [], "发牌前没有标记"
        assert player["alive"] is True
        assert player["identity"] is None and player["identity_label"] is None, (
            "身份不在底稿里：identity_deal 那条记录才亮（本人 / 主公可见），"
            "底稿先给等于 t0 就把全场身份摆在桌上"
        )
        assert player["skills"], f"座位 {seat} 的详情技能清单要带（与 visible_snapshot 同源）"
        # 体力上限 = 该武将的基础值（主公 +1 是公开规则，由引擎在 build_initial 里加）。
        hero = hero_by_id(session.hero_assignments[seat])
        assert hero is not None
        lord = session.engine.state.player(seat).identity is Identity.LORD
        assert player["hp_max"] == hero.hp_max + (1 if lord else 0), (
            f"座位 {seat} 的 {hero.id} 基础上限 {hero.hp_max}"
            f"（主公 +1 = {lord}），实得 {player['hp_max']}"
        )
        # 票 10 刻意**没有**派生的两个字段：底稿必须补上（否则前端只能再猜一次）。
        assert isinstance(player["hand_limit"], int) and player["hand_limit"] >= player["hp"]
        assert player["hand_limit"] == body["snapshot"]["players"][seat]["hand_limit"], (
            "手牌上限是服务端派生量：这一局 GAME_START 没改体力，底稿与权威快照同源"
        )
        assert player["hero_tags"] == body["snapshot"]["players"][seat]["hero_tags"]

    # 底稿与权威快照的差别，正好是"发牌前 vs 发完牌"这条局面事实。
    assert body["snapshot"]["players"][session.human_seat]["hand_count"] > 0
    assert body["snapshot"]["deck_count"] > 0


def test_a_game_start_max_hp_change_does_not_leak_into_the_opening_frame() -> None:
    """票 14 第 3 条：开局批的 t0 显示**基础**体力上限（spec §1 #1 的真凶）。

    旧实现的 ``openingLiveView`` 从 post-init 快照倒推：``hp`` 写成 ``hp_max ?? hp``、
    ``hp_max`` **原样继承**，而 ``applyLiveDelta`` 当时没有 ``hp_max_change`` 分支 ⇒ 播到
    中间血条反而倒退。现在底稿是服务端的"发牌前"，上限逐条由 ``hp_max_change`` 抬。

    走**真实产出路径**（`CODING_STANDARDS.md` §6）：无名（自制包，基础上限 2）坐在 AI 座位，
    真引擎的「游戏开始时」【天成】连按三次"加体力上限"（启发式对效果行的估值 2.5 > 技能行
    2.0，故三次都选它），底稿 / 记录 / 权威快照全部由产品代码产出，前端跑真的 ``session.js``
    （``tests/support/live_delta_probe.mjs`` 的 ``openingLiveView`` + ``applyLiveDelta``，
    与 ``applyView`` / ``stepPlayback`` 同一条派生口）。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    session = Session(
        seed=7,
        player_count=2,
        ai="heuristic",
        human_seat=0,
        # 无名坐在**非人类**座位：它的三次【天成】展示由启发式当场答完（L0 里不问人类）。
        heroes=("guanyu", "wuming"),
        timeout_seconds=None,
        pause_after_game_start=True,
    )
    body = registry.view(session, after=-1, logs_after=0)
    seat = session.hero_assignments.index("wuming")
    assert seat != session.human_seat, "前置：无名在 AI 座位上（否则人类会被 L0 的展示问住）"
    assert body["pending"] is None, "前置：这一批停在 L0 边界"

    changes = [
        record for record in body["records"] if record.get("delta_type") == "hp_max_change"
    ]
    assert [record["seat"] for record in changes] == [seat] * 3, (
        f"【天成】三次都选「加体力上限」（启发式对效果行的估值更高）：{changes}"
    )
    assert [record["after"] for record in changes] == [3, 4, 5], (
        f"2 → 3 → 4 → 5 逐条抬（无名基础上限 2，无身份局不加主公那一点）：{changes}"
    )
    assert body["setup"]["players"][seat]["hp_max"] == 2, "底稿：基础上限"
    assert body["snapshot"]["players"][seat]["hp_max"] == 5, (
        "前置：权威快照是这一段跑完的终值——旧实现拿它倒推，t0 就会写成 5"
    )

    payload = _run_live_delta_probe(
        {"base": body, "records": body["records"], "opening": True}
    )
    frames = payload["frames"]
    ceilings = [frame["players"][str(seat)]["hp_max"] for frame in frames]
    assert ceilings[0] == 2, f"t0 的血条分母是基础上限，不是终值：{ceilings[0]}"
    assert ceilings == sorted(ceilings), f"回放期上限只增不减（不倒退回滚）：{ceilings}"
    assert ceilings[-1] == 5

    first_change = next(
        index
        for index, record in enumerate(body["records"])
        if record.get("delta_type") == "hp_max_change"
    )
    assert all(value == 2 for value in ceilings[: first_change + 1]), (
        f"第一条 hp_max_change 之前一帧都不许变：{ceilings[: first_change + 1]}"
    )
    for index, record in enumerate(body["records"]):
        if record.get("delta_type") != "hp_max_change":
            continue
        assert frames[index + 1]["players"][str(seat)]["hp_max"] == record["after"], (
            f"第 {index} 条记录之后上限就变成 {record['after']}（不等 commitView）"
        )


def test_hero_tags_cover_hand_limit_bonus_and_luoyi_without_touching_player_view() -> None:
    """B：手牌上限加式与【裸衣】画成武将块标签（显示层字段，不进 PlayerView）。

    三个座位各测一段：0 = 只有手牌上限加式（没有【裸衣】⇒ 不画它）、1 = 标准【裸衣】、
    2 = 界【裸衣】。**第 1 座必须是【裸衣】的持有者**——skill-display 票 01 起标签走
    ``BADGE_PROVIDERS`` 的 ``SELF`` 档，投影先看「(座位, 技能) 真在 resolve_instances 里」；
    "座位字段为真但该座位没有这条技能 ⇒ 不画"由
    ``test_a_self_badge_disappears_when_the_skill_stops_resolving`` 单独钉住。
    """
    from types import SimpleNamespace

    from sgs.state import PlayerView

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="zhenji"),
            SeatSpec(hp=4, hero="xuchu"),
            SeatSpec(hp=4, hero="jie_xuchu"),
        ],
        deck=tuple(range(40, 50)),
    )
    state.player(0).hand_limit_bonus = 1
    state.player(1).luoyi_active = True
    state.player(2).luoyi_until_next_turn = True
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    snapshot = visible_snapshot(session)

    assert snapshot["players"][0]["hero_tags"] == [
        {"tag": "hand_limit_bonus", "label": "手牌上限+1"}
    ]
    assert snapshot["players"][1]["hero_tags"] == [
        {"tag": "luoyi", "label": "裸衣"}
    ], "标准【裸衣】读 luoyi_active"
    assert snapshot["players"][2]["hero_tags"] == [
        {"tag": "luoyi", "label": "裸衣"}
    ], "界【裸衣】读 luoyi_until_next_turn"
    assert "hero_tags" not in PlayerView.model_fields, (
        "标签是网页显示字段，不能塞进 PlayerView（记录字节 / 金录像）"
    )


def test_the_permanent_bonus_tags_use_the_general_derived_channel() -> None:
    """票 03：永久手牌上限 / 永久攻击距离走**通用派生量**通道（不是 ``SkillDef.badge``）。

    三条判据：

    - 文案逐字：「手牌上限永久+N」/「攻击距离永久+N」（``tag`` = ``hand_limit_permanent_bonus``
      / ``attack_range_permanent_bonus``）；既有临时那条「手牌上限+N」一字不改；
    - 次序 = 临时 → 永久手牌 → 永久攻击 → 登记表产物（座位 2 三格同时非 0，三条并列）；
    - 两个新字段是**座位字段**、不进 ``PlayerView``（与「手牌上限+N」同一条纪律）。
    """
    from types import SimpleNamespace

    from sgs.state import PlayerView

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="zhenji"),
            SeatSpec(hp=4, hero="xuchu"),
            SeatSpec(hp=4, hero="daqiao"),
        ],
        deck=tuple(range(40, 50)),
    )
    state.player(0).hand_limit_bonus = 1
    state.player(1).permanent_hand_limit_bonus = 2
    state.player(2).hand_limit_bonus = 1
    state.player(2).permanent_hand_limit_bonus = 1
    state.player(2).attack_range_bonus = 1
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    snapshot = visible_snapshot(session)

    assert snapshot["players"][0]["hero_tags"] == [
        {"tag": "hand_limit_bonus", "label": "手牌上限+1"}
    ], "既有的临时档一字不改"
    assert snapshot["players"][1]["hero_tags"] == [
        {"tag": "hand_limit_permanent_bonus", "label": "手牌上限永久+2"}
    ], "永久手牌上限单独一条，编号沿用 +N 的写法"
    assert snapshot["players"][2]["hero_tags"] == [
        {"tag": "hand_limit_bonus", "label": "手牌上限+1"},
        {"tag": "hand_limit_permanent_bonus", "label": "手牌上限永久+1"},
        {"tag": "attack_range_permanent_bonus", "label": "攻击距离永久+1"},
    ], "次序 = 临时 → 永久手牌 → 永久攻击（登记表产物排在它们之后）"
    assert "permanent_hand_limit_bonus" not in PlayerView.model_fields
    assert "attack_range_bonus" not in PlayerView.model_fields, (
        "两条加式是座位显示字段，不能塞进 PlayerView（记录字节 / 金录像）"
    )


def test_the_term_hero_tags_carry_the_terms_table_explanation() -> None:
    """票 04 补口（spec §2.4）+ mo-realm 票 02：武将块的**魔境标签**带悬停解释。

    ``seat-view.js:fillHeroTags`` 只给带 ``description`` 的标签挂主题浮层宿主；魔境标签的
    ``hero_tags`` 载荷若只有 ``{tag, label}`` ⇒ 悬停到空白。判据走**真产出路径**
    （``visible_snapshot`` → ``players[].hero_tags``，与前端读的是同一份载荷），解释取自
    ``descriptions.json`` 的 ``terms`` 段（``display_term_description``，基础文案裁「本仓」
    注记），不手抄进投影、非空。**刻意读法**：基础术语表，不叠加
    ``session.skill_text_overlay``（读法说明住 ``projection._REALM_TERM_DESCRIPTIONS``）——
    开局页改过的术语解释在描述分段里生效，武将块标签的悬停仍给基础文案。

    mo-realm 票 02 起「幽思境」/「鸷烈境」是**同一条统一魔境标签**（``{tag: "realm"}``，
    带 ``realm_id`` / ``realm_order``）：旧的两条独立 tag（`in_realm` 布尔 + `zhelie`
    标记实例）已删，判据 = **引擎魔境槽** ``Player.realm_id``。
    """
    from types import SimpleNamespace

    from sgs.skills import MO_YOUSIJING
    from sgs.skills.hero_mo_guanyu import MO_ZHELIE

    from sgs_web.descriptions import display_term_description

    pack = load_content_pack(deck_profile="standard_108")

    # ① 幽思境 = 引擎魔境槽（写点 = `Engine.enter_realm` /【式微】的入境那一支）。
    realm_engine = Engine.from_state(
        build_state(
            pack=pack,
            seats=[SeatSpec(hp=4, hero="mo_caozhi"), SeatSpec(hp=4, hero="zhenji")],
            deck=tuple(range(40, 50)),
        ),
        seed=1,
    )
    assert realm_engine.enter_realm(None, 0, MO_YOUSIJING) is True
    realm_session = SimpleNamespace(engine=realm_engine, human_seat=0, pack=pack)
    realm_tags = {
        tag["tag"]: tag for tag in visible_snapshot(realm_session)["players"][0]["hero_tags"]
    }
    assert realm_tags["realm"] == {
        "tag": "realm",
        "label": "幽思境",
        "description": display_term_description("幽思境"),
        "realm_id": MO_YOUSIJING,
        "realm_order": 1,
    }
    assert realm_tags["realm"]["description"].strip(), (
        "悬停解释非空（前端据此挂主题浮层宿主）"
    )

    # ② 鸷烈境 = 同一个构造器、同一条 tag（登记在它的魔境效果 id 下、`SELF` 档的实例闸
    #    由引擎魔境槽产出的 `REALM` 实例兜住）。
    zhelie_engine = Engine.from_state(
        build_state(
            pack=pack,
            seats=[SeatSpec(hp=4, hero="mo_guanyu"), SeatSpec(hp=4, hero="zhenji")],
            deck=tuple(range(40, 50)),
        ),
        seed=1,
    )
    assert zhelie_engine.enter_realm(None, 0, MO_ZHELIE) is True
    zhelie_tags = {
        tag["tag"]: tag
        for tag in visible_snapshot(
            SimpleNamespace(engine=zhelie_engine, human_seat=0, pack=pack)
        )["players"][0]["hero_tags"]
    }
    assert zhelie_tags["realm"] == {
        "tag": "realm",
        "label": "鸷烈境",
        "description": display_term_description("鸷烈境"),
        "realm_id": MO_ZHELIE,
        "realm_order": 1,
    }
    assert zhelie_tags["realm"]["description"].strip(), (
        "悬停解释非空（前端据此挂主题浮层宿主）"
    )


def test_a_self_badge_disappears_when_the_skill_stops_resolving() -> None:
    """``SELF`` 档的标签只在技能**真在解析中**时下发（skill-display 票 01 的实例闸）。

    座位字段（``Player.luoyi_active``）仍是真的、一个字没清时，技能一旦**失去**
    （``Player.lost_skills``）或**失效**（``Player.suppressed_skills``）⇒ 该实例不在
    :func:`sgs.skills.resolve_instances` 里 ⇒ 标签自动不画、恢复后自动回来。这正是 06 票
    【父荫】要的"有效"判据（Q7④：不许依赖"锁定技今天不会被失效"这种巧合），也是
    **派生式**生命周期（spec §2 第 2 条 / A12：没有清除事件，每次投影重算）。

    判据走**真实产出路径**（``visible_snapshot`` 的 ``players[].hero_tags``），不直调内部；
    对照 = 同一局里**没有**这条技能的座位：它的作用域字段也置了位，但不该出现标签——
    ``SELF`` 档只画在持有者自己的座位。
    """
    from types import SimpleNamespace

    from sgs.state import SkillSuppression

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="xuchu"), SeatSpec(hp=4, hero="zhenji")],
        deck=tuple(range(40, 50)),
    )
    state.player(0).luoyi_active = True
    # 对照：哪怕引擎字段为真，没有【裸衣】的座位也不画它（SELF 档的"落座位"）。
    state.player(1).luoyi_active = True
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=1, pack=pack)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    assert hero_tags(0) == [{"tag": "luoyi", "label": "裸衣"}], (
        "前置：持有【裸衣】且作用域字段为真 ⇒ 标签在"
    )
    assert hero_tags(1) == [], "SELF 档只画在持有者自己的座位（甄姬没有【裸衣】）"

    # 失去：实例不再产出 ⇒ 标签消失（座位字段仍是真的，消失是**派生**的）。
    engine.state.player(0).lost_skills.append("hero.xuchu.luoyi")
    assert engine.state.player(0).luoyi_active is True, (
        "字段没被清——消失只由实例闸派生，不靠清除事件"
    )
    assert hero_tags(0) == [], "技能失去后标签必须自动不画"

    # 失效：实例还在、但被座位级谓词挡在解析之外 ⇒ 同样不画；作用域到期 ⇒ 自动回来。
    engine.state.player(0).lost_skills.clear()
    engine.state.player(0).suppressed_skills.append(
        SkillSuppression(skill_id="hero.jie_guanyu.yijue")
    )
    assert hero_tags(0) == [], "技能失效期间标签必须不画"
    engine.state.player(0).suppressed_skills.clear()
    assert hero_tags(0) == [{"tag": "luoyi", "label": "裸衣"}], (
        "失效可恢复 ⇒ 下一次投影里标签自动回来"
    )


def test_the_zhichi_badge_shows_only_while_the_skill_is_armed() -> None:
    """陈宫【智迟】的座位标签（yijiang-2011-chengong-masu 票 01；用户点名「智迟需要组件」）。

    判据走**真实产出路径**（``visible_snapshot`` 的 ``players[].hero_tags``）：生效中画
    「智迟」、未生效不画；"失去 / 失效"由 ``BadgeScope.SELF`` 的实例闸兜住（与【裸衣】同一
    条纪律），不靠清除事件。``BadgeKind`` 复用既有的 ``WINDOW``（闭集断言不变）。
    """
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=3, hp_max=3, hero="chengong"), SeatSpec()],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    assert hero_tags(0) == [], "未生效：整条不画"
    engine.state.player(0).zhichi_active = True
    assert hero_tags(0) == [{"tag": "zhichi", "label": "智迟"}], "生效中画在陈宫自己座位上"
    assert hero_tags(1) == [], "SELF 档只画在持有者自己的座位"

    engine.state.player(0).lost_skills.append("hero.chengong.zhichi")
    assert engine.state.player(0).zhichi_active is True, (
        "字段没被清——消失只由实例闸派生，不靠清除事件"
    )
    assert hero_tags(0) == [], "失去【智迟】后标签必须自动不画"

    engine.state.player(0).lost_skills.clear()
    engine.state.player(0).zhichi_active = False
    assert hero_tags(0) == [], "回合末清位之后同样不画"


def test_the_shejian_badge_shows_the_deck_top_with_points_and_a_card_face() -> None:
    """【舌剑】的座位标签 = 「舌剑：点数花色牌名」（qunying 票 05；用户 2026-11-22 签 Q2–Q4）。

    三条口径各一条判据：

    - **只在祢衡自己的出牌阶段里画**（用户 2026-11-22 第二轮裁定："牌堆顶的牌只是在祢衡的
      出牌阶段公开，所以这个组件在其他阶段都应该不显示"）：判据 = `is_own_play_phase`；
      技能失去 / 失效由 `SELF` 档的实例闸挡（派生式，没有清除事件）；
    - **带点数**（Q3）：「点数严格大于牌堆顶」是代价的判据，看不到点数就没法决定；
    - **悬浮卡面预览**（Q4）：载荷多带一个 `card`（`display.card_payload` 的形状），前端见到它
      就挂 `showCardPreview`（界面读法由 `ui_smoke.mjs` 的 `BADGE-01d` 钉）。

    牌堆空 ⇒ 不画（没有"牌堆顶"可画，fail-closed；不画空壳）。
    """
    from types import SimpleNamespace

    from sgs_web.display import RANK_TEXT, SUIT_LABELS

    pack = load_content_pack(deck_profile="standard_108")
    top = cards_of_type(pack, "indulgence")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="qunying_niheng"), SeatSpec()],
        deck=(top, *deck_excluding(pack, top)),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=1, pack=pack)

    def shejian_tags() -> list[dict]:
        tags = visible_snapshot(session)["players"][0]["hero_tags"]
        return [tag for tag in tags if tag["tag"] == "shejian"]

    card = state.card(top)
    face = SUIT_LABELS[card.suit]
    badge = shejian_tags()
    assert len(badge) == 1, "牌堆顶可画 ⇒ 恰好一条「舌剑」标签（对每个观战者一致）"
    expected = f"舌剑：{RANK_TEXT[card.rank]}{face['symbol']}{card.name}"
    assert badge[0]["label"] == expected, (
        "Q3：带点数（A/2…10/J/Q/K，与牌面文字同一套）"
    )
    assert "".join(part["text"] for part in badge[0]["parts"]) == badge[0]["label"], (
        "`parts` 的文本拼起来恒等于 `label`（前端有 parts 时只画 parts）"
    )
    tones = [part.get("tone") for part in badge[0]["parts"]]
    assert tones == [None, None, face["color"], None], (
        "花色符号那一带上红 / 黑（取 `SUIT_LABELS` 的唯一映射），其余段不上色"
    )
    assert badge[0]["card"]["card_id"] == top, "Q4：悬浮预览的牌面随载荷下发"
    assert badge[0]["card"]["display_name"] == card.name

    # 失去 / 失效技能 ⇒ 不画（SELF 档的实例闸，派生式、没有清除事件）。
    engine.state.player(0).lost_skills.append("hero.qunying_niheng.shejian")
    assert shejian_tags() == [], "技能失去后标签自动不画"
    engine.state.player(0).lost_skills.clear()
    assert shejian_tags(), "恢复后下一次投影里自动回来"

    # 牌堆空 ⇒ 不画（没有「牌堆顶」）。
    saved = list(state.deck)
    state.deck.clear()
    assert shejian_tags() == [], "牌堆空 ⇒ 不画空壳"
    state.deck.extend(saved)
    assert shejian_tags(), "牌堆回来 ⇒ 标签也回来"

    # 只在**自己的出牌阶段**里画（用户 2026-11-22 第二轮裁定）：别的阶段 / 别人的回合都不画。
    state.phase = Phase.FINISH
    assert shejian_tags() == [], "结束阶段不公开牌堆顶 ⇒ 不画"
    state.phase = Phase.PLAY
    state.turn_seat = 1
    assert shejian_tags() == [], "别人的出牌阶段不画（技能持有者不是回合角色）"
    state.turn_seat = 0
    assert shejian_tags(), "回到自己的出牌阶段 ⇒ 标签回来"


def test_the_qinzheng_badge_shows_the_game_long_used_or_played_count() -> None:
    """【勤政】的座位标签 = **本局**使用 / 打出张数（skill-display 票 03；spec §5 第 03 行）。

    三条口径各有一条判据：

    - **X = 0 也画**（spec §4 唯一的 fail-closed 例外）：它是玩家要看见的分母
      （"还差几张"），故开局一张都没用时标签就在；
    - **只数使用 + 打出**（``Player.used_or_played_ever`` 的两个写点，含当前这一张）：
      弃置 / 摸牌 / 判定走别的入口 ⇒ 纹丝不动；跨回合**不复位**（整局作用域）；
    - **不进协议载荷**：值由投影直接读 ``state``，``PlayerView`` 里没有这个键名
      （``tests/test_card_usage.py`` 那条断言仍绿，47 条金录像字节不变）。

    驱动走**真引擎入口**（``start_use`` / ``play_card`` / ``move_in_frame``），读口走**真产出
    路径**（``visible_snapshot`` → ``players[].hero_tags``），不在这里改字段装作发生过。
    """
    from types import SimpleNamespace

    from sgs.state import MoveReason, PlayerView

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    # 装备牌当"用掉不触发响应窗口"的牌（与 tests/test_hero_shiji_zhi.py 同一手法）。
    used = (
        cards_of_type(pack, "renwang_shield")
        + cards_of_type(pack, "chitu")
        + cards_of_type(pack, "dawan")
    )[:3]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=tuple(used), hero="luotong"),
            SeatSpec(hp=4, hero="zhenji"),
        ],
        deck=deck_excluding(pack, *used),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=11)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    assert hero_tags(0) == [{"tag": "qinzheng", "label": "勤政 0"}], (
        "开局一张都没用也要画（X = 0 是玩家要看见的分母——spec §4 唯一的 fail-closed 例外）"
    )
    assert hero_tags(1) == [], "SELF 档只画在骆统自己的座位（甄姬没有【勤政】）"

    def settle() -> None:
        run_queries(engine, [PassPlayer(), PassPlayer()], lambda e: not e.stack.frames)

    engine.start_use(state.card(used[0]), source=0, targets=())
    settle()
    assert hero_tags(0) == [{"tag": "qinzheng", "label": "勤政 1"}], "使用一张 ⇒ X = 1"

    engine.play_card(state.card(used[1]), source=0, timing=Timing.PLAY_DECLARE)
    settle()
    assert hero_tags(0) == [{"tag": "qinzheng", "label": "勤政 2"}], (
        "打出是另一个写点、同样 +1（两端互斥 ⇒ 一次动作恰好 +1）"
    )

    # 弃置 / 摸牌 / 判定走别的入口：计数一个都不许涨（标签只取引擎读口、不自己数）。
    engine.move_in_frame(
        None,
        state.refs((used[2],)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )
    engine.move_in_frame(
        None,
        state.refs((state.deck[0],)),
        to_zone=ZoneRef(Zone.HAND, 0),
        reason=MoveReason.DRAW,
        owner=0,
        actor=0,
    )
    engine.move_in_frame(
        None,
        state.refs((state.deck[0],)),
        to_zone=ZoneRef(Zone.PROCESSING),
        reason=MoveReason.JUDGE,
        owner=None,
    )
    assert hero_tags(0) == [{"tag": "qinzheng", "label": "勤政 2"}], (
        "弃置 / 摸牌 / 判定都不是使用或打出：X 不动"
    )

    # 跨回合：推进到下一个座位的第一回合开始，X 仍不回零（整局作用域、没有复位点）。
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.TURN_START) and e.state.turn_seat == 1,
    )
    assert engine.state.turn_seat == 1, "前置：回合确实换人了"
    assert hero_tags(0) == [{"tag": "qinzheng", "label": "勤政 2"}], (
        "跨回合不重置（作用域 = 整局；不在回合末的清除链里）"
    )

    # 载荷里没有键名：标签是投影直读 state 的派生显示，不是协议字段（A10）。
    snapshot = visible_snapshot(session)
    assert "used_or_played_ever" not in json.dumps(snapshot, ensure_ascii=False), (
        "整局张数不进网页协议载荷的任何一层（值是派生量，键名也不许出现）"
    )
    assert "used_or_played_ever" not in PlayerView.model_fields, (
        "PlayerView 那条断言仍绿：不进 AI 读面 / 记录流"
    )


SIZI = "hero.shi_zhonghui.sizi"
"""势钟会【肆恣】的全限定技能 id（bingshi-shi-zhonghui 票 09）。"""


def test_the_sizi_badge_shows_the_remaining_turns() -> None:
    """势钟会【肆恣】的座位标签「肆恣 X」（bingshi-shi-zhonghui 票 09；用户 Q18 点名要）。

    三条口径（票面 §4）：

    - **X = 剩余回合数**：发动时 = 选定的蓄力点数，之后每个回合末 -1；额外分支（发动时
      ``X > 体力``，Q2 A）成立时后缀「（额外）」；
    - **未激活不画**（与【裸衣】/【智迟】同一档，不是【勤政】/【武翊】的"含 0"例外）；
    - **公开 + 派生式**：回合数由公开的蓄力点消耗推出，标签画在**持有者**自己的座位上、
      别的查看者也看得见；刷新走既有的 ``("player", "hero_tags")`` fact 通道。

    判据走**真产出路径**（``visible_snapshot`` → ``players[].hero_tags``），不直调构造器；
    状态由技能自己的写口（``sgs.skills.active:_sizi_begin``，即 ``_sizi_effect`` 用的那一个）
    落下。
    """
    from types import SimpleNamespace

    from sgs.skills import CATALOG, BadgeKind, BadgeScope, sizi_window
    from sgs.skills.active import _sizi_begin
    from sgs.state import PlayerView

    from sgs_web.projection import BADGE_PROVIDERS, PAYLOAD_KEYS, visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="shi_zhonghui", hp=2, hp_max=4),
            SeatSpec(hp=4, hero="zhenji"),
        ],
        deck=deck_excluding(pack),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=11)
    owner = SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    observer = SimpleNamespace(engine=engine, human_seat=1, pack=pack)

    assert CATALOG[SIZI].badge is BadgeKind.WINDOW, "声明面：座位常驻标签"
    assert BADGE_PROVIDERS[SIZI][0][0] is BadgeScope.SELF, "SELF 档：画在持有者自己的座位上"

    def hero_tags(session, seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    assert hero_tags(owner, 0) == [], "未激活：整条不画（不是「肆恣 0」）"

    _sizi_begin(state, 0, 3)
    assert sizi_window(state, 0) == (3, True), "前置：X=3 > 体力 2 ⇒ 额外分支"
    assert hero_tags(owner, 0) == [{"tag": "sizi", "label": "肆恣 3（额外）"}]
    assert hero_tags(owner, 1) == [], "SELF 档只画在持有者座位上"
    assert hero_tags(observer, 0) == [{"tag": "sizi", "label": "肆恣 3（额外）"}], (
        "公开：别的座位也看得见（回合数由公开的蓄力点消耗推出）"
    )

    _sizi_begin(state, 0, 2)
    assert sizi_window(state, 0) == (2, False), "前置：X=2 不大于体力 2 ⇒ 没有额外分支"
    assert hero_tags(owner, 0) == [{"tag": "sizi", "label": "肆恣 2"}], "没有额外分支时不写后缀"

    # 刷新通道：`("player","hero_tags")` 是既有的 fact 键 ⇒ 标签随 `display_facts` 逐步骤刷新，
    # 不需要为本组件新加 delta（§3.11 第 ⑥ 条）。
    assert PAYLOAD_KEYS[("player", "hero_tags")].channels == ("fact",)
    assert "hero_tags" not in PlayerView.model_fields, "标签是网页显示字段，不进记录流"


def test_the_shanjia_badge_shows_the_remaining_discard_count() -> None:
    """曹纯【缮甲】的座位标签 = **此刻发动需要弃置几张**（caochun-jie-wolong 票 01）。

    用户口径逐字：「例如"缮甲：2"，表示缮甲需要弃置2张牌（不足则全弃）」⇒ X = max(0,
    3 − 本局装备区里失去过的牌数)。三条判据：

    - **X = 0 也画**（与【勤政】/【武翊】同一条 fail-closed 例外：它是玩家要看见的分母）；
    - **只数从装备区离开的牌**（框架票 00 的 ``Player.lost_equipment_ever``）：摸牌 / 使用
      手牌不动它，弃置 / 顶替 / 被拿走都 +1；跨回合**不复位**（整局作用域）；
    - **不进协议载荷**：``PlayerView`` 里没有这个键名。

    驱动走**真引擎入口**（``move_in_frame``），读口走**真产出路径**（``visible_snapshot``）。
    """
    from types import SimpleNamespace

    from sgs.state import MoveReason, PlayerView, Zone, ZoneRef

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    equips = (
        cards_of_type(pack, "renwang_shield")
        + cards_of_type(pack, "chitu")
        + cards_of_type(pack, "dawan")
    )[:3]
    spare = cards_of_type(pack, "crossbow")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(spare,), equip=tuple(equips), hero="caochun"),
            SeatSpec(hp=4, hero="zhenji"),
        ],
        deck=deck_excluding(pack, *equips, spare),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=11)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    assert hero_tags(0) == [{"tag": "shanjia", "label": "缮甲：3"}], (
        "开局一张装备都没失去 ⇒ X = 3（恒显，X 是分母）"
    )
    assert hero_tags(1) == [], "SELF 档只画在曹纯自己的座位（甄姬没有【缮甲】）"

    engine.move_in_frame(
        None,
        state.refs((equips[0],)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )
    assert hero_tags(0) == [{"tag": "shanjia", "label": "缮甲：2"}], "失去 1 张 ⇒ X = 2"

    engine.move_in_frame(
        None,
        state.refs((equips[1],)),
        to_zone=ZoneRef(Zone.HAND, 1),
        reason=MoveReason.PUT,
        owner=1,
    )
    assert hero_tags(0) == [{"tag": "shanjia", "label": "缮甲：1"}], (
        "被拿走（不是弃置）同样算失去：判据只看来源区"
    )

    engine.move_in_frame(
        None,
        state.refs((equips[2],)),
        to_zone=ZoneRef(Zone.EQUIP, 1),
        reason=MoveReason.PUT,
        owner=1,
    )
    assert hero_tags(0) == [{"tag": "shanjia", "label": "缮甲：0"}], (
        "跨座位置入另一个装备区也算离开（用户口径）；下限钳在 0"
    )

    # 进入装备区不动 X。
    engine.move_in_frame(
        None,
        state.refs((spare,)),
        to_zone=ZoneRef(Zone.EQUIP, 0),
        reason=MoveReason.PUT,
        owner=0,
    )
    assert hero_tags(0) == [{"tag": "shanjia", "label": "缮甲：0"}], "进入装备区不是失去"

    # 跨回合：推进到下一个座位的回合开始，X 仍不回零（整局作用域、没有复位点）。
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: ran_timing(e, Timing.TURN_START) and e.state.turn_seat == 1,
    )
    assert hero_tags(0) == [{"tag": "shanjia", "label": "缮甲：0"}], (
        "跨回合不重置（作用域 = 整局；不在回合末的清除链里）"
    )

    snapshot = visible_snapshot(session)
    assert "lost_equipment_ever" not in json.dumps(snapshot, ensure_ascii=False), (
        "整局计数不进网页协议载荷的任何一层（值是派生量，键名也不许出现）"
    )
    assert "lost_equipment_ever" not in PlayerView.model_fields


def test_both_jianying_declarations_share_one_badge() -> None:
    """两版【渐营】都挂 ``WINDOW``，且登记表里是**同一个**构造器（skill-display 票 04）。

    spec §5 第 04 行「渐营两版都挂」的**声明面**判据：OL 沮授那一条是裸 ``SkillDef``、
    界沮授移动版那一条是 ``ActiveSkill``（① 钩子 + ② 提供者住在同一条声明里），两族各写
    一份 ``badge``；登记表里两个 skill id 指向**同一个函数对象**——两条的读法逐字相同
    （同一个座位字段、同一个投影构造器），抄成两份就只会在改动时漂移。

    行为面由 ``test_the_jianying_badge_tracks_the_last_card_of_the_play_phase`` 与
    ``test_the_jianying_badge_omits_what_the_card_does_not_have`` 钉住；这一条只钉"两版
    都挂、且挂的是同一份"。
    """
    from sgs.skills import CATALOG, BadgeKind, BadgeScope

    from sgs_web.projection import BADGE_PROVIDERS

    for skill_id in (JIANYING, JIE_JIANYING):
        assert CATALOG[skill_id].badge is BadgeKind.WINDOW, (
            f"{skill_id} 没有声明座位常驻标签（两版都要挂）"
        )
        assert BADGE_PROVIDERS[skill_id][0][0] is BadgeScope.SELF, (
            f"{skill_id} 的标签画在**持有者自己的**座位上（不是目标座）"
        )
    assert (
        BADGE_PROVIDERS[JIANYING][0][1] is BADGE_PROVIDERS[JIE_JIANYING][0][1]
    ), (
        "两版必须共用同一个构造器（同一份读法，不许抄两份）"
    )


def test_the_jianying_badge_tracks_the_last_card_of_the_play_phase() -> None:
    """【渐营】的座位标签 = **本阶段上一张使用牌**的点数与花色（skill-display 票 04）。

    五条口径各一条断言（spec §5 第 04 行；Q7① 的用户原话「当我每用一张牌，就立刻更新为
    这张牌的点数、花色」）：

    - 出牌阶段一张都没用 ⇒ **整条不画**（fail-closed：记录为空不画空壳）；
    - 用 ♥7 ⇒ 立刻是这张；再用 ♠2 ⇒ **立刻**换成 ♠2，不是 ``play_phase_previous_card``
      的 ♥7——玩家要看的是"下一次使用时的比较基准" = ``play_phase_last_card``；
    - 出牌阶段结束 ⇒ 标签消失。引擎侧**没有任何清除事件**（记录还在座位上），消失纯由
      "本阶段"这个作用域派生（spec §2 第 2 条 / A12）；
    - 别人的回合里自己使用【无懈可击】既不写这条记录、也不画标签（写点与读点是**同一个**
      判据 ``is_own_play_phase``）；
    - ``parts`` 的拼接恒等于 ``label``（前端契约：有 ``parts`` 时只画 ``parts``）。

    驱动走**真引擎入口**（出牌阶段的 ``UseCard`` 候选 / 回合推进），读口走**真产出路径**
    （``visible_snapshot`` → ``players[].hero_tags``），不在这里改字段装作发生过。
    """
    from types import SimpleNamespace

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    # 花色 / 点数按**牌堆事实**挑：♥7 是无中生有（spec §4 载荷例子的那张）、♠2 是八卦阵
    # （装备牌 ⇒ 使用目标是自己、不另开响应窗口，驱动最省）。
    heart_seven = cards_of_type(pack, "ex_nihilo")[0]
    spade_two = cards_of_type(pack, "eight_diagrams")[0]
    nullify = cards_of_type(pack, "nullify")[0]
    other_trick = cards_of_type(pack, "ex_nihilo")[1]
    assert (pack.deck.cards[heart_seven].suit, pack.deck.cards[heart_seven].rank) == (
        Suit.HEART,
        7,
    )
    assert (pack.deck.cards[spade_two].suit, pack.deck.cards[spade_two].rank) == (
        Suit.SPADE,
        2,
    )
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="jie_jushou_mobile", hand=(heart_seven, spade_two, nullify)),
            SeatSpec(hero="zhenji", hand=(other_trick,)),
        ],
        deck=deck_excluding(pack, heart_seven, spade_two, nullify, other_trick),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=11)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int = 0) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    def play(card_id: int) -> None:
        """出牌阶段使用指定的那一张，并结算到"出牌阶段又空闲"。"""
        query = engine.pending
        for _ in range(400):
            if query is not None:
                break
            engine._step()
            query = engine.pending
        assert query is not None and query.kind == QueryKind.PLAY_PHASE, (
            "前置：此刻该停在出牌阶段的空闲询问"
        )
        engine.submit(
            next(
                action
                for action in query.legal_actions
                if isinstance(action, UseCard) and action.card.card_id == card_id
            )
        )
        run_queries(
            engine,
            [PassPlayer(), PassPlayer()],
            lambda e: not e.stack.frames
            and e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE,
        )

    def assert_parts_add_up(tag: dict) -> None:
        assert "".join(part["text"] for part in tag["parts"]) == tag["label"], (
            "parts 的拼接必须等于 label（前端有 parts 时只画 parts，多一份就会翻倍）"
        )

    assert hero_tags() == [], (
        "出牌阶段一张都没用 ⇒ 记录为空 ⇒ 整条标签不画（fail-closed，不画空壳）"
    )
    assert hero_tags(1) == [], "SELF 档只画在持有者自己的座位（甄姬没有【渐营】）"

    play(heart_seven)
    tag = hero_tags()
    assert tag == [
        {
            "tag": "jianying",
            "label": "渐营 ♥7",
            "parts": [
                {"text": "渐营 "},
                {"text": "♥", "tone": "red"},
                {"text": "7"},
            ],
        }
    ], "使用 ♥7 ⇒ 立刻显示这张的点数与花色（spec §4 的载荷例子）"
    assert_parts_add_up(tag[0])

    play(spade_two)
    tag = hero_tags()
    assert tag == [
        {
            "tag": "jianying",
            "label": "渐营 ♠2",
            "parts": [
                {"text": "渐营 "},
                {"text": "♠", "tone": "black"},
                {"text": "2"},
            ],
        }
    ], "再用 ♠2 ⇒ 立刻换成本阶段**最后**一张（不是 previous 的 ♥7）"
    assert_parts_add_up(tag[0])

    # 出牌阶段结束：记录**还在**引擎侧（没有清除事件），标签只由"本阶段"派生而消失。
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: e.state.phase is Phase.DISCARD,
    )
    assert engine.state.player(0).play_phase_last_card is not None, (
        "前置：引擎侧那条记录没有被清（派生式生命周期，不许新增清除事件）"
    )
    assert hero_tags() == [], "出牌阶段结束 ⇒ 标签消失（A12：下一次投影自动不画）"

    class _DeclaresNullify:
        """座位 0 在**别人的**回合里唯一一次无懈窗口中使用真【无懈可击】。"""

        def __init__(self) -> None:
            self.done = False

        def respond(self, query):  # noqa: ANN001 - 与 Participant 协议一致
            if (
                not self.done
                and query.kind == QueryKind.RESPOND
                and query.cause is WindowCause.NULLIFY
                and query.actor == 0
            ):
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.card_id == nullify:
                        self.done = True
                        return action
            return PassPlayer().respond(query)

    declared = _DeclaresNullify()
    run_queries(
        engine,
        [declared, _PlaysTheTrick("ex_nihilo")],
        lambda e: declared.done and not e.stack.frames and e.pending is not None,
    )
    assert engine.state.turn_seat == 1, "前置：已经推进到**别人的**回合"
    assert declared.done, "前置：【无懈可击】真的使用出去了（不是碰巧没有窗口）"
    assert engine.state.player(0).play_phase_last_card.card_id == spade_two, (
        "别人的回合里使用【无懈可击】不写这条记录（写点判据 = 自己的出牌阶段）"
    )
    assert hero_tags() == [], "别人的回合里，记录陈旧也不画（标签只在「本阶段」内出现）"


def test_the_jianying_badge_omits_what_the_card_does_not_have() -> None:
    """缺哪项不写哪项，两项都缺只写「渐营」且**没有** ``parts``（skill-display 票 04）。

    Q7① 的逐字口径：「缺点数不写点数、缺花色不写花色；两项都缺只写『渐营』」，而 ``parts``
    **只在花色存在时**出现——花色要上色、点数从来不上色（Q14″A：只在需要上色时带）。

    主驱动是**引擎真会产出的**那一形态：【丈八蛇矛】两张手牌当【杀】是**多源转化**，规则
    §16.3 把它的牌面钉成"花色恒无、点数恒无" ⇒ 标签只能是 ``渐营``。后面两段补 Q7① 的
    另外两支（只缺一项）：它们**不由本引擎产出**（多源恒缺两样、单源恒继承两样），但读法
    必须全函数，故用引擎自己的 :func:`~sgs.skills.transformed_card` / :class:`CardRef` 造
    牌面、仍然走**真产出路径**（``visible_snapshot`` → ``players[].hero_tags``）。
    """
    from types import SimpleNamespace

    from sgs.skills import transformed_card
    from sgs.state import CardRef

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    spear = cards_of_type(pack, "serpent_spear")[0]
    first, second = cards_of_type(pack, "peach")[:2]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="jie_jushou_mobile", hand=(first, second), equip=(spear,), hp=4),
            SeatSpec(hero="zhenji", hp=4),
        ],
        deck=deck_excluding(pack, spear, first, second),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=37)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags() -> list[dict]:
        return visible_snapshot(session)["players"][0]["hero_tags"]

    query = engine.pending
    for _ in range(400):
        if query is not None:
            break
        engine._step()
        query = engine.pending
    assert query is not None and query.kind == QueryKind.PLAY_PHASE, (
        "前置：停在出牌阶段的空闲询问"
    )
    steps = query.transform_preactivations["equip.serpent_spear"]
    engine.submit(
        ActivateSkill(
            skill_id="equip.serpent_spear",
            picks=(first, second),
            choices=(steps[1].pool[0].options[0],),
            answers_seq=query.seq,
        )
    )
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: not e.stack.frames
        and e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE,
    )

    converted = engine.state.player(0).play_phase_last_card
    assert converted is not None, "前置：本阶段真的记下了这张转化牌"
    assert converted.suit is None and converted.rank is None, (
        "前置：多源转化牌的花色与点数都缺（规则 §16.3 的'多源恒无'）"
    )
    tags = hero_tags()
    assert tags == [{"tag": "jianying", "label": "渐营"}], (
        "两项都缺 ⇒ 只写技能名（fail-closed 的边界：不画'渐营 undefined'）"
    )
    assert "parts" not in tags[0], "没有花色就不带 parts（Q14″A：只在需要上色时出现）"

    live = engine.state

    def tags_for(card: CardRef) -> list[dict]:
        live.player(0).play_phase_last_card = card
        return hero_tags()

    only_suit = transformed_card(live, (first, second), "slash", suit="heart")
    assert (only_suit.suit, only_suit.rank) == ("heart", None), (
        "前置：多源 + 指定花色 ⇒ 有花色、无点数"
    )
    assert tags_for(only_suit) == [
        {
            "tag": "jianying",
            "label": "渐营 ♥",
            "parts": [{"text": "渐营 "}, {"text": "♥", "tone": "red"}],
        }
    ], "缺点数 ⇒ 只写花色（花色段照旧上色，没有空点数段）"

    only_rank = CardRef(card_id=-1, type="slash", name="杀", suit=None, rank=7)
    assert tags_for(only_rank) == [{"tag": "jianying", "label": "渐营 7"}], (
        "缺花色 ⇒ 只写点数，且没有 parts（点数从来不上色）"
    )


BOTU = "hero.jie_lvmeng.botu"
"""界吕蒙【博图】的全限定技能 id（与 ``sgs.skills.phase_body.JIE_BOTU`` 同一个字符串）。"""


def test_the_botu_badge_lists_the_discard_suits_of_this_turn() -> None:
    """【博图】的座位标签 = **本回合置入弃牌堆的牌出现过的花色**（skill-display 票 05）。

    spec §5 第 05 行 / A3 的几条口径各有一条断言：

    - 本回合还没有牌进弃牌堆 ⇒ **整条不画**（fail-closed：集合空不画空壳）；
    - 弃一张 ♥ ⇒ ``博图 ♥``。那张 ♥ 由**对手**丢出：弃牌堆是**全场级**事实
      （``GameState.discard_suits_this_turn`` 不分座位、不分来源，牌面写的就是"本回合
      置入弃牌堆的牌"），但标签只画在**持有【博图】的座位**（``BadgeScope.SELF``）；
    - 同花色再来一张 ⇒ **不重复**（去重是引擎写点 ``note_discard_suits`` 的纪律，投影只取
      不判）；再弃一张 ♠ ⇒ ``博图 ♥♠``，顺序 = **引擎存储序（首次出现序）**，投影不排序；
    - 回合切换 ⇒ 标签消失：引擎在 ``TURN_START`` 清空这一格，投影下一次重算就自然不画
      （spec §2 第 2 条 / A12：没有清除事件）；
    - **额外回合**的回合起点同样清空（作用域 = 一个回合，不是一轮）：【博图】真的发动出
      一个额外回合之后，标签照样在额外回合的起点消失。

    驱动走**真引擎路径**（搬牌原语 ``Engine.move_in_frame`` 把牌置入弃牌堆、回合环推进、
    回合末真发动【博图】），读口走**真产出路径**（``visible_snapshot`` →
    ``players[].hero_tags``），不在这里改字段装作发生过。``parts`` 的上色口径由
    ``test_the_botu_badge_paints_each_suit_by_the_shared_suit_table`` 钉住，本条只看文本。
    """
    from types import SimpleNamespace

    from sgs.state import MoveReason

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    heart_seven = cards_of_type(pack, "ex_nihilo")[0]
    assert (pack.deck.cards[heart_seven].suit, pack.deck.cards[heart_seven].rank) == (
        Suit.HEART,
        7,
    ), "前置：第一张 ♥ 就是 spec §4 载荷例子的那张真【无中生有】♥7"
    taken = {heart_seven}

    def card_of(suit: Suit) -> int:
        """牌堆里第一张该花色（牌面事实 ⇒ 断言的花色符号是数据决定的，不是写死的）。"""
        card_id = next(
            index
            for index, card in enumerate(pack.deck.cards)
            if card.suit is suit and index not in taken
        )
        taken.add(card_id)
        return card_id

    opponent_heart = card_of(Suit.HEART)
    spade = card_of(Suit.SPADE)
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="jie_lvmeng", hand=(heart_seven, spade)),
            SeatSpec(hero="zhenji", hand=(opponent_heart,)),
        ],
        deck=deck_excluding(pack, heart_seven, spade, opponent_heart),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int = 0) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    def labels(seat: int = 0) -> list[str]:
        return [tag["label"] for tag in hero_tags(seat)]

    def turn_starts(e) -> list:  # noqa: ANN001 - 只做记录流的判据读取
        return [
            record.actor
            for record in e.records
            if record.kind == "timing" and record.timing is Timing.TURN_START
        ]

    def discard_from_hand(card_id: int, by_seat: int) -> None:
        engine.move_in_frame(
            None,
            engine.state.refs((card_id,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=by_seat,
        )

    query = engine.pending
    for _ in range(400):
        if query is not None:
            break
        engine._step()
        query = engine.pending
    assert query is not None and query.kind == QueryKind.PLAY_PHASE, (
        "前置：停在出牌阶段的空闲询问（该回合已经真的开始）"
    )

    assert hero_tags() == [], "本回合还没有牌进弃牌堆 ⇒ 整条不画（fail-closed，不画空壳）"
    assert engine.state.discard_suits_this_turn == [], "前置：引擎侧读口也是空集"

    discard_from_hand(opponent_heart, 1)
    assert [tag["tag"] for tag in hero_tags()] == ["botu"], "有花色 ⇒ 画一条 botu 标签"
    assert labels() == ["博图 ♥"], (
        "弃牌堆是**全场级**事实：对手丢的 ♥ 也画在【博图】的武将块上（牌面不限来源 / 座位）"
    )
    assert hero_tags(1) == [], "SELF 档只画在持有【博图】的座位（甄姬自己的武将块上没有）"

    discard_from_hand(heart_seven, 0)
    assert labels() == ["博图 ♥"], (
        "同花色再来一张 ⇒ **不重复**显示（去重是引擎写点 note_discard_suits 的纪律）"
    )
    assert engine.state.discard_suits_this_turn == ["heart"], (
        "前置：存储侧确实只有一份 ♥（投影不改写、不排序）"
    )

    discard_from_hand(spade, 0)
    assert labels() == ["博图 ♥♠"], "按**首次出现序**：♥ 先出现、♠ 后出现"

    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: len(turn_starts(e)) >= 2 and e.state.turn_seat == 1,
    )
    assert engine.state.discard_suits_this_turn == [], (
        "回合切换 ⇒ 引擎在下一个回合的 TURN_START 清空「本回合置入弃牌堆的牌」"
    )
    assert labels() == [], "回合切换 ⇒ 标签消失（派生式：下一次投影自动不画，没有清除事件）"

    # 座位 0 的第二个自然回合：重新凑齐四种花色，为「额外回合也复位」准备局面。
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: len(turn_starts(e)) >= 3 and e.state.turn_seat == 0,
    )
    assert engine.state.turn_extra is False, "前置：这是座位 0 的**自然**回合（不是额外回合）"
    assert labels() == [], "新回合起点清空之后依旧不画（不继承上一个回合的花色）"

    for suit in (Suit.HEART, Suit.SPADE, Suit.CLUB, Suit.DIAMOND):
        from_deck = next(
            card_id
            for card_id in engine.state.deck
            if engine.state.card(card_id).suit == suit
        )
        engine.move_in_frame(
            None,
            engine.state.refs((from_deck,)),
            to_zone=ZoneRef(Zone.DISCARD),
            # 来源 = 牌堆、不经手牌：牌面只写"本回合置入弃牌堆的牌"
            # （`06`（§5「程序化约定与偏离一手」）的裁定）。
            reason=MoveReason.LOSE,
            owner=None,
        )
    assert engine.state.discard_suits_this_turn == [
        "heart",
        "spade",
        "club",
        "diamond",
    ], "前置：四花色按置入顺序记下（引擎存储序）"
    assert labels() == ["博图 ♥♠♣♦"], "四色齐 ⇒ 四段全画（按存储序，不按花色枚举序）"

    class _ActivatesBotu:
        """座位 0 在回合末见到【博图】就发动——只为把**额外回合**的回合边界走一遍。"""

        def __init__(self) -> None:
            self.activated = False
            self.labels_at_query: list[str] = []

        def respond(self, query):  # noqa: ANN001 - 与 Participant 协议一致
            if (
                not self.activated
                and query.kind == QueryKind.SKILL_ACTIVATION
                and query.actor == 0
            ):
                for action in query.legal_actions:
                    if isinstance(action, ActivateSkill) and action.skill_id == BOTU:
                        self.activated = True
                        self.labels_at_query = labels()
                        return action
            return PassPlayer().respond(query)

    driver = _ActivatesBotu()
    run_queries(
        engine,
        [driver, PassPlayer()],
        lambda e: e.state.turn_extra and len(turn_starts(e)) >= 4,
    )
    assert driver.activated, "前置：【博图】真的发动了（四色齐 ∧ 本轮次数未满）"
    assert driver.labels_at_query == ["博图 ♥♠♣♦"], (
        "前置：回合末发起【博图】时标签仍在（判据满足的那一刻确实画着四色）"
    )
    assert engine.state.turn_extra is True, "前置：当前正是**额外回合**（同一座位连着第二个回合）"
    assert engine.state.discard_suits_this_turn == [], (
        "额外回合的 TURN_START 同样清空（作用域 = 一个回合，不是一轮）"
    )
    assert labels() == [], "额外回合切换 ⇒ 标签同样消失（A3 的「含额外回合」）"


def test_the_botu_badge_paints_each_suit_by_the_shared_suit_table() -> None:
    """【博图】的每一段花色都按 `display.SUIT_LABELS` 上色（skill-display 票 05 / A9）。

    三条口径：

    - **顺序 = 引擎存储序（首次出现序）**，**不**排序：四张牌按 ♠ → ♥ → ♦ → ♣ 置入
      弃牌堆，故 ``parts`` 的符号序也是 ♠♥♦♣（与花色枚举序 ♥♦♠♣、字母序都不同——排序或
      换成"花色枚举序"这条断言立刻变红）。票面明写"不要在本票里给
      ``discard_suits_this_turn`` 排序"：那会动到【博图】自己的判据之外的读取方。
    - **符号与红黑取唯一映射** ``sgs_web.display.SUIT_LABELS``（``projection.py`` 里没有
      第二份花色表）：每段的 ``text`` / ``tone`` 逐色等于 ``SUIT_LABELS[花色]`` 的
      ``symbol`` / ``color``；``tone`` 只可能是 ``red`` / ``black``（前端契约）。
    - **拼接恒等于 ``label``**（前端有 ``parts`` 时只画 ``parts``，再画一遍就翻倍）。

    独立于实现的红黑口径另给一条：♥ / ♦ 红、♠ / ♣ 黑（规则的花色颜色），断言字面序列
    ``black,red,red,black``——不用 ``SUIT_LABELS`` 重算也能红。
    """
    from types import SimpleNamespace

    from sgs.state import MoveReason

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="jie_lvmeng"), SeatSpec(hero="zhenji")],
        deck=deck_excluding(pack),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    query = engine.pending
    for _ in range(400):
        if query is not None:
            break
        engine._step()
        query = engine.pending
    assert query is not None and query.kind == QueryKind.PLAY_PHASE, (
        "前置：停在出牌阶段的空闲询问"
    )

    # 置入序 = ♠ → ♥ → ♦ → ♣（与 Suit 枚举序 ♥♦♠♣ 不同 ⇒ 排序会被抓到）。
    for suit in (Suit.SPADE, Suit.HEART, Suit.DIAMOND, Suit.CLUB):
        card_id = next(
            card_id
            for card_id in engine.state.deck
            if engine.state.card(card_id).suit == suit
        )
        engine.move_in_frame(
            None,
            engine.state.refs((card_id,)),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.LOSE,
            owner=None,
        )

    stored = engine.state.discard_suits_this_turn
    assert stored == ["spade", "heart", "diamond", "club"], (
        f"前置：存储序 = 置入序（首次出现序），不是花色枚举序：{stored}"
    )

    tags = visible_snapshot(session)["players"][0]["hero_tags"]
    assert [tag["tag"] for tag in tags] == ["botu"], "前置：只画一条【博图】标签"
    tag = tags[0]
    assert tag["label"] == "博图 ♠♥♦♣", "label 是同一句话的纯文本"
    assert [part["text"] for part in tag["parts"]][0] == "博图 ", (
        "首段是技能名 + 一个尾空格（拼接才不会粘在一起）"
    )

    suit_parts = tag["parts"][1:]
    assert len(suit_parts) == len(stored) == 4, "一色一段，不多不少"
    assert [part["text"] for part in suit_parts] == [
        SUIT_LABELS[suit]["symbol"] for suit in stored
    ], "符号按存储序逐色取 SUIT_LABELS（唯一映射）"
    assert [part["tone"] for part in suit_parts] == [
        SUIT_LABELS[suit]["color"] for suit in stored
    ], "红黑按存储序逐色取 SUIT_LABELS（唯一映射）"
    assert [part["tone"] for part in suit_parts] == ["black", "red", "red", "black"], (
        "独立口径：♠ / ♣ 黑、♥ / ♦ 红（规则的花色颜色，不是按枚举序）"
    )
    assert set(part["tone"] for part in suit_parts) <= {"red", "black"}, (
        "tone 只取 red / black（前端 hero-tag-part 只认这两个类）"
    )
    assert "".join(part["text"] for part in tag["parts"]) == tag["label"], (
        "parts 的拼接必须等于 label（有 parts 时只画 parts，多一份就会翻倍）"
    )


def test_the_fuyin_badge_disappears_once_the_skill_fires_this_turn() -> None:
    """【父荫】的座位标签：本回合**没发动过**时画「父荫」，一发动就消失（skill-display 票 06）。

    spec §5 第 06 行 / Q7④ / A4 的几条口径各有一条断言：

    - **开局就画**：``skill_used_this_turn`` 为假 ⇒ ``{"tag": "fuyin", "label": "父荫"}``；
    - **发动后立刻消失**：诸葛瞻成为一张【杀】的目标且条件成立（手牌数不大于使用者）⇒
      ``fuyin_effect`` 落"本回合已用"位 ⇒ **同一次投影**里标签就不再下发。中间没有清除
      事件，消失是每次投影重算出来的（spec §2 第 2 条 / A12）；
    - **下一个回合重新出现**：``_clear_turn_effects`` 在回合末清掉这一位 ⇒ 下一回合的
      ``TURN_START`` 起标签自动回来（作用域 = 一个回合）；
    - **只写技能名**：载荷恰好 ``tag`` / ``label`` 两键，**没有** ``parts``（Q7⑥：布尔类
      标签只写技能名、不写效果；Q14″A：``parts`` 只在需要上色时出现）。

    驱动走**真引擎路径**（出牌阶段使用【杀】→ 目标派发 → 回合末清理），读口走**真产出路径**
    （``visible_snapshot`` → ``players[].hero_tags``）。座位 0 = 诸葛瞻且**先手是攻击者**
    （``first_seat=1``）：诸葛瞻手里 0 张、使用者出完【杀】还剩 2 张 ⇒ 条件「手牌数不大于
    使用者」真的成立（0 ≤ 2），不是靠"掉血没发生"猜出来的。
    """
    from types import SimpleNamespace

    from sgs.data import RuleConfig
    from sgs.skills import skill_used_this_turn

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    slash = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="zhugezhan", hp=3, hp_max=3),
            SeatSpec(hand=(slash,)),
        ],
        deck=tuple(card_id for card_id in range(60, 108) if card_id != slash),
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    engine = Engine.from_state(state, seed=7)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    class _PlaysFirstSlash:
        """出牌阶段打第一张【杀】，然后结束阶段——只为把真目标派发走一遍。"""

        def __init__(self) -> None:
            self.played = False

        def respond(self, query):  # noqa: ANN001 - 与 Participant 协议一致
            # `PlayPhaseQuery.kind` 是裸字面量 ``"PLAY_PHASE"``（不是 ``QueryKind`` 成员）。
            if query.kind == "PLAY_PHASE":
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "slash":
                        self.played = True
                        return action
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, EndPhase)
                )
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]

    attacker = _PlaysFirstSlash()

    def hero_tags(seat: int = 0) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    def turn_starts() -> list[int | None]:
        return [
            record.actor
            for record in engine.records
            if record.kind == "timing" and record.timing is Timing.TURN_START
        ]

    assert hero_tags() == [{"tag": "fuyin", "label": "父荫"}], (
        "前置：本回合还没发动过 ⇒ 诸葛瞻的武将块上常驻「父荫」"
    )
    assert "parts" not in hero_tags()[0], (
        "布尔类标签只写技能名（Q7⑥），不需要上色 ⇒ 不带 parts（Q14″A）"
    )

    run_queries(
        engine,
        [PassPlayer(), attacker],
        lambda e: skill_used_this_turn(e.state, 0, "hero.zhugezhan.fuyin"),
    )
    assert attacker.played, "前置：攻击者真的在出牌阶段打出了【杀】"
    assert engine.state.player(0).hp == 3, (
        "前置：【父荫】真的生效了（这张【杀】被标成对你无效，没有掉体力）"
    )
    assert hero_tags() == [], "发动后**立刻**消失：同一次投影里就已经不画（没有清除事件）"

    before = len(turn_starts())
    run_queries(
        engine,
        [PassPlayer(), attacker],
        lambda e: len(turn_starts()) > before,
    )
    assert engine.state.turn_seat == 0, "前置：确实进入了下一个回合（座位 0 的 TURN_START）"
    assert not skill_used_this_turn(engine.state, 0, "hero.zhugezhan.fuyin"), (
        "前置：回合末的 _clear_turn_effects 清掉了「本回合已用」位"
    )
    assert hero_tags() == [{"tag": "fuyin", "label": "父荫"}], (
        "下一个回合起点 ⇒ 标签重新出现（作用域 = 一个回合）"
    )


def test_the_fuyin_badge_needs_a_live_skill_instance() -> None:
    """Q7④ 的「有效」判据 = 实例是否真在解析中（skill-display 票 06）。

    本票用**"把【父荫】从实例里移除"**（``Player.lost_skills``）这条手法，不用座位级失效
    谓词：今天唯一的 ``SkillSuppressionPredicate.ALL_NON_LOCKED`` 只挡**非锁定技**
    （``catalog.py``），而【父荫】是锁定技 ⇒ 它挡不住。票面（§3）把这条列为"以后会有锁定技
    失效"的**预埋断言**：手段换了，判据仍是"实例不在 :func:`sgs.skills.resolve_instances`
    里 ⇒ 标签必须消失"，与将来那种失效效果命中同一个闸。

    两段：

    - **失去 ⇒ 立刻不画**：``resolve_instances()`` 里没有 ``(0, FUYIN)`` ⇒ ``SELF`` 档根本
      不调构造器。同时钉住"消失**不是**靠发动位"：``skill_used_this_turn`` 这时仍是假
      （没有实例时它只能返回假），若把"有效"写进构造器，标签就会留着；
    - **恢复 ⇒ 自动回来**：清掉 ``lost_skills`` 后下一次投影里标签就在（派生式，没有清除
      事件：spec §2 第 2 条 / A12）。
    """
    from types import SimpleNamespace

    from sgs.skills import resolve_instances, skill_used_this_turn

    from sgs_web.projection import visible_snapshot

    fuyin = "hero.zhugezhan.fuyin"
    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="zhugezhan", hp=3, hp_max=3),
            SeatSpec(hp=4, hero="zhenji"),
        ],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int = 0) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    def resolved_ids(seat: int = 0) -> set[str]:
        return {
            instance.skill_id
            for instance in resolve_instances(engine.state)
            if instance.owner == seat
        }

    assert fuyin in resolved_ids(), "前置：【父荫】的实例真在解析中"
    assert hero_tags() == [{"tag": "fuyin", "label": "父荫"}]

    # 失去技能：实例不再产出 ⇒ 标签消失（座位字段 / 发动位一个字没动）。
    engine.state.player(0).lost_skills.append(fuyin)
    assert fuyin not in resolved_ids(), "前置：失去后实例真的不在 resolve_instances 里"
    assert not skill_used_this_turn(engine.state, 0, fuyin), (
        "前置：这条不是「发动过」导致的消失——发动位仍是假，消失只由实例闸派生"
    )
    assert hero_tags() == [], "技能失去 ⇒ 标签必须自动不画（Q7④：失去不显示）"

    # 恢复：实例重新产出 ⇒ 下一次投影里标签自动回来（没有清除事件）。
    engine.state.player(0).lost_skills.clear()
    assert fuyin in resolved_ids(), "前置：恢复后实例回到解析中"
    assert hero_tags() == [{"tag": "fuyin", "label": "父荫"}], (
        "恢复后标签自动回来（派生式：下一次投影重算，不靠清除事件）"
    )


def test_the_fuyin_badge_is_only_on_zhugezhan() -> None:
    """「父荫」只画在**持有【父荫】的那个座位**上（skill-display 票 06；spec §5 第 06 行）。

    两段判据：

    - **声明面**：【父荫】声明 ``WINDOW``、登记为 ``BadgeScope.SELF``（不是 ``ANY_SEAT``
      ——它不是画在别人身上的技能）；
    - **行为面**：诸葛瞻坐在**非本人座位**（座位 1）时，标签跟着他的武将块走（座位 1 有、
      座位 0 没有）⇒ "只画在自己"是**持有人**的口径，与"哪个座位是玩家自己"无关。

    值的生命周期由前两条用例钉住，本条只钉落座位。
    """
    from types import SimpleNamespace

    from sgs.skills import CATALOG, BadgeKind, BadgeScope

    from sgs_web.projection import BADGE_PROVIDERS, visible_snapshot

    fuyin = "hero.zhugezhan.fuyin"
    assert CATALOG[fuyin].badge is BadgeKind.WINDOW, (
        "【父荫】没有声明座位常驻标签（声明面缺 ⇒ 登记表闭集审计也会红）"
    )
    assert BADGE_PROVIDERS[fuyin][0][0] is BadgeScope.SELF, (
        "【父荫】画在**持有者自己的**座位上（不是目标座）"
    )

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="zhenji"),
            SeatSpec(hero="zhugezhan", hp=3, hp_max=3),
        ],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    snapshot = visible_snapshot(session)

    assert snapshot["players"][1]["hero_tags"] == [{"tag": "fuyin", "label": "父荫"}], (
        "诸葛瞻在座位 1 ⇒ 标签跟着他的武将块（与「哪个座位是玩家自己」无关）"
    )
    assert snapshot["players"][0]["hero_tags"] == [], (
        "别的座位没有【父荫】⇒ 一条标签都不画"
    )


# ---------------------------------------------------------------------------
# 界马超【铁骑】的座位标签：生效期间画在**目标**身上，只有界马超有（skill-display 票 09）
# ---------------------------------------------------------------------------


class _TieqiDriver:
    """把座位 0 推到「用【杀】指定座位 1 → 发动【铁骑】」，其余询问走最小应答。

    与 :class:`_DoubleSwordDriver` 同一姿态：只驱动**真实引擎路径**，不测规则本身
    （"令目标非锁定技失效 / 由目标决定弃牌"由 ``tests/test_hero_jie.py`` 的用例钉住）。
    """

    def __init__(self, slash: int, skill_id: str) -> None:
        self.slash = slash
        self.skill_id = skill_id

    def respond(self, query):  # noqa: ANN001 - 与 Participant 协议一致
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.card_id == self.slash:
                    return action
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == self.skill_id:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill) and action.skill_id == self.skill_id:
                    return action
        return PassPlayer().respond(query)


def _tieqi_duel(pack, *, hero: str, skill_id: str, target_hand: tuple[int, ...] = ()):
    """跑到一次【铁骑】结算完，返回 ``(engine, drivers)``。

    构造与 ``tests/test_hero_jie.py::_tieqi_state`` 同一姿态：座位 0 = 该武将（手里一张
    【杀】）、座位 1 = 关羽；牌堆第 3 张是**红色**判定牌（摸牌阶段取走前两张，判定取到它）
    ⇒ 「红色 ⇒ 该目标不能使用【闪】」这条分支走得完整。判定牌取 ♥【桃】（标准牌堆一定有）。

    驱动走**真实引擎路径**：出牌阶段对座位 1 使用【杀】→ 被问「是否发动【铁骑】」时发动；
    其余询问由 :class:`PassPlayer` 取最小合法应答（目标的"弃不弃同花色牌"因此是 Pass）。
    停止条件 = 这一次【杀】结算完且目标真的掉了 1 点体力。
    """
    slash = cards_of_type(pack, "slash")[0]
    judge_card = next(
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card.type == "peach" and card.suit == Suit.HEART.value
    )
    fillers = [
        card_id
        for card_id in range(len(pack.deck.cards))
        if card_id not in (slash, judge_card, *target_hand)
    ]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(slash,), hero=hero),
            SeatSpec(hand=target_hand, hero="guanyu"),
        ],
        deck=(fillers[0], fillers[1], judge_card, *fillers[2:]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=1)
    drivers = [_TieqiDriver(slash, skill_id), PassPlayer()]
    run_until(engine, drivers, lambda e: not e.stack and e.state.player(1).hp == 3)
    return engine, drivers


def test_the_jie_tieqi_badge_shows_while_the_target_is_suppressed() -> None:
    """界马超【铁骑】生效期间，**目标**座位常驻「铁骑」；回合末消失（票 09 / A7）。

    四条口径（spec §5 第 09 行 / Q8″ / Q11 / Q7⑥ / A12）：

    - **落座位 = 目标**：铁骑命中座位 1 ⇒ 那块武将块上恰好 ``{"tag": "tieqi",
      "label": "铁骑"}``；发动者界马超（座位 0）没有——它是画在**别人**身上的标签
      （``BadgeScope.ANY_SEAT``）。
    - **只写技能名**：载荷恰好 ``tag`` / ``label`` 两键、**没有** ``parts``（Q7⑥：布尔类
      标签不写效果；Q14″A：``parts`` 只在需要上色时出现）。
    - **判据 = 座位失效记录**（spec §5：``Player.suppressed_skills`` 含该 id）：驱动走
      **真引擎路径**（界马超用【杀】指定目标 → 发动铁骑 → 判定 → 目标不弃牌），读口走
      **真产出路径**（``visible_snapshot`` → ``players[].hero_tags``）。
    - **生命周期是派生式**（A12）：回合末 ``suppressed=False`` 那条 delta 之后，下一次
      投影里标签就没了；没有"清除事件"、没有新 delta。

    声明面同时钉住：界马超的那条 ``SkillDef`` 声明 ``WINDOW``、登记为 ``ANY_SEAT``。
    """
    from types import SimpleNamespace

    from sgs.skills import CATALOG, JIE_TIEQI, BadgeKind, BadgeScope

    from sgs_web.projection import BADGE_PROVIDERS, visible_snapshot

    assert CATALOG[JIE_TIEQI].badge is BadgeKind.WINDOW, (
        "界马超【铁骑】没有声明座位常驻标签（声明面缺 ⇒ 登记表闭集审计也会红）"
    )
    assert BADGE_PROVIDERS[JIE_TIEQI][0][0] is BadgeScope.ANY_SEAT, (
        "【铁骑】画在**目标**座位上，不是持有者自己（与【雄乱】/【义绝】同档）"
    )

    pack = load_content_pack(deck_profile="standard_108")
    engine, drivers = _tieqi_duel(pack, hero="jie_machao", skill_id=JIE_TIEQI)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    assert [record.skill_id for record in engine.state.player(1).suppressed_skills] == [
        JIE_TIEQI
    ], "前置：铁骑把失效记录写在**目标**（座位 1）上（判据 = suppressed_skills 含该 id）"
    assert hero_tags(1) == [{"tag": "tieqi", "label": "铁骑"}], (
        "生效期间，**目标座位**的武将块上常驻「铁骑」"
    )
    assert "parts" not in hero_tags(1)[0], (
        "布尔类标签只写技能名（Q7⑥），不需要上色 ⇒ 不带 parts（Q14″A）"
    )
    assert all(tag["tag"] != "tieqi" for tag in hero_tags(0)), (
        "发动者（界马超，座位 0）自己没有这条标签"
    )

    # 回合末：失效记录被清、落一条 `suppressed=False` ⇒ 下一次投影里标签消失（派生式）。
    run_until(
        engine,
        drivers,
        lambda e: any(
            getattr(record, "delta_type", None) == "skill_suppress"
            and getattr(record, "suppressed", None) is False
            for record in e.records
        ),
    )
    clears = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "skill_suppress"
        and record.suppressed is False
    ]
    assert [(record.seat, record.skill_id) for record in clears] == [(1, JIE_TIEQI)], (
        "回合末落 `suppressed=False` 那条 delta（作用域 = 本回合）"
    )
    assert hero_tags(1) == [], "回合结束 ⇒ 目标座位上的「铁骑」消失"


def test_the_standard_tieqi_leaves_no_badge() -> None:
    """标准马超【铁骑】不画「铁骑」：它写**帧标签**、不写座位失效记录（票 09 / Q11）。

    Q11 用户裁定「铁骑只挂界马超」：标准版【铁骑】只有判定 + 「不能使用【闪】响应此【杀】」
    的帧标签 :data:`~sgs.resolution.Tag.UNRESPONSIVE`，牌面**没有**"令其本回合所有非锁定技
    失效"那一段 ⇒ 目标座位上没有座位级失效记录，本票也不给它声明 ``badge``。

    三段：

    1. **声明面**：标准版没有 ``badge``、登记表里也没有它（漏给 = 标准马超也会亮「铁骑」）；
    2. **行为面**：真引擎跑完一次标准【铁骑】（红色判定 ⇒ 目标手里有【闪】也**连窗口都没有**）
       ⇒ 目标的 ``suppressed_skills`` 仍是空、武将块上一个「铁骑」都没有；
    3. **对照**：目标真的掉了 1 点体力、且铁骑的发动询问真的出现过——排除"没跑起来所以没标签"。
    """
    from types import SimpleNamespace

    from sgs.skills import CATALOG

    from sgs_web.projection import BADGE_PROVIDERS, visible_snapshot

    tieqi = "hero.machao.tieqi"
    assert CATALOG[tieqi].badge is None, (
        "Q11：标准马超的【铁骑】不声明 badge（只挂界马超）"
    )
    assert tieqi not in BADGE_PROVIDERS, "标准版不该有登记（幽灵登记会让它亮「铁骑」）"

    pack = load_content_pack(deck_profile="standard_108")
    dodge = cards_of_type(pack, "dodge")[0]
    engine, _ = _tieqi_duel(
        pack, hero="machao", skill_id=tieqi, target_hand=(dodge,)
    )
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    assert engine.state.player(1).hp == 3, "对照：这一次【铁骑】真结算了（目标掉了 1 点体力）"
    assert any(
        record.kind == "query"
        and record.query.kind == QueryKind.SKILL_ACTIVATION
        and getattr(record.query, "skill_id", None) == tieqi
        for record in engine.records
    ), "对照：标准【铁骑】确实被问过发动"
    assert [
        record
        for record in engine.records
        if record.kind == "query" and record.query.kind == QueryKind.DODGE
    ] == [], (
        "红色判定 ⇒ 目标拿到的只是帧标签 UNRESPONSIVE（手里有【闪】也没有【闪】窗口）"
    )
    assert engine.state.player(1).suppressed_skills == [], (
        "标准版【铁骑】不写座位级失效记录（它写的是帧标签）"
    )
    assert visible_snapshot(session)["players"][1]["hero_tags"] == [], (
        "目标座位上一个「铁骑」都没有（判据不成立 ⇒ 整条标签不出现，fail-closed）"
    )


def test_the_jijiang_skip_badge_is_drawn_on_the_target_seats_in_one_lookup(
    monkeypatch,
) -> None:
    """谋刘备【激将】的「跳过出牌阶段」标签：画在**被令的座位**上，整桌一次查完。

    四条口径（skill-display 票 03 的 ``BadgeScope.TABLE``；标签本身是 mou-gong-zhi 票 01 /
    用户 Q9 要的组件）：

    - **落座位 = 被令者**：位段落在座位 1 / 3 ⇒ 只有这两块武将块带
      ``{"tag": "skip_play_phase", "label": "跳过出牌阶段"}``；谋刘备（座位 0，持有者）
      自己没有——登记成 ``SELF`` 会把标签挪到刘备头上，被令的角色反而看不见。
    - **判据 = 技能位段**（真写口 ``jijiang_mou_mark_skip`` 写技能侧 ``skill_state``，
      投影只取不判、不按技能名猜）。
    - **整桌一次**：一次 ``_badge_tags`` 里 ``resolve_instances`` 的调用次数与"欠几个座位"
      无关。旧写法登记成 ``ANY_SEAT`` + 构造器内"每座位再遍历所有候选持有者"，8 人局每次
      采样 8 × 8 = 64 次全桌解析——本局没人拥有【激将】时那 64 次也是全空转（实机 8 人局
      实测 66 次/采样，占一次采样解析数的 97%）。
    - **没有持有者 / 失去技能 ⇒ 一条不画**：无持有者时仍是同一次解析、整桌空表；失去
      【激将】后实例不在解析里 ⇒ 位段还在也不画（与旧实现的 ANY_SEAT 同位段同结果）。
    """
    from types import SimpleNamespace

    import sgs.skills.hero_mou_gong_zhi as jijiang_module

    from sgs.skills import CATALOG, JIJIANG_MOU, BadgeKind, BadgeScope
    from sgs.skills.hero_mou_gong_zhi import jijiang_mou_mark_skip

    from sgs_web import projection

    assert CATALOG[JIJIANG_MOU].badge is BadgeKind.WINDOW, (
        "谋刘备【激将】没有声明座位常驻标签（声明面缺 ⇒ 登记表闭集审计也会红）"
    )
    assert projection.BADGE_PROVIDERS[JIJIANG_MOU][0][0] is BadgeScope.TABLE, (
        "欠账位段一次就能读出整桌目标 ⇒ 登记成整桌一次的 TABLE，"
        "不是每座位问一遍的 ANY_SEAT（8 人局每采样 64 次全桌解析）"
    )

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="mou_liubei", identity=Identity.LORD),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
            SeatSpec(),
        ],
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    tag = {"tag": "skip_play_phase", "label": "跳过出牌阶段"}

    def hero_tags(seat: int) -> list[dict]:
        return projection.visible_snapshot(session)["players"][seat]["hero_tags"]

    # 计数：投影侧和技能侧（`jijiang_mou_pending_seats` 的老读口）都打上桩——
    # 任何一侧退回"按座位 / 按候选持有者现解析"都会被这里看见。
    real = projection.resolve_instances
    calls: list[int] = []

    def counting_resolve(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(projection, "resolve_instances", counting_resolve)
    monkeypatch.setattr(jijiang_module, "resolve_instances", counting_resolve)

    def badge_calls() -> int:
        calls.clear()
        projection._badge_tags(state)
        return len(calls)

    assert [seat for seat in range(8) if hero_tags(seat)] == [], (
        "没有欠账 ⇒ 整桌一条标签都不画"
    )
    no_pending = badge_calls()
    assert no_pending <= 3, (
        f"8 人局一次采样只解析 {no_pending} 遍实例（整桌那一次 + 章武两条 SELF 读数），"
        "旧写法是 8 座位 × 8 候选持有者 = 64 遍"
    )

    jijiang_mou_mark_skip(state, 0, 1)
    jijiang_mou_mark_skip(state, 0, 3)
    assert [seat for seat in range(8) if tag in hero_tags(seat)] == [1, 3], (
        "标签画在被令的那两个座位上；持有者（座位 0）自己没有"
    )
    assert badge_calls() == no_pending, "欠几个座位都不改变实例解析次数（整桌一次）"

    engine.state.player(0).lost_skills.append(JIJIANG_MOU)
    assert [seat for seat in range(8) if tag in hero_tags(seat)] == [], (
        "失去【激将】⇒ 实例不在解析里 ⇒ 位段还在也不画"
    )


def test_the_tieqi_badge_is_shared_with_yijue_by_condition_only() -> None:
    """「铁骑」与「义绝」各按**自己的 skill id** 判，不共用"任意失效记录"（票 09 §4 ⚠️）。

    义绝的黑色分支一次落三条座位级记录，其中 ``suppressed_skills`` 那条与铁骑**同形**
    （``scope=TURN`` / ``predicate=ALL_NON_LOCKED``）——唯一的区别是 ``skill_id``。若判据
    写成"任意 ``ALL_NON_LOCKED`` 记录"，义绝就会点亮「铁骑」，**将来**任何新的失效技能也会
    ——故本用例把这条纪律钉在行为面上：

    1. **只有义绝的失效记录** ⇒ 不画「铁骑」（精确匹配 ``record.skill_id == JIE_TIEQI``）；
    2. **义绝自己的标签**绑的是**禁令**（票 08 的裁定）：禁令来源落下 ⇒ 只出现「义绝」；
    3. **两条技能命中同一座位** ⇒ 两个标签并列，各按自己的 skill_id；
    4. **反向**：只摘掉铁骑那条失效记录 ⇒ 「铁骑」消失、「义绝」还在（两条判据独立）。

    （``suppressed_skills`` 没有"逐来源清"的公开口子——唯一清点是回合末
    ``_clear_turn_effects``——故第 4 段按既有测试的姿态直接清那个列表字段。）
    """
    from types import SimpleNamespace

    from sgs.skills import JIE_TIEQI, YIJUE
    from sgs.state import SkillSuppressionPredicate, SkillSuppressionScope

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="jie_machao"), SeatSpec(hero="jie_guanyu")],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    def hero_tags(seat: int) -> list[dict]:
        return visible_snapshot(session)["players"][seat]["hero_tags"]

    tieqi_tag = {"tag": "tieqi", "label": "铁骑"}
    yijue_tag = {"tag": "yijue", "label": "义绝"}

    # 1. 义绝的失效记录与铁骑同形（scope / predicate 都相同）⇒ 判据只能按 skill_id。
    assert engine.suppress_skills(1, YIJUE) is True
    record = engine.state.player(1).suppressed_skills[0]
    assert (record.scope, record.predicate) == (
        SkillSuppressionScope.TURN,
        SkillSuppressionPredicate.ALL_NON_LOCKED,
    ), "前置：义绝的失效记录与铁骑同形（唯一区别是 skill_id）"
    assert tieqi_tag not in hero_tags(1), (
        "义绝的失效记录**不**点亮「铁骑」（判据按 skill_id 精确匹配，不是任意失效记录）"
    )

    # 2. 义绝自己的标签绑禁令来源（票 08）：禁令落下 ⇒ 只出现「义绝」。
    assert engine.add_hand_card_prohibition(1, YIJUE) is True
    assert hero_tags(1) == [yijue_tag], "禁令来源只点亮「义绝」，不点亮「铁骑」"

    # 3. 铁骑也命中同一座位 ⇒ 两个标签并列，各按自己的 skill_id。
    assert engine.suppress_skills(1, JIE_TIEQI) is True
    both = hero_tags(1)
    assert len(both) == 2, f"被两条技能命中 ⇒ 恰好两个标签（不重复、不并成一条）：{both}"
    assert yijue_tag in both and tieqi_tag in both, (
        "被义绝与铁骑同时命中 ⇒ 两个标签都在（各按自己的 skill_id）"
    )

    # 4. 反向：只摘掉铁骑的失效记录 ⇒ 「铁骑」消失、「义绝」还在（两条判据独立）。
    engine.state.player(1).suppressed_skills = [
        row for row in engine.state.player(1).suppressed_skills if row.skill_id != JIE_TIEQI
    ]
    assert hero_tags(1) == [yijue_tag], "铁骑记录摘掉后「铁骑」消失，「义绝」不受影响"


def test_the_snapshot_carries_hand_limit_for_every_seat_without_touching_the_ai_projection() -> None:
    """票 09：武将块读「手牌：张数/上限」——上限只进**网页载荷**（显示层字段）。

    订三件事：

    - **对手也带** ``hand_limit``（显示层不因"不是自己"退回纯数字），值 = 服务端查询
      :func:`sgs.effects.hand_limit`；前端不自己拿体力算（替换链 / 加式会让它变成第二份真源）。
    - 值是**公开事实的派生量**：座位 2 的体力 4 + 一次性加式 2 ⇒ 6（同一条加式在
      ``hero_tags`` 里也公开成「手牌上限+2」），因此它与 ``hand_count`` 同级的允许字段，
      不夹带隐藏牌面信息。
    - **不进** ``PlayerPublic`` / ``PlayerView`` / ``project`` 的输出：那是 AI 的读面与记录流，
      新增字段要先登记读点表（`docs/agents/ai-adaptation.md` §1 第 2 条）；本需求只是显示。
    """
    from types import SimpleNamespace

    from sgs.effects import hand_limit
    from sgs.state import PlayerPublic, PlayerView, project

    from sgs_web.projection import visible_snapshot

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=3, hero="daqiao"),
            SeatSpec(hp=4, hero="zhenji"),
            SeatSpec(hp=4, hero="xuchu"),
        ],
        deck=tuple(range(40, 50)),
    )
    state.player(2).hand_limit_bonus = 2
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    snapshot = visible_snapshot(session)

    live = session.engine.state
    for payload in snapshot["players"]:
        seat = payload["seat"]
        assert payload["hand_limit"] == hand_limit(live, live.player(seat)), (
            f"座位 {seat} 的手牌上限必须与服务端查询同源：{payload}"
        )
    assert snapshot["players"][0]["hand_limit"] == 3, "本人：体力 3 ⇒ 上限 3"
    assert snapshot["players"][2]["hand_limit"] == 6, (
        "对手：体力 4 + 一次性加式 2 ⇒ 6（不是纯体力，也不是缺省值）"
    )

    # 接线检查：AI 读面（PlayerPublic / PlayerView / project）里没有这个字段。
    assert "hand_limit" not in PlayerPublic.model_fields
    assert "hand_limit" not in PlayerView.model_fields
    view = project(live, session.human_seat)
    assert all("hand_limit" not in player for player in view.model_dump(mode="json")["players"]), (
        "project 的输出是 AI 读面：显示字段不得长在这里"
    )


def test_the_detail_skill_list_distinguishes_star_suppressed_and_lost_skills() -> None:
    """M6 票 19：☆ / **失效** / **失去**三态在详情清单里分得清（"有但被挡住" vs "没了"）。

    三件事各有一条判据：

    - ☆ 技能**觉醒后才出现**（载体解析不给未获得的 ☆ 条目；旧详情清单把武将面的三条
      全列出来，等于"没觉醒也能看见"，是错的）；
    - **失效**的实例仍在武将牌上 ⇒ 仍列出，``state = "suppressed"``；锁定技不受
      "所有非锁定技失效"影响，状态仍是 ``active``；
    - **失去**的技能 ⇒ 仍列出（武将面一字未动），``state = "lost"``（与失效可区分）。
    """
    from types import SimpleNamespace

    from sgs.state import SkillSuppression

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="jie_xushu"), SeatSpec(hp=4, hero="jie_machao")],
        deck=tuple(range(40, 50)),
    )
    seat_one = state.player(1)
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine)

    # ① 未觉醒：☆【荐言】不在清单里（武将面有，实例没有）。
    by_id = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
    assert set(by_id) == {
        "hero.jie_xushu.zhuhai",
        "hero.jie_xushu.qianxue",
    }, f"未觉醒时不该列出 ☆ 技能：{sorted(by_id)}"
    assert all(entry["star"] is False and entry["state"] == "active" for entry in by_id.values())

    # ② 觉醒后（获得 ☆ 技能）：出现，且带 ☆ 标记。
    seat_zero = state.player(0)
    seat_zero.granted_skills.append("hero.jie_xushu.jianyan")
    by_id = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
    assert "hero.jie_xushu.jianyan" in by_id, f"觉醒后 ☆ 技能必须出现在详情里：{sorted(by_id)}"
    assert by_id["hero.jie_xushu.jianyan"]["star"] is True
    assert by_id["hero.jie_xushu.zhuhai"]["star"] is False

    # ③ 失效：非锁定技 state = suppressed（仍列出），锁定技不受影响。
    locked_ids = {
        entry["skill_id"] for entry in seat_skill_display(session, 1) if entry["locked"]
    }
    assert locked_ids, "界马超的【马术】是锁定技——本判据需要一个锁定技作对照"
    seat_one.suppressed_skills.append(SkillSuppression(skill_id="hero.jie_ganning.yijue"))
    by_id = {entry["skill_id"]: entry for entry in seat_skill_display(session, 1)}
    assert set(by_id) == {"hero.jie_machao.mashu", "hero.jie_machao.tieqi"}, (
        f"失效不删条目（它还在武将牌上）：{sorted(by_id)}"
    )
    for skill_id in locked_ids:
        assert by_id[skill_id]["state"] == "active", "锁定技不被「所有非锁定技失效」覆盖"
    for skill_id in set(by_id) - locked_ids:
        assert by_id[skill_id]["state"] == "suppressed", f"{skill_id} 应标成失效"

    # ④ 失去：state = lost，仍列出（武将面没删）——与失效可区分。
    seat_one.lost_skills.append("hero.jie_machao.tieqi")
    by_id = {entry["skill_id"]: entry for entry in seat_skill_display(session, 1)}
    assert by_id["hero.jie_machao.tieqi"]["state"] == "lost"
    assert by_id["hero.jie_machao.mashu"]["state"] == "active"

    # 读取方走真实产出路径：`visible_snapshot` 才是 `players[].skills` 的写入者。
    session.pack = pack
    session.human_seat = 0
    snapshot = visible_snapshot(session)
    seat_one_payload = next(
        entry for entry in snapshot["players"] if entry["seat"] == 1
    )
    assert {
        entry["skill_id"]: entry["state"] for entry in seat_one_payload["skills"]
    }["hero.jie_machao.tieqi"] == "lost", "三态没有从 visible_snapshot 下发到前端"


def test_a_granted_skill_that_was_lost_is_not_listed_at_all() -> None:
    """**外来**技能失去之后整条不列（用户 2026-11-06 验收口径）。

    两条不同的"失去"必须分开：

    - **武将牌上的技能**被失去（刘备【义起】失去【从讨】）⇒ 仍列出 + 标 ``lost`` +
      划掉名字——"牌上本来有它，现在它没了"是玩家要看见的事实（用户明说这是好设计）；
    - **别人给你的技能**（``Player.granted_skills`` 里进来过、武将牌上从来没有）失去
      ⇒ **整条不列**：它从来没写在牌上，留一行划掉的痕迹只会让人以为"我的武将牌丢了个
      技能"。判据读同一条 ``Player.lost_skills``，区分只在"武将面上有没有这个条目"。
    """
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="tao_caocao"), SeatSpec(hp=4, hero="guanyu")],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, pending=None)

    # ① 座位 1（关羽）获得一份【倡义】（复制）⇒ 详情里出现，状态 active。
    engine.grant_skill(1, "hero.tao_caocao.changyi")
    by_id = {entry["skill_id"]: entry for entry in seat_skill_display(session, 1)}
    assert "hero.tao_caocao.changyi" in by_id, "获得的技能在详情里要看得见"
    assert by_id["hero.tao_caocao.changyi"]["state"] == "active"

    # ② 他失去它 ⇒ **整条不列**（不是标成 lost）。
    engine.lose_skill(1, "hero.tao_caocao.changyi")
    ids = {entry["skill_id"] for entry in seat_skill_display(session, 1)}
    assert "hero.tao_caocao.changyi" not in ids, (
        f"外来技能失去后不该留痕：{sorted(ids)}"
    )
    assert ids == {"hero.guanyu.wusheng"}, "他武将牌上的技能一条都不受影响"

    # ③ 对照：**武将牌上**的【倡义】失去 ⇒ 仍列出并标 lost（曹操自己的那一份）。
    engine.lose_skill(0, "hero.tao_caocao.changyi")
    by_id = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
    assert by_id["hero.tao_caocao.changyi"]["state"] == "lost", (
        "武将牌上的技能失去仍要看得见（划掉 + 失去标签）"
    )
    assert by_id["hero.tao_caocao.hongzhi"]["state"] == "active"

    # ④ 读取方走真实产出路径：`visible_snapshot` 也不该把那条外来技能下发。
    session.pack = pack
    session.human_seat = 0
    snapshot = visible_snapshot(session)
    seat_one_payload = next(entry for entry in snapshot["players"] if entry["seat"] == 1)
    assert {
        entry["skill_id"] for entry in seat_one_payload["skills"]
    } == {"hero.guanyu.wusheng"}, "可见快照不能把「获得又失去」的技能带出去"


def test_the_actionable_skill_list_marks_a_star_skill_and_keeps_the_key_set() -> None:
    """技能按钮区（可操作清单）也带 ☆ 标记：觉醒后出现的技能在按钮上同样标出来。"""
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="jie_xushu"), SeatSpec(hp=4, hero="guanyu")],
        deck=tuple(range(40, 50)),
    )
    state.player(0).granted_skills.append("hero.jie_xushu.jianyan")
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, pending=None)

    entries = {entry["skill_id"]: entry for entry in build_skills(session, 0)}

    assert entries["hero.jie_xushu.jianyan"]["star"] is True
    assert entries["hero.jie_xushu.zhuhai"]["star"] is False
    assert all(entry["state"] == "active" for entry in entries.values()), (
        "没被失效的实例仍是 active；失效态由下一条用例钉住"
    )


def test_the_actionable_skill_list_names_a_skill_granted_from_another_hero_card() -> None:
    """报障（2026-11-01）：【义起】授予的【武圣】【咆哮】在按钮区整条消失。

    ``build_skills`` 的中文名只从**持有者**的武将面取（短 id → 名字），而"获得别人的技能"
    的短 id 不在那张表里（韬·刘备的武将面只有从讨 / 义起）⇒ 旧实现在"没有名字"处
    ``continue``，按钮区一条都出不来。武将详情页（:func:`seat_skill_display`）走
    ``_skill_display_name`` 反查，于是实机上"详情看得见、按钮点不到"。

    这里用引擎的**同一个写入口**复现【义起】提交点的那一对状态（``lose_skill`` /
    ``grant_skill``），并钉住两处清单同名同 id：名字来源不许各写一份。
    """
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="tao_liubei"), SeatSpec(hp=4, hero="guanyu")],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, pending=None)

    before = {entry["skill_id"] for entry in build_skills(session, 0)}
    assert "hero.tao_liubei.congtao" in before, "发动前：从讨在按钮区"

    engine.lose_skill(0, "hero.tao_liubei.congtao")
    engine.grant_skill(0, "hero.guanyu.wusheng")
    engine.grant_skill(0, "hero.zhangfei.paoxiao")

    buttons = {entry["skill_id"]: entry for entry in build_skills(session, 0)}
    assert "hero.tao_liubei.congtao" not in buttons, (
        "失去的技能不是「有但被挡住」：实例不再存在，按钮区不列"
    )
    assert buttons["hero.guanyu.wusheng"]["name"] == "武圣", (
        f"获得来的技能没有本人的武将面可查，名字必须反查目录：{buttons}"
    )
    assert buttons["hero.zhangfei.paoxiao"]["name"] == "咆哮"
    for skill_id in ("hero.guanyu.wusheng", "hero.zhangfei.paoxiao"):
        assert buttons[skill_id]["carrier"] == "HERO", "获得的武将技能与本人技能同组排序"
        assert buttons[skill_id]["available"] is False, "此刻没有询问 ⇒ 不给入口"

    # 两处清单的名字必须一致（按钮区 = 可操作清单，详情 = 公开只读清单）。
    detail = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
    for skill_id in ("hero.guanyu.wusheng", "hero.zhangfei.paoxiao"):
        assert buttons[skill_id]["name"] == detail[skill_id]["name"]


def test_the_actionable_skill_list_keeps_a_suppressed_skill_and_marks_its_state() -> None:
    """技能按钮区也要能画出「有但被挡住」：失效的非锁定技仍在清单里。

    ``resolve_instances`` 默认把失效实例挡在解析之外；可操作清单如果直接拿这份结果，
    【铁骑】之后被封锁的技能会整条消失，界面也就没地方画禁止图标。判据取两次解析的差
    （与详情 ``seat_skill_display`` 同源）：失效 = 包含失效时还在、正常解析时不在。
    锁定技不受「所有非锁定技失效」影响，仍保持 ``active``。
    """
    from types import SimpleNamespace

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="jie_machao"), SeatSpec(hp=4, hero="guanyu")],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, pending=None)

    before = {entry["skill_id"]: entry for entry in build_skills(session, 0)}
    assert before["hero.jie_machao.tieqi"]["state"] == "active"
    locked_ids = {skill_id for skill_id, entry in before.items() if entry["locked"]}
    assert locked_ids, "界马超的【马术】是锁定技——本判据需要它作对照"

    engine.suppress_skills(0, "hero.jie_machao.tieqi")
    after = {entry["skill_id"]: entry for entry in build_skills(session, 0)}

    assert set(after) == set(before), (
        f"失效不删按钮（实例还在武将牌上）：{sorted(after)}"
    )
    suppressed = after["hero.jie_machao.tieqi"]
    assert suppressed["state"] == "suppressed", "按钮区必须下发失效状态，前端才有判据画禁止图标"
    assert suppressed["available"] is False, "失效的技能此刻不可发动"
    assert suppressed["preactivated"] is False
    assert suppressed["ui"]["convert_sources"] == [], "失效的转化技不能给出转化来源"
    for skill_id in locked_ids:
        assert after[skill_id]["state"] == "active", "锁定技不被「所有非锁定技失效」覆盖"

    # 失去是另一种语义：实例不再存在，故按钮清单里根本不该有它。
    engine.lose_skill(0, "hero.jie_machao.tieqi")
    lost = {entry["skill_id"] for entry in build_skills(session, 0)}
    assert "hero.jie_machao.tieqi" not in lost, "失去的技能不是「有但被挡住」"


def test_the_ui_smoke_hero_zone_and_skill_fixtures_match_the_real_snapshot_shape() -> None:
    """M6 烟测手编的 ``players[].hero_zones`` 与技能 ``star`` / ``state`` 必须与真投影同形。

    ``tests/support/ui_smoke.mjs`` 的 ㉉M6-6..14 直接摆这些键的姿势：夹具可以省事，但形状
    没有消费方。这里从**真快照**（``visible_snapshot``）取同一批键，钉死键名与三态取值；
    投影改了形状先红在这里，烟测夹具的作者据此更新（两条夹具不再各自漂）。
    """
    from types import SimpleNamespace

    from sgs.state import SkillSuppression

    pack = load_content_pack(deck_profile="standard_108")
    zone_card = cards_of_type(pack, "slash")[0]
    guard = cards_of_type(pack, "peach")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hero="jie_luxun", hand=(zone_card, guard)),
            SeatSpec(hp=4, hero="jie_xushu"),
            SeatSpec(hp=4, hero="jie_machao"),
            SeatSpec(hp=4, hero="jie_machao"),
        ],
        deck=tuple(range(40, 50)),
    )
    state.player(1).granted_skills.append("hero.jie_xushu.jianyan")
    state.player(2).suppressed_skills.append(
        SkillSuppression(skill_id="hero.jie_ganning.yijue")
    )
    state.player(3).lost_skills.append("hero.jie_machao.tieqi")
    engine = Engine.from_state(state, seed=1)
    engine.place_on_hero_card(
        None,
        owner=0,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=engine.state.refs((zone_card,)),
    )
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    snapshot = visible_snapshot(session)

    # ① `players[].hero_zones`：键恒在（没有区 = 空列表），每个区 = 四个键 + 卡面契约。
    assert snapshot["players"][1]["hero_zones"] == [], "没有区的座位仍是空列表（键恒在）"
    zones = snapshot["players"][0]["hero_zones"]
    assert [set(zone) for zone in zones] == [
        {"skill_id", "skill_name", "owner", "count", "cards"}
    ], f"hero_zones 的键集 = ui_smoke 夹具照抄的形状：{zones}"
    assert (zones[0]["skill_id"], zones[0]["skill_name"], zones[0]["owner"]) == (
        "hero.jie_luxun.qianxun",
        "谦逊",
        0,
    )
    card = zones[0]["cards"][0]
    assert card["card_id"] == zone_card
    assert {"display_name", "description"} <= set(card), (
        "区里的牌走同一份卡面契约：界面读 display_name / description"
    )

    # ② `players[].skills`：star / state 的键与三态取值（ui_smoke 的 M6-10..14 手编这三态）。
    entries = {
        (player["seat"], entry["skill_id"]): entry
        for player in snapshot["players"]
        for entry in player["skills"]
    }
    active = entries[(1, "hero.jie_xushu.qianxue")]
    base_keys = {
        "skill_id",
        "name",
        "skill_type",
        "locked",
        "carrier",
        "star",
        "state",
        "description",
        # skill-detail-ux 票 03：术语分段（与可操作清单同一份）
        "description_segments",
        "ui",
    }
    # 2026-12-04：觉醒技多一个 `awakened`（限定技多 `limited_used`）；其余技能仍是
    # base_keys。这里用"base ∪ 该类型的状态键"断言，不把类型状态塞进所有技能。
    assert set(active) == base_keys | {"awakened"}, (
        "觉醒技条目的键集 = ui_smoke 夹具照抄的形状 + awakened"
    )
    assert active["awakened"] is False
    assert set(entries[(1, "hero.jie_xushu.jianyan")]) == base_keys, (
        "普通（获得）技能没有类型状态键"
    )
    assert active["star"] is False and active["state"] == "active"
    assert entries[(1, "hero.jie_xushu.jianyan")]["star"] is True
    suppressed = entries[(2, "hero.jie_machao.tieqi")]["state"]
    lost = entries[(3, "hero.jie_machao.tieqi")]["state"]
    assert (suppressed, lost) == ("suppressed", "lost")
    assert {active["state"], suppressed, lost} == {"active", "suppressed", "lost"}, (
        "三态都从真快照下发（烟测夹具照这三个值摆姿势）"
    )


def _walk_dicts(value):
    """递归产出载荷里的全部 dict（测试断言用；不改载荷）。"""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def test_face_visible_tag_visibility_needs_a_visible_face() -> None:
    """``tag_visible`` 的第三档：牌面可见才发；记录流默认不传 face_visible。"""
    from sgs_web.visibility import tag_visible

    assert tag_visible("luoshen_hand", 0, face_visible=True) is True
    assert tag_visible("luoshen_hand", 1, face_visible=True) is True, (
        "是否持有牌面由调用方的载荷裁剪回答，tag_visible 不猜座位归属"
    )
    assert tag_visible("luoshen_hand", 0, face_visible=False) is False
    assert tag_visible("luoshen_hand", None, face_visible=False) is True, (
        "全知通道不裁剪"
    )


def test_face_visible_card_tags_reach_the_hosts_hand_and_not_the_opponents_payload() -> None:
    """FACE_VISIBLE：宿主自己的手牌带来源技能名；对手连牌面 / 标签都收不到。

    ``label`` 由服务端从来源技能展示名派生（这里用界甄姬【洛神】），前端没有中文表。
    公开的 ``hand_count`` 仍是 ``len(hand)``——标签只影响展示字段，不改计数。
    """
    from types import SimpleNamespace

    from sgs.data import CardTagType
    from sgs.state import CardTag

    pack = load_content_pack(deck_profile="standard_108")
    hand = tuple(cards_of_type(pack, "slash")[:3])
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hand=hand), SeatSpec(hp=4, hero="guanyu")],
        deck=tuple(range(40, 50)),
    )
    state.card_tags[hand[0]] = (
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=0,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    engine = Engine.from_state(state, seed=1)
    own = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    )
    own_card = next(card for card in own["self_hand"] if card["card_id"] == hand[0])

    assert own_card["tags"] == [
        {"skill_id": "hero.jie_zhenji.luoshen", "label": "洛神"}
    ]
    assert own["players"][0]["hand_count"] == len(state.player(0).hand), (
        "标签不改变公开的「手牌数」这个数字"
    )

    other = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=1, pack=pack)
    )
    other_json = json.dumps(other, ensure_ascii=False)
    other_card_ids = {
        int(node["card_id"])
        for node in _walk_dicts(other)
        if "card_id" in node
    }
    assert hand[0] not in other_card_ids, "对手载荷不该出现宿主手牌的牌面"
    assert "洛神" not in other_json, "对手看不到牌面，连标签名都不该收到"


def test_face_visible_card_tags_ride_public_card_faces_for_every_viewer() -> None:
    """公开区（弃牌堆 / 处理区 / 装备区）里能看到牌面 ⇒ 双方载荷都带标签。"""
    from types import SimpleNamespace

    from sgs.data import CardTagType
    from sgs.state import CardTag

    pack = load_content_pack(deck_profile="standard_108")
    tagged = cards_of_type(pack, "slash")[0]
    hand = tuple(cards_of_type(pack, "slash")[1:4])
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hand=hand), SeatSpec(hp=4, hero="guanyu")],
        deck=tuple(range(40, 50)),
        discard=(tagged,),
    )
    state.card_tags[tagged] = (
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=0,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    engine = Engine.from_state(state, seed=1)

    for viewer in (0, 1):
        payload = visible_snapshot(
            SimpleNamespace(engine=engine, human_seat=viewer, pack=pack)
        )
        card = next(item for item in payload["discard"] if item["card_id"] == tagged)
        assert card["tags"] == [
            {"skill_id": "hero.jie_zhenji.luoshen", "label": "洛神"}
        ], f"viewer={viewer} 看不到公开区的标签"


def test_face_visible_tag_deltas_stay_out_of_the_human_record_stream() -> None:
    """硬边界：标签只改网页展示载荷；人类记录流里的 ``tag_add`` 仍整条裁掉。"""
    from sgs.data import CardTagType
    from sgs.state import CardTag

    pack = load_content_pack(deck_profile="standard_108")
    card_id = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hand=(card_id,)), SeatSpec()],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    engine.add_card_tag(
        card_id,
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=0,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    delta = next(record for record in engine.records if getattr(record, "kind", None) == "delta"
                 and getattr(record, "delta_type", None) == "tag_add")

    assert visible_record(delta, viewer=0) is None
    assert visible_record(delta, viewer=1) is None
    assert visible_record(delta, viewer=None) is not None, "全知通道仍可读原始记录"


def test_timing_record_cards_carry_the_card_face_contract() -> None:
    """时机记录带的牌面也要带**展示契约**（实机报障 2026-10-31）。

    舞台是按记录画牌的；不补 ``display_name`` / ``attribute`` / ``kind`` 时它只能读数据名
    （"火杀""雷杀"两个字、没有属性 ⇒ 画成黑色）。契约要求：杀族一律写「杀」，属性走
    ``火焰`` / ``雷电``（卡面据此分色），转化牌 ``kind = transformed``（右上角「转」）。
    """
    from sgs.engine import TimingRecord
    from sgs.state import CardRef

    product = CardRef(
        card_id=-609569600673815,
        type="fire_slash",
        name="火杀",
        suit="heart",
        rank=10,
        color="red",
        virtual_sources=(18,),
    )
    record = TimingRecord(
        seq=7,
        timing=Timing.DAMAGE_DEAL,
        frame_id=1,
        depth=1,
        actor=0,
        targets=(1,),
        cards=(product,),
    )

    payload = visible_record(record, viewer=0)
    card = payload["cards"][0]

    assert (card["display_name"], card["attribute"], card["kind"]) == ("杀", "火焰", "transformed")
    assert card["virtual_sources"] == [18]
    assert card["description"], "展示契约的 description 也要在（悬停全文）"


def test_card_move_records_carry_the_card_face_contract() -> None:
    """舞台是拿 `card_move` 建舞台项的：公开区的移动牌也要带同一份卡面契约。

    只给裸 `CardRef` 时它只能读数据名（"雷杀"两个字、没有属性 ⇒ 画成黑色）——同一张牌
    在手牌里是蓝色单字、在台上是黑色双字（用户实机报障 2026-10-31）。
    """
    from sgs.engine.journal import wrap_delta
    from sgs.state import CardMoveDelta as _CardMoveDelta
    from sgs.state import CardRef as _CardRef
    from sgs.state import MoveReason, Zone, ZoneRef

    card = _CardRef(
        card_id=5, type="thunder_slash", name="雷杀", suit="spade", rank=4, color="black"
    )
    # 引擎记录流里的形态是**包过**的 ``CardMoveRecord``（``kind="delta"`` + ``delta_type``）。
    move = wrap_delta(
        _CardMoveDelta(
            cards=(card,),
            from_zone=ZoneRef(Zone.HAND, 0),
            to_zone=ZoneRef(Zone.PROCESSING, None),
            reason=MoveReason.USE,
            owner=0,
        ),
        seq=3,
        frame_id=0,
        depth=0,
    )

    payload = visible_record(move, viewer=0)
    shown = payload["cards"][0]

    assert (shown["display_name"], shown["attribute"], shown["kind"]) == ("杀", "雷电", "normal")
    assert shown["description"], "展示契约的 description 也要在（悬停全文）"


def test_pindian_records_carry_the_card_face_contract_and_the_card_tags() -> None:
    """拼点揭晓的牌也要带**卡面契约**与**牌上的标签**（huo-taishici-xunyu 票 04 复验）。

    拼点弹窗与手牌 / 舞台 / 亮牌共用 `card-view.js:cardFaceNode`：只给裸 `CardRef` 时它的
    悬停只剩「暂无描述」、转化牌的来源与「转」角标也画不出，牌上的标签（`card.tags`）更没有。
    故 `visible_record` 对这一条 delta 与亮牌同姿态：补展示字段，并按查看者补标签。
    """
    from sgs.data import CardTagType
    from sgs.engine.journal import wrap_delta
    from sgs.state import CardRef, CardTag, PindianDelta

    pack = load_content_pack(deck_profile="standard_108")
    own = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hand=(own,)), SeatSpec()],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    engine.add_card_tag(
        own,
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=0,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    product = CardRef(
        card_id=-609569600673815,
        type="fire_slash",
        name="火杀",
        suit="heart",
        rank=10,
        color="red",
        virtual_sources=(18,),
    )
    record = wrap_delta(
        PindianDelta(
            title="天义",
            initiator=0,
            targets=(1,),
            cards=(product, engine.state.card(own)),
            won=(True,),
            tied=(False,),
        ),
        seq=9,
        frame_id=0,
        depth=0,
    )

    payload = visible_record(record, viewer=0, state=engine.state)
    shown, tagged = payload["cards"]

    assert (shown["display_name"], shown["attribute"], shown["kind"]) == ("杀", "火焰", "transformed")
    assert shown["description"], "展示契约的 description 也要在（悬停全文）"
    assert shown["virtual_sources"] == [18], "来源牌要留着（悬停列出全部来源）"
    assert tagged["card_id"] == own
    assert [tag["label"] for tag in tagged.get("tags", [])], (
        "牌上的标签（落神手牌标记）要对查看者照发——卡面要把它画出来"
    )
    assert payload["tied"] == [False], "平点位照发"


def test_tag_deltas_reach_the_live_channel_with_labels_but_stay_out_of_records() -> None:
    """标签走**展示用的 live 通道**：带服务端 label，但不进人类 ``records``。

    这是 #13 的服务端半边：前端只收到 ``live_deltas``（网页载荷），据此就地更新
    ``liveView``，不必等下一次询问；人类记录流里的 ``tag_add`` / ``tag_remove`` 仍然
    整条裁掉（硬边界不变）。覆盖自己的手牌与公开的弃牌堆。
    """
    from sgs.data import CardTagClear, CardTagType
    from sgs.state import CardTag
    from sgs_web.serve import GameRegistry

    session = Session(seed=7, ai="random", timeout_seconds=None, player_count=4)
    registry = GameRegistry(runs_dir="/tmp/unused")
    first = registry.view(session, after=-1, logs_after=0)
    seat = session.human_seat
    card_id = session.engine.state.player(seat).hand[0]
    skill_id = "hero.jie_zhenji.luoshen"
    tag = CardTag(
        tag_type=CardTagType.LUOSHEN_HAND,
        owner=seat,
        skill_id=skill_id,
    )

    session.engine.add_card_tag(card_id, tag)
    added = registry.view(session, after=first["cursor"], logs_after=first["log_seq"])
    assert len(added["live_deltas"]) == 1, added["live_deltas"]
    added_event = added["live_deltas"][0]
    assert added_event["kind"] == "delta"
    assert added_event["delta_type"] == "tag_add"
    assert added_event["seq"] > first["cursor"]
    assert added_event["card_id"] == card_id
    assert added_event["tag"] == {"skill_id": skill_id, "label": "洛神"}
    assert not [
        record
        for record in added["records"]
        if record.get("delta_type") in ("tag_add", "tag_remove")
    ], "人类记录流仍不转发标签 delta"
    own_card = next(
        card for card in added["snapshot"]["self_hand"] if card["card_id"] == card_id
    )
    assert own_card["tags"] == [{"skill_id": skill_id, "label": "洛神"}]

    session.engine.clear_card_tags(CardTagClear.TURN_END)
    removed = registry.view(
        session, after=added["cursor"], logs_after=added["log_seq"]
    )
    assert len(removed["live_deltas"]) == 1, removed["live_deltas"]
    removed_event = removed["live_deltas"][0]
    assert removed_event["delta_type"] == "tag_remove"
    assert removed_event["seq"] > added["cursor"]
    assert removed_event["card_id"] == card_id
    assert removed_event["tag"] == {"skill_id": skill_id, "label": "洛神"}

    # 公开区：同一张牌进弃牌堆后再挂标签 ⇒ 快照带标签、live 通道也带（牌面公开可见）。
    player = session.engine.state.player(seat)
    player.hand.remove(card_id)
    session.engine.state.discard.append(card_id)
    session.engine.add_card_tag(card_id, tag)
    public = registry.view(session, after=removed["cursor"], logs_after=removed["log_seq"])
    public_card = next(
        card for card in public["snapshot"]["discard"] if card["card_id"] == card_id
    )
    assert public_card["tags"] == [{"skill_id": skill_id, "label": "洛神"}]
    assert [event["card_id"] for event in public["live_deltas"]] == [card_id]

    # 反面：同一张牌进了别人的手牌 ⇒ 牌面不可见，live 通道连标签名都不发。
    session.engine.clear_card_tags(CardTagClear.TURN_END)
    session.engine.state.discard.remove(card_id)
    session.engine.state.player((seat + 1) % session.rule_config.player_count).hand.append(
        card_id
    )
    session.engine.add_card_tag(card_id, tag)
    hidden = registry.view(
        session, after=public["cursor"], logs_after=public["log_seq"]
    )
    assert hidden["live_deltas"] == [], "看不到牌面时，标签旁路也必须整条裁掉"
    assert "洛神" not in json.dumps(hidden["snapshot"], ensure_ascii=False)


def test_face_visible_tags_ride_the_pending_views_own_hand_card() -> None:
    """询问载荷的内嵌视角（自己手牌）同样带标签；不是只在快照接口里补。"""
    from sgs.data import CardTagType
    from sgs.state import CardTag

    session = Session(seed=7, ai="random", timeout_seconds=None, player_count=4)
    card_id = session.engine.state.player(session.human_seat).hand[0]
    session.engine.add_card_tag(
        card_id,
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=session.human_seat,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    payload = pending_payload(session)
    view = payload["view"]
    card = next(item for item in view["self_hand"] if item["card_id"] == card_id)
    assert card["tags"] == [
        {"skill_id": "hero.jie_zhenji.luoshen", "label": "洛神"}
    ]


def test_face_visible_card_tags_are_present_on_the_all_knowing_hero_zone_view() -> None:
    """``viewer=None``（回放 / 全知）仍带标签；非宿主查看者拿不到牌与标签。"""
    from types import SimpleNamespace

    from sgs.data import CardTagType
    from sgs.state import CardTag

    pack = load_content_pack(deck_profile="standard_108")
    zone_card = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="jie_luxun", hand=(zone_card,)), SeatSpec()],
        deck=tuple(card_id for card_id in range(30) if card_id != zone_card),
    )
    engine = Engine.from_state(state, seed=1)
    engine.place_on_hero_card(
        None,
        owner=0,
        skill_id="hero.jie_luxun.qianxun",
        holder=0,
        cards=state.refs((zone_card,)),
    )
    # 放到武将牌上之后再挂标签：放置本身会 prune 一次"来源实例已消失"的标签。
    state.card_tags[zone_card] = (
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=0,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    session = SimpleNamespace(engine=engine, human_seat=0, pack=pack)

    all_knowing = seat_hero_zones(session, 0, viewer=None)
    assert all_knowing and all_knowing[0]["cards"][0]["tags"] == [
        {"skill_id": "hero.jie_zhenji.luoshen", "label": "洛神"}
    ], "全知通道仍要看到牌面标签"

    non_host = seat_hero_zones(session, 0, viewer=1)
    assert non_host and non_host[0]["cards"] == [], "非宿主仍拿不到牌面 / 标签"


def test_the_web_snapshot_reveals_a_seat_marked_identity_visible() -> None:
    """M5 亮明效果的投影入口：字段一旦写进状态，网页快照立刻带标签。

    本票不新增亮明效果（不加 delta），故写字段的**产品调用点**要等 M5；这里用真的
    ``visible_snapshot`` 走完整投影 / 展示链路，证明读取方不是只读合成 ``project``。
    """
    session = Session(seed=67, ai="random", timeout_seconds=None, player_count=5)
    target = next(
        player
        for player in session.engine.state.players
        if player.identity is not Identity.LORD and player.alive
    )
    target.identity_visible = True

    snapshot = visible_snapshot(session)
    payload = next(p for p in snapshot["players"] if p["seat"] == target.seat)

    assert payload["identity"] == target.identity.value, "字段为真 ⇒ 身份可见"
    assert payload["identity_label"] in ("主公", "忠臣", "反贼", "内奸")


def test_the_web_snapshot_reads_true_chained_and_wine_from_the_state() -> None:
    """真值走完整 ``visible_snapshot``：座位字段不是只在 ``project`` 里可读。"""
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=5)
    target = session.engine.state.players[1]
    target.chained = True
    target.wine_active = True

    snapshot = visible_snapshot(session)
    payload = next(p for p in snapshot["players"] if p["seat"] == target.seat)

    assert payload["chained"] is True
    assert payload["wine_active"] is True


def test_a_bare_query_rebuilds_transformed_source_cards_from_the_query_itself() -> None:
    """409 拿不到引擎：来源牌从询问自己的视角 / 选择面里找，不给空来源就完事。"""
    from sgs.state import CardRef, Slot, Zone, ZoneRef

    pack = load_content_pack(deck_profile="standard_108")
    source_id = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hand=(source_id,)), SeatSpec(hp=4)],
        deck=tuple(range(10)),
    )
    view = project(state, 0)
    virtual = CardRef(
        card_id=-3, type="slash", name="杀", virtual_sources=(source_id,)
    )
    query = SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="提供一张【杀】继续使用",
        legal_actions=(),
        view=view,
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 1)),
        slots=(Slot(ref=ZoneRef(Zone.HAND, 0), card=virtual),),
    )

    payload = pending_payload(query, human_seat=0)

    card = payload["slots"][0]["card"]
    assert card["kind"] == "transformed"
    assert [item["card_id"] for item in card["source_cards"]] == [source_id]
    assert payload["prompt_display"] is None, "没有候选时显式不给提示契约，不伪造默认动作"


# ---------------------------------------------------------------------------
# U1-04b 描述全文：43 个牌名 + 145 条技能（独立内容文件，不进引擎 / 录像）
# ---------------------------------------------------------------------------

MILITARY_CARD_TYPE_IDS = frozenset(
    {
        "fire_slash",
        "thunder_slash",
        "wine",
        "supply_shortage",
        "fire_attack",
        "iron_chain",
        "silver_lion",
        "vine_armor",
        "ancient_scimitar",
        "vermilion_feather_fan",
        "hualiu",
    }
)
"""U1-04b 预写的 11 个军争牌名 id；M5-01a 起已并入内容包，本清单保留作独立核对。"""


def test_every_card_name_and_skill_id_has_a_description() -> None:
    """覆盖测试：32 个标准牌名 + 11 个军争预写牌名 + 145 条技能一条不缺。

    缺一条时断言消息**直接列出缺的 key**（不是只报一个总数）——这是票面的验收判据。
    多余 / 拼错的 key 也一并拦：否则「43 条」可以是 42 条真条目 + 1 条错拼。
    """
    from sgs.skills import CATALOG

    from sgs_web.descriptions import CARD_DESCRIPTIONS, SKILL_DESCRIPTIONS

    standard = {card_type.id for card_type in load_content_pack(deck_profile="standard_108").card_types}
    expected_cards = standard | MILITARY_CARD_TYPE_IDS
    # mo-caozhi 票 01 / FW03：`standard.json` 新增实体基本牌 `chouli`（【愁醴】四张）⇒
    # 标准档 32 → 33 个牌型、边界 43 → 44。边界数字跟着内容包走，不是"再多一个就放宽"。
    assert len(expected_cards) == 44, f"牌名边界漂了：标准 {len(standard)} + 军争 {len(MILITARY_CARD_TYPE_IDS)}"

    missing_cards = sorted(expected_cards - set(CARD_DESCRIPTIONS))
    assert not missing_cards, f"descriptions.json 缺牌名条目：{missing_cards}"
    stale_cards = sorted(set(CARD_DESCRIPTIONS) - expected_cards)
    assert not stale_cards, f"descriptions.json 有陈旧 / 拼错的牌名条目：{stale_cards}"

    expected_skills = set(CATALOG)
    # yijiang-2014 票 03：一将成名-2014·顾雍【慎行】⇒ 199 → 200；票 09 补【秉壹】⇒ 201；
    # 票 08（W4b）补陈群【法恩】⇒ 202。
    # yijiang-2014-round2 票 01（W3）：界沮授移动版两条（渐营 / 矢北）⇒ 202 → 204。
    # yijiang-2014-round2 票 11（P2）：界陈群移动版补【法恩】⇒ 204 → 205。
    # yijiang-2014-round2 票 13（P4）：界顾雍移动版补【秉壹】⇒ 205 → 206。
    # sp5-pangtong-liuqi 票 01 / 02：SP庞统 3 + 刘琦 2 ⇒ 215；
    # shan-baozuoci 票 04：山包·左慈 2 ⇒ 217。
    # shiji-zhi 票 01：神郭嘉 4 ⇒ 221；shiji-zhi-luotong-chenzhen 票 02：陈震 1 ⇒ 222；
    # shiji-zhi-luotong-chenzhen 票 01：骆统【勤政】⇒ 223。
    # sp1-sunshangxiang-maliang 票 01：马良【自书】【应援】⇒ 225。
    # bingshi-jie 票 01：势赵云两条（武翊 / 摧锋）⇒ 232 → 234。
    # m7-script-mode 票 26：遗物六条（`relic.*`）⇒ 236 → 242。
    # m7-script-mode 票 27：NPC 技能四条（`npc.*`）⇒ 242 → 246。
    # 背水批·票 02 / 03：谋田豫两条（震袭 / 扬师）⇒ 275 → 276。
    # xiuli-qiankun-1 票 01：凌操【独进】⇒ 284 → 285。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】⇒ 288 → 289。
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】/【明哲】⇒ 297 → 299；
    # 票 05：诸葛瑾【缓释】⇒ 299 → 300。
    # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】/【激将】⇒ 300 → 302（章武先摘出）；
    # 票 03：【章武】随框架件 F1 / F2 收编 ⇒ 305 → 306。
    # bingshi-shi-zhonghui 票 12：势钟会四条（肆恣 / 挟志 / 迂难 / 克昌）⇒ 312 → 316。
    # xing-ganning 票 03：星甘宁两条（锦帆 / 射却）⇒ 316 → 318。
    # shanbao-jiangwei 票 01：姜维三条 ⇒ 330 → 333。
    # mou-gong-neng-zhangliao-guanyu 票 01：谋张辽两条 ⇒ 336 → 338；票 04：谋关羽两条 ⇒ 338 → 340。
    # shan-shenzhaoyun 票 08a：神赵云两条（绝境 / 龙魂）⇒ 345 → 347。
    # script-batch-2 票 02：孙子兵法遗物 ⇒ 347 → 348。
    # jie-huo-dianwei 票 02：界典韦移动版【强袭】⇒ 377 → 378。
    # sp8-luzhi 票 01：鲁芝【清忠】/【卫境】⇒ 378 → 380。
    # jie-huo-pangde 票 01：界庞德移动版【马术】/【鞬出】⇒ 380 → 382。
    # jie-shan-batch 票 01：界蔡文姬两条 ⇒ 400 → 402；票 02：界邓艾三条 ⇒ 402 → 405；
    # 票 03：界姜维三条 ⇒ 405 → 408；票 04：界左慈两条 ⇒ 408 → 410。
    # mo-realm 票 02：魔曹植「幽思境」的魔境效果定义（`carrier=REALM`）补进 `skills`
    # 描述（票 01 留下的那条等式）⇒ 415 → 416。
    # doudizhu 票 07：地主两条模式规则技能（飞扬 / 跋扈）⇒ 421 → 423。
    assert len(expected_skills) == 433, f"CATALOG 技能数变了：{len(expected_skills)}"
    missing_skills = sorted(expected_skills - set(SKILL_DESCRIPTIONS))
    assert not missing_skills, f"descriptions.json 缺技能条目：{missing_skills}"
    stale_skills = sorted(set(SKILL_DESCRIPTIONS) - expected_skills)
    assert not stale_skills, f"descriptions.json 有陈旧 / 拼错的技能条目：{stale_skills}"

    for key, text in {**CARD_DESCRIPTIONS, **SKILL_DESCRIPTIONS}.items():
        assert isinstance(text, str) and text.strip(), f"{key} 的描述是空串"
        assert len(text) >= 10, f"{key} 的描述过短，疑似占位：{text!r}"


def test_the_transformation_entries_distinguish_product_and_source() -> None:
    """票面判据：纯虚拟牌 / 转化牌的描述要说清「产物」与「来源」的区别。

    这些条目会被 U1-02 的悬停原样显示；只断言“有文本”会让文案退化成官方牌面而不再
    解释产物 / 来源，玩家就分不清「【闪】当【杀】」到底是哪张牌在生效。
    """
    from sgs_web.descriptions import CARD_DESCRIPTIONS, SKILL_DESCRIPTIONS

    card_keys = (
        "slash",
        "dodge",
        "peach",
        "indulgence",
        "duel",
        "fire_slash",
        "thunder_slash",
        "serpent_spear",
        "vermilion_feather_fan",
    )
    for key in card_keys:
        text = CARD_DESCRIPTIONS[key]
        assert "产物" in text and "来源" in text, f"{key} 没写清产物 / 来源：{text}"

    skill_keys = (
        "hero.guanyu.wusheng",
        "hero.zhaoyun.longdan",
        "hero.daqiao.guose",
        "hero.huatuo.jijiu",
        "hero.diaochan.lijian",
        "equip.serpent_spear",
        "equip.eight_diagrams",
    )
    for key in skill_keys:
        text = SKILL_DESCRIPTIONS[key]
        assert "产物" in text and "来源" in text, f"{key} 没写清产物 / 来源：{text}"


def test_the_description_lookup_fails_closed_to_the_explicit_placeholder() -> None:
    """未知 key 必须显式得到「暂无描述」；查表键就是 ``CATALOG`` 的完整 skill_id。"""
    from sgs_web.descriptions import (
        CARD_DESCRIPTIONS,
        DESCRIPTION_FALLBACK,
        SKILL_DESCRIPTIONS,
        card_description,
        skill_description,
    )

    assert DESCRIPTION_FALLBACK == "暂无描述", "缺条目文案是界面契约的一部分，不能悄悄改"
    assert card_description("slash") == CARD_DESCRIPTIONS["slash"]
    assert card_description("no_such_card") == DESCRIPTION_FALLBACK
    assert card_description(None) == DESCRIPTION_FALLBACK, "空 key 也走同一条兜底，不返回空串"

    yiji = "hero.guojia.yiji"
    assert skill_description(yiji) == SKILL_DESCRIPTIONS[yiji]
    assert skill_description("hero.nobody.skill") == DESCRIPTION_FALLBACK
    assert skill_description(None) == DESCRIPTION_FALLBACK


# ---------------------------------------------------------------------------
# skill-detail-ux 票 01：术语表 + 引号迁移 + 术语分段读口（spec §2.1–§2.3 / §3）
# ---------------------------------------------------------------------------

TERM_NAMES = (
    "凶", "蓄力", "权", "田", "整肃", "营", "椎", "星", "铃", "霆", "扈",
    "北伐", "梦魇", "幽思境", "魔境", "愁醴", "鸷烈境", "整军", "化身",
)
"""spec §2.2「术语表 v1」的 19 条（独立真源：抄自签收稿，不从 `descriptions.json` 派生）。"""

_TONG_MING_TERMS = ("鸷烈境", "整军", "化身")
"""既是技能名又是术语表词条的三个名字（spec §2.1「同名时术语优先」⇒ 写 `「」`）。"""


def test_the_terms_table_covers_the_spec_vocabulary() -> None:
    """spec §2.2：19 条术语齐全、每条解释非空（空值在加载期就报错）。"""
    from sgs_web.descriptions import TERM_DESCRIPTIONS

    assert len(TERM_NAMES) == 19, "术语表 v1 的条数漂了"
    assert set(TERM_DESCRIPTIONS) == set(TERM_NAMES), (
        "descriptions.json 的 terms 段与 spec §2.2 不一致："
        f"缺 {sorted(set(TERM_NAMES) - set(TERM_DESCRIPTIONS))}"
        f" / 多 {sorted(set(TERM_DESCRIPTIONS) - set(TERM_NAMES))}"
    )
    for name, text in TERM_DESCRIPTIONS.items():
        assert isinstance(text, str) and text.strip(), f"术语 {name!r} 的解释是空串"


def test_the_term_lookup_fails_closed_and_trims_only_the_base_text() -> None:
    """术语读口：缺条目显式兜底（不返回空串）；展示文案只裁**基础文案**的「本仓」注记。"""
    from sgs_web.descriptions import (
        DESCRIPTION_FALLBACK,
        TERM_DESCRIPTIONS,
        display_term_description,
        term_description,
        trimmed_description,
    )

    assert term_description("凶") == TERM_DESCRIPTIONS["凶"]
    assert term_description("no_such_term") == DESCRIPTION_FALLBACK
    assert term_description(None) == DESCRIPTION_FALLBACK, "空名也走同一条兜底，不返回空串"
    assert term_description("") == DESCRIPTION_FALLBACK
    assert display_term_description("no_such_term") == DESCRIPTION_FALLBACK

    noted = [name for name, text in TERM_DESCRIPTIONS.items() if "本仓" in text]
    assert {"愁醴", "整军"} <= set(noted), (
        "愁醴 = 牌描述、整军 = 【整军】技能描述：复用来的基础文案带着「本仓」注记"
    )
    for name in noted:
        shown = display_term_description(name)
        assert shown == trimmed_description(TERM_DESCRIPTIONS[name])
        assert shown.strip() and "本仓" not in shown, f"术语 {name!r} 的展示文案还带注记"


def test_the_description_read_ports_preserve_newlines() -> None:
    """换行原样保留（spec §2.2 / §2.4）：服务端不 strip，`\\n` 交前端 `pre-line` 渲染。"""
    from sgs_web.descriptions import (
        TERM_DESCRIPTIONS,
        display_skill_description,
        display_term_description,
        skill_description,
        term_segments,
        trimmed_description,
    )

    # 独立真源：`hero.yuji_mobile.guohuo` 的可见文案以两个换行收尾（注记在它们之后）。
    raw = skill_description("hero.yuji_mobile.guohuo")
    assert "\n\n本仓" in raw, "取样条目必须真的带换行，否则这条断言是空转"
    assert display_skill_description("hero.yuji_mobile.guohuo").endswith("\n\n"), (
        "读口把可见文案的换行 strip 掉了"
    )
    assert trimmed_description("甲\n乙") == "甲\n乙", "裁注记只切「本仓」注记，不动内部换行"
    multiline = [name for name, text in TERM_DESCRIPTIONS.items() if "\n" in text]
    assert multiline, "术语解释支持换行（spec §2.2）：至少一条解释带 \\n"
    for name in multiline:
        assert "\n" in display_term_description(name), f"术语 {name!r} 的换行被读口 strip 了"
    text = "第一行\n「凶」\n第二行"
    assert "".join(segment["text"] for segment in term_segments(text)) == text, "分段弄丢了换行"


def test_term_segments_only_underline_registered_terms_inside_corner_quotes() -> None:
    """术语分段（spec §2.1 / §3）：只认 `「…」` 且整段精确匹配术语表；引号本身是普通文本。"""
    from sgs_web.descriptions import TERM_DESCRIPTIONS, term_segments

    hit = term_segments("弃置「凶」。")
    assert [segment["kind"] for segment in hit] == ["text", "term", "text"], hit
    assert hit[1]["text"] == "凶", "术语段只含词本身（引号不进下划线）"
    assert hit[0]["text"] == "弃置「" and hit[2]["text"] == "」。", "「」算普通文本段"
    assert "".join(segment["text"] for segment in hit) == "弃置「凶」。", "分段必须可原地拼回"

    miss = term_segments("「甲：摸2张牌/乙：回复1点体力」")
    assert [segment["kind"] for segment in miss] == ["text"], "命不中的「」整段算普通文本"
    assert miss[0]["text"] == "「甲：摸2张牌/乙：回复1点体力」"

    partial = term_segments("「凶残」")
    assert [segment["kind"] for segment in partial] == ["text"], "必须整段精确匹配，不做子串"
    assert partial[0]["text"] == "「凶残」"

    # ``“…”`` / ``【…】`` 不是术语容器（牌名 / 技能名不挂下划线）。
    for text in ("“凶”", "【凶】"):
        segments = term_segments(text)
        assert [segment["kind"] for segment in segments] == ["text"], f"{text} 不该命中术语"
        assert segments[0]["text"] == text

    # 同名术语优先：既是技能名又是术语表词条的三个名字，写 `「」` 才算术语。
    for name in _TONG_MING_TERMS:
        assert name in TERM_DESCRIPTIONS, f"{name} 必须在术语表里（spec §2.1 同名优先）"
        segments = term_segments(f"「{name}」")
        assert [segment["kind"] for segment in segments] == ["text", "term", "text"], segments
        assert segments[1]["text"] == name
        assert [segment["kind"] for segment in term_segments(f"【{name}】")] == ["text"], (
            f"【{name}】是技能容器，不是术语"
        )

    # 相邻命中：引号在两词之间仍是普通文本（可拼回原文）。
    adjacent = term_segments("「凶」「田」")
    assert [segment["kind"] for segment in adjacent] == [
        "text", "term", "text", "term", "text",
    ], adjacent
    assert "".join(segment["text"] for segment in adjacent) == "「凶」「田」"
    assert term_segments("") == []


def test_the_migrated_skill_text_keeps_the_quote_convention() -> None:
    """spec §2.1 / §2.3：迁移后 `skills` 段**可见**文案里，引号容器与内容一一对应。

    判定顺序 = 术语表（含愁醴）> 牌名（44 张）> 技能名（`hero_skill_names` ∪
    `NON_HERO_SKILL_NAMES`）> 原样不动，故可见文案里：

    - `「…」` 只装术语表里的词（同名术语与牌 愁醴 都写 「」）；
    - `【…】` 里没有牌名、也没有术语（同名术语优先 ⇒ 不留技能容器里）；
    - `“…”` 里没有技能名、也没有术语；
    - `本仓` 注记还在（迁移只动可见文案），裁切后的可见文案非空；3 处 Markdown `**` 没了。
    """
    from sgs.data import hero_skill_names, load_hero_tables

    from sgs_web.descriptions import (
        SKILL_DESCRIPTIONS,
        TERM_DESCRIPTIONS,
        trimmed_description,
    )
    from sgs_web.display import NON_HERO_SKILL_NAMES

    card_names = {
        card_type.name for card_type in load_content_pack(deck_profile="standard_108").card_types
    }
    assert len(card_names) == 44, f"牌名边界漂了：{len(card_names)}"
    skill_names = set(NON_HERO_SKILL_NAMES.values())
    for table in load_hero_tables():
        for hero in table.heroes:
            skill_names.update(hero_skill_names(hero).values())
    assert len(skill_names) >= 200, "技能名表读空了，这批断言会空转"
    terms = set(TERM_DESCRIPTIONS)
    assert len(terms) == 19

    noted = 0
    for key, raw in SKILL_DESCRIPTIONS.items():
        visible = trimmed_description(raw)
        assert visible.strip(), f"{key} 裁掉注记后没有可见文案"
        if "本仓" in raw:
            noted += 1
            assert "本仓" not in visible, f"{key} 的注记没被裁掉"
            assert raw.startswith(visible), f"{key} 的可见文案不是原文前缀"
        for inner in re.findall(r"「([^「」]*)」", visible):
            assert inner in terms, f"{key} 的「{inner}」不是术语表里的词"
        for inner in re.findall(r"【([^【】]*)】", visible):
            assert inner not in card_names, f"{key} 的【{inner}】是牌名（牌名写 “”）"
            assert inner not in terms, f"{key} 的【{inner}】是术语（同名术语优先 ⇒ 写 「」）"
        for inner in re.findall(r"“([^“”]*)”", visible):
            assert inner not in skill_names, f"{key} 的“{inner}”是技能名（技能名写 【】）"
            assert inner not in terms, f"{key} 的“{inner}”是术语（术语写 「」）"
    assert noted > 0, "「本仓」注记一条都不在了（迁移只许动可见文案）"

    for key in (
        "hero.jie_caocao.jianxiong",
        "hero.huangfusong.zhengjun_mark",
        "hero.zhujun.houfeng_mark",
    ):
        assert "**" not in trimmed_description(SKILL_DESCRIPTIONS[key]), (
            f"{key} 的可见文案还有 Markdown **（spec §2.3 的 3 处）"
        )
    bolded = [
        key for key, raw in SKILL_DESCRIPTIONS.items() if "**" in trimmed_description(raw)
    ]
    assert not bolded, f"可见文案里还有 Markdown **：{bolded}"


def test_the_migration_leaves_bare_registered_words_alone() -> None:
    """spec §2.3：裸露的登记词不自动套；同名时术语赢（鸷烈境 / 整军 / 化身 / 愁醴 写 「」）。"""
    from sgs_web.descriptions import SKILL_DESCRIPTIONS, trimmed_description

    def visible(key: str) -> str:
        return trimmed_description(SKILL_DESCRIPTIONS[key])

    # 谋刘备【章武】②：「蓄力点」是裸词（原样留着）；同段的“仁德”是技能名。
    zhangwu = visible("hero.mou_liubei.zhangwu")
    assert "你的蓄力点上限减半" in zhangwu, "裸露的登记词（蓄力）不得被自动套上 「」"
    assert "「蓄力」" not in zhangwu
    assert "因【仁德】获得过牌的角色" in zhangwu

    # 同名术语优先：整军（皇甫嵩技能名 + 术语）、化身（左慈技能名 + 术语）、
    # 愁醴（牌名 + 术语）在可见文案里都写 「」。
    assert "只由「整军」写下的标记产出" in visible("hero.huangfusong.zhengjun_mark")
    assert "作为「化身」牌" in visible("hero.zuoci.huashen")
    assert "花色相同的「愁醴」" in visible("hero.mo_caozhi.shuli")

    # 牌名写 “”：界关羽【武圣】的两个【杀】都迁成 “杀”。
    wusheng = visible("hero.jie_guanyu.wusheng")
    assert "当“杀”使用或打出" in wusheng
    assert "方块“杀”无距离限制" in wusheng

    # 认不出来的引号内容原样不动（选项行）。
    assert "【甲：摸2张牌/乙：回复1点体力】" in visible("hero.feng_guanyu.yiyun")


def test_the_card_and_skill_contracts_carry_the_server_side_description() -> None:
    """展示契约下发服务端**展示文案**：快照 / 候选 / 技能清单都带同一条 description。

    hero-portraits 票 05：技能清单的 `description` 是 `display_skill_description` 的裁切版
    （详情与首页右栏同源）；卡面仍走 `card_description`（卡面没有被裁的「本仓」注记）。
    """
    from sgs.state import CardRef

    from sgs_web.descriptions import card_description, skill_description
    from sgs_web.display import card_display

    # 换池历史：M6 票 15（41 → 43）seed 5 的人类是界马超（界将显示未接，`build_skills`
    # 拿不到条目）⇒ 重扫到 2；神吕蒙移动版进池（57 → 58）后 seed 2 的人类首问变成
    # 摸牌阶段的技能询问（候选无牌）⇒ 按同一判据（人类是标准版武将 + 首问有候选牌）
    # 从 1 重扫，首个命中 **seed 4**（关羽：首问 = 出牌阶段，3 张候选牌）。
    # jie-yijiang-2014-mobile 票 01/02 把默认池加到 95 / 64 后，seed 4 的人类首问不再带候选牌
    # ⇒ 按同一判据（人类是**标准版**武将 + 首问有候选牌）重扫到 **seed 19**（陆逊：5 张候选牌）。
    session = Session(seed=19, ai="random", timeout_seconds=None, player_count=4)
    snapshot = visible_snapshot(session)

    # 真产品路径：HTTP 门面拼的响应体（serve.GameRegistry.view）里就得有全文。
    from sgs_web.serve import GameRegistry

    body = GameRegistry(runs_dir="/tmp/unused").view(session, after=-1, logs_after=0)
    assert body["skills"], "响应体里没有技能清单，描述没有消费者"
    assert all(skill["description"] != "暂无描述" for skill in body["skills"]), body["skills"]
    assert all(card["description"] for card in body["snapshot"]["self_hand"]), "手牌描述没下发"

    cards = _visible_cards(snapshot)
    assert cards, "快照里必须有牌，否则这条断言是空转"
    for card in cards:
        assert card["description"] == card_description(card["type"]), card

    skills = build_skills(session, session.human_seat)
    assert skills, "人类座位至少有一条武将技能"
    from sgs_web.descriptions import display_skill_description

    for skill in skills:
        assert skill["description"] == display_skill_description(
            skill["skill_id"]
        ), skill
        assert skill["description"] != "暂无描述", f"CATALOG 里的技能不该缺条目：{skill['skill_id']}"

    pending = session.pending
    assert pending is not None
    payload = pending_payload(session)
    seen = 0
    for entry in payload["candidate_index"].values():
        card = entry["card"]
        assert card["description"] == card_description(card["type"]), card
        seen += 1
    assert seen > 0, "这条询问必须至少有一张候选牌，否则候选描述没有消费者"

    unknown = CardRef(card_id=-77, type="no_such_card", name="？")
    assert card_display(unknown)["description"] == "暂无描述", "缺条目路径由展示层显式兜底"


def test_the_ice_sword_description_says_two_cards_not_at_most_two() -> None:
    """D9.2 / 票 13：寒冰剑有牌必须弃满两张——展示内容不得再写「至多两张」。

    规则侧早已强制两张（`optional=False`、两轮逐张弃置），票 13 只改逐步文案；这句
    描述是同一口径的第二处文案，评审判定它仍停在「至多」。内容文件没有金录像，故这条
    只是内容断言：两个键都在、都把「至多」去掉。
    """
    from sgs_web.descriptions import card_description, skill_description

    card_text = card_description("ice_sword")
    skill_text = skill_description("equip.ice_sword")
    assert card_text and skill_text, "两处寒冰剑文案都必须有内容，否则这条断言是空转"
    for text in (card_text, skill_text):
        assert "至多两张" not in text, f"寒冰剑不得再写「至多两张」：{text}"
        assert "两张" in text, f"寒冰剑文案要写清是两张：{text}"


def test_the_description_content_stays_out_of_the_engine_journal() -> None:
    """描述只住接入层内容文件：不进引擎数据、不进记录流（金录像因此不变）。"""
    from sgs.data.models import CardType

    from sgs_web.descriptions import (
        CARD_DESCRIPTIONS,
        DESCRIPTIONS_PATH,
        SKILL_DESCRIPTIONS,
    )

    assert DESCRIPTIONS_PATH.is_relative_to(REPO_ROOT / "tools" / "sgs_web"), (
        f"描述必须住接入层 tools/sgs_web/，实际 {DESCRIPTIONS_PATH}"
    )
    assert "description" not in CardType.model_fields, "描述不得进引擎的牌名数据模型"

    session = Session(seed=5, ai="random", timeout_seconds=None, player_count=4)
    journal = dump_journal(session.records())
    assert '"description"' not in journal, "记录流里出现了 description 键（会打翻金录像）"
    for text in (*CARD_DESCRIPTIONS.values(), *SKILL_DESCRIPTIONS.values()):
        assert text not in journal, f"描述全文进了记录流：{text[:24]}…"


def test_the_static_frontend_does_not_copy_the_description_text() -> None:
    """文案只有一份：服务端的 ``descriptions.json``；static/*.js 不抄任何全文。

    读取行为（牌面 / 技能按钮的悬停 title）归 ``tests/support/ui_smoke.mjs`` 的
    U1-04d / U1-04e——它跑真前端脚本 + 真服务端形状，不是源码字符串断言。
    """
    from sgs_web.descriptions import CARD_DESCRIPTIONS, SKILL_DESCRIPTIONS

    static = REPO_ROOT / "tools" / "sgs_web" / "static"
    scripts = {path.name: path.read_text(encoding="utf-8") for path in static.glob("*.js")}
    for key, text in {**CARD_DESCRIPTIONS, **SKILL_DESCRIPTIONS}.items():
        for name, source in scripts.items():
            assert text not in source, f"{name} 硬编码了 {key} 的描述全文（必须由服务端下发）"


# ---------------------------------------------------------------------------
# U1-05 叙事契约：观察者过滤后的简易事件流（服务端生成，前端只渲染）
# ---------------------------------------------------------------------------

NARRATIVE_LINE = frozenset({"line", "divider"})
"""叙事条目的两种形态；前端只按 ``segments[].cls`` 上色，不再自己判断事实。"""

NARRATIVE_SEGMENT_CLASSES = frozenset(
    {
        "seat",
        "hero",
        "card",
        "card-fire",
        "card-thunder",
        "skill",
        "act",
        "dmg",
        "dmg-fire",
        "dmg-thunder",
    }
)
"""跨线颜色契约（U1-05）：``segments[].cls`` 的闭集 = ``static/style.css`` 里 ``.nar-*`` 的类名。

新增一种颜色要同时改这里与 CSS；不断言的话，服务端拼错一个类名只会安静地掉回默认色。
"""


def _record_payload(record: object) -> dict:
    """一条记录 → JSON 形态（真记录走 ``record_json``，已下发的录像记录原样返回）。"""
    if isinstance(record, dict):
        return record
    from sgs.engine import record_json

    return json.loads(record_json(record))


def _narrative(records, *, viewer, heroes, pack_id="standard", activations=()):
    from sgs_web.narrative import build_narrative

    return build_narrative(
        records,
        viewer=viewer,
        heroes=tuple(heroes),
        pack_id=pack_id,
        activations=activations,
    )


def _line_at(entries: list[dict], seq: int) -> dict | None:
    """某条记录对应的叙事行（同一 seq 只应有一行；分隔线与它共享 seq 时优先取 line）。"""
    matches = [entry for entry in entries if entry["seq"] == seq and entry["kind"] == "line"]
    return matches[0] if matches else None


def _line_text(entries: list[dict]) -> str:
    return "\n".join(entry["text"] for entry in entries if entry["kind"] == "line")


def test_the_narrative_is_a_flat_observer_readable_stream() -> None:
    """简易流 = 一条行动一行、只有人话：没有询问 / 帧 / 结算深度这些引擎话术。"""
    session = Session(seed=11, ai="random", timeout_seconds=None, player_count=4)
    _play_to_end(session)

    entries = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )

    assert entries, "完整一局必须生成叙事条目"
    assert {entry["kind"] for entry in entries} <= NARRATIVE_LINE
    for entry in entries:
        assert isinstance(entry["seq"], int) and entry["seq"] > 0, entry
        assert entry["text"], f"空条目：{entry}"
        if entry["kind"] == "line":
            assert entry["segments"], f"行没有分段：{entry}"
            assert "".join(seg["text"] for seg in entry["segments"]) == entry["text"], (
                f"text 与 segments 漂了：{entry}"
            )
            for segment in entry["segments"]:
                assert segment["cls"] in NARRATIVE_SEGMENT_CLASSES, segment
        else:
            assert "segments" not in entry, f"分隔线不该带颜色分段：{entry}"

    text = _line_text(entries)
    assert re.search(r"受到 \d+ 点伤害", text), f"没有伤害行：\n{text[:800]}"
    assert "发动【" in text, f"没有技能发动行：\n{text[:800]}"
    # 颜色分段的**生成**要在真对局上钉住（合成记录的用例只证明"来什么画什么"）：技能名必须
    # 落在 `skill` 类上——前端烟测 U1-05o2 改成"申报的类都画出来"之后，这一条是 `skill` 色
    # 真实的产出面（票 21 评审点出的覆盖缺口）。
    assert any(
        segment["cls"] == "skill"
        for entry in entries
        if entry["kind"] == "line"
        for segment in entry["segments"]
    ), f"真实对局的技能发动行没有分到 skill 类：\n{text[:800]}"
    # U4-06 / D14：牌堆→手牌写「摸牌」；非牌堆来源（顺 / 借刀 / 获得）才写「获得」。
    assert re.search(r"摸牌 \d+ 张牌|摸牌【", text), f"没有摸牌行：\n{text[:800]}"
    for forbidden in ("RESPOND", "SKILL_ACTIVATION", "PLAY_PHASE", "结算帧", "#"):
        assert forbidden not in text, f"叙事里漏出引擎话术 {forbidden!r}：\n{text[:800]}"


def test_the_narrative_uses_the_display_contract_for_cards_and_damage_colors() -> None:
    """火杀 / 雷杀显示「杀」且牌名 / 伤害数字分色（服务端查同一份展示契约）。"""
    from sgs.state import CardRef

    fire = CardRef(card_id=-9, type="fire_slash", name="火杀")
    thunder = CardRef(card_id=-10, type="thunder_slash", name="雷杀")

    def timing(seq: int, name: str, **extra) -> dict:
        return {
            "kind": "timing",
            "seq": seq,
            "timing": name,
            "frame_id": 1,
            "depth": 0,
            **extra,
        }

    def action(seq: int, kind: str, card: CardRef, targets: tuple[int, ...]) -> dict:
        return {
            "kind": "action",
            "seq": seq,
            "accepted": True,
            "action": {
                "kind": kind,
                "answers_seq": 0,
                "card": card.model_dump(mode="json"),
                "targets": list(targets),
            },
        }

    def hp(seq: int, seat: int, amount: int) -> dict:
        return {
            "kind": "delta",
            "seq": seq,
            "delta_type": "hp_change",
            "frame_id": 1,
            "depth": 0,
            "seat": seat,
            "before": 4,
            "after": 4 + amount,
            "amount": amount,
        }

    def query(seq: int, actor: int) -> dict:
        return {
            "kind": "query",
            "seq": seq,
            "query": {"kind": "PLAY_PHASE", "actor": actor, "prompt": ""},
        }

    records = [
        timing(1, "TURN_START", actor=0),
        timing(2, "PHASE_PLAY_START", actor=0),
        query(3, 0),
        action(4, "UseCard", fire, (1,)),
        timing(5, "DAMAGE_TAKE", actor=1, source=0, targets=[1], cards=[fire.model_dump(mode="json")]),
        hp(6, 1, -1),
        query(7, 1),
        action(8, "UseCard", thunder, (0,)),
        timing(9, "DAMAGE_TAKE", actor=0, source=1, targets=[0], cards=[thunder.model_dump(mode="json")]),
        hp(10, 0, -1),
    ]

    entries = _narrative(records, viewer=0, heroes=("guojia", "simayi"))
    use_fire = _line_at(entries, 4)
    use_thunder = _line_at(entries, 8)
    hurt_fire = _line_at(entries, 6)
    hurt_thunder = _line_at(entries, 10)
    assert use_fire is not None and hurt_fire is not None
    assert use_thunder is not None and hurt_thunder is not None

    assert "【杀】" in use_fire["text"] and "火杀" not in use_fire["text"]
    assert any(seg["text"] == "【杀】" and seg["cls"] == "card-fire" for seg in use_fire["segments"]), use_fire
    assert any(seg["text"] == "1" and seg["cls"] == "dmg-fire" for seg in hurt_fire["segments"]), hurt_fire
    assert any(seg["text"] == "【杀】" and seg["cls"] == "card-thunder" for seg in use_thunder["segments"]), use_thunder
    assert any(seg["text"] == "1" and seg["cls"] == "dmg-thunder" for seg in hurt_thunder["segments"]), hurt_thunder
    # 座位号 / 武将名 / 技能 / 动作的分色也在同一条契约里。
    assert any(seg["cls"] == "seat" for seg in hurt_fire["segments"]), hurt_fire
    assert any(seg["cls"] == "hero" and seg["text"].strip() == "司马懿" for seg in hurt_fire["segments"]), hurt_fire
    assert any(seg["cls"] == "act" for seg in hurt_fire["segments"]), hurt_fire


def test_the_narrative_tells_show_from_reveal_and_reads_old_card_reveal_as_show() -> None:
    """票 07（spec §2.2 / D8）：展示写「展示」、亮出写「亮出」；旧 `card_reveal` 走同一分支。

    **使用段**（`card_move` 的 `reason = USE`，同样是 hand → processing）既不是展示也不是
    亮出——它由 action 的「使用 / 打出」一行讲。这条边界钉在叙事与 `hold_ms` 两侧（后者
    见 `test_live_and_replay_payloads_carry_the_display_hold...`）：以后有人按"进处理区"
    重写判据，这里会红。
    """
    from sgs.state import CardRef

    def card(card_id: int, name: str, type_id: str = "slash") -> dict:
        return CardRef(card_id=card_id, type=type_id, name=name).model_dump(mode="json")

    def delta(seq: int, delta_type: str, **fields) -> dict:
        return {
            "kind": "delta",
            "seq": seq,
            "frame_id": 1,
            "depth": 1,
            "delta_type": delta_type,
            **fields,
        }

    records = [
        {"kind": "timing", "seq": 1, "timing": "TURN_START", "frame_id": 0, "depth": 0, "actor": 0},
        delta(
            2,
            "show",
            seat=0,
            cards=[card(11, "杀"), card(12, "闪", "dodge")],
            from_zone={"zone": "hand", "seat": 0},
        ),
        delta(
            3,
            "show",
            seat=0,
            cards=[card(13, "桃", "peach")],
            from_zone={"zone": "deck", "seat": None},
        ),
        delta(
            4,
            "card_move",
            reason="JUDGE",
            owner=0,
            cards=[card(14, "闪电", "trick")],
            from_zone={"zone": "deck", "seat": None},
            to_zone={"zone": "processing", "seat": None},
        ),
        delta(
            5,
            "card_move",
            reason="USE",
            owner=0,
            cards=[card(15, "桃", "peach")],
            from_zone={"zone": "hand", "seat": 0},
            to_zone={"zone": "processing", "seat": None},
        ),
        delta(6, "card_reveal", seat=0, card=card(16, "桃", "peach")),
        delta(7, "deck_reveal", seat=0, cards=[card(17, "闪", "dodge")]),
    ]
    entries = _narrative(records, viewer=0, heroes=("guojia",))

    hand_show = _line_at(entries, 2)
    deck_show = _line_at(entries, 3)
    reveal = _line_at(entries, 4)
    assert hand_show is not None and "展示" in hand_show["text"], hand_show
    assert "亮出" not in hand_show["text"], hand_show
    assert "【杀】" in hand_show["text"] and "【闪】" in hand_show["text"], hand_show
    assert deck_show is not None and "展示牌堆顶" in deck_show["text"], deck_show
    assert reveal is not None and "亮出" in reveal["text"], reveal
    assert "【闪电】" in reveal["text"], reveal
    assert _line_at(entries, 5) is None, "使用段（reason=USE）不写「亮出」，它由 action 一行讲"

    old_reveal = _line_at(entries, 6)
    old_deck = _line_at(entries, 7)
    assert old_reveal is not None and "展示" in old_reveal["text"], old_reveal
    assert "亮出" not in old_reveal["text"], old_reveal
    assert old_deck is not None and "展示牌堆顶" in old_deck["text"], old_deck


def test_live_and_replay_payloads_carry_the_display_hold_only_on_show_and_reveal(
    tmp_path: Path,
) -> None:
    """票 07（spec D8）：`hold_ms = 500×(N+1)` 只贴展示 / 亮出，实时与回放**同一个算点**。

    判据走两条真实产出路径：`serve.GameRegistry.view`（实时视图）与 `replay.load_run`
    （回放载荷）。**不进记录流**：这里只读网页载荷；引擎记录 / 录像文件一个字节都不动
    （`bash tools/check_goldens.sh` 另核）。使用段的 `card_move` 不得带 `hold_ms`。
    """
    from sgs_web.replay import load_run, save_run
    from sgs_web.serve import GameRegistry
    from sgs_web.visibility import is_reveal_move

    def holds(records: list[dict]) -> dict[int, int]:
        expected: dict[int, int] = {}
        for record in records:
            if record.get("kind") != "delta":
                continue
            if record.get("delta_type") == "show" or is_reveal_move(record):
                expected[int(record["seq"])] = 500 * (len(record.get("cards") or ()) + 1)
            else:
                assert "hold_ms" not in record, f"非展示记录被贴了 hold_ms：{record}"
        actual = {
            int(record["seq"]): int(record["hold_ms"])
            for record in records
            if "hold_ms" in record
        }
        assert actual == expected, (
            f"hold_ms 只该贴在 show / 亮出上；多 {sorted(set(actual) - set(expected))}；"
            f"少 {sorted(set(expected) - set(actual))}"
        )
        return actual

    session, _target = _fire_attack_damage_session()
    registry = GameRegistry(runs_dir="/tmp/unused")
    live = registry.view(session, after=-1, logs_after=0)
    live_holds = holds(live["records"])
    assert live_holds, "前置：火攻局至少一条展示（show）"
    use_moves = [
        record
        for record in live["records"]
        if record.get("delta_type") == "card_move" and record.get("reason") == "USE"
    ]
    assert use_moves, "前置：这一局有使用段"
    assert all("hold_ms" not in record for record in use_moves), (
        "使用 / 打出（reason=USE）不是亮出，不该硬停"
    )
    show_seqs = {
        int(record["seq"]) for record in live["records"] if record.get("delta_type") == "show"
    }
    assert show_seqs <= set(live_holds), "每一条 show 都要带 hold_ms"

    _play_to_end(session)
    save_run(tmp_path, session)
    name = next(path.stem for path in tmp_path.glob("*.jsonl"))
    run = load_run(tmp_path, name)
    replay_holds = holds(run["records"])
    shared = set(live_holds) & set(replay_holds)
    assert shared, "实时与回放必须能在同一条记录上对账（同一局）"
    assert all(live_holds[seq] == replay_holds[seq] for seq in shared), (
        "同一条记录在实时与回放里的 hold_ms 必须相同（一处计算、两条路径）"
    )


def test_the_display_hold_is_500_times_cards_plus_one_on_display_records_only() -> None:
    """票 07 验收的**具体数字**：火攻 1 张 = 1000ms、润微 3 张 = 2000ms、五谷 5 张 = 3000ms。

    `decorate_records_holds` 是唯一的算点（实时 / 回放两条路径都调它）；这里直接喂合成
    payload，用**字面量**钉公式，不读实现里的同一个算式（防止"测试跟着实现漂"）。使用段 /
    弃置 / 其它 delta 一个键都不许加。
    """
    from sgs.state import CardRef
    from sgs_web.projection import decorate_records_holds

    def cards(count: int) -> list[dict]:
        return [
            CardRef(card_id=100 + index, type="slash", name="杀").model_dump(mode="json")
            for index in range(count)
        ]

    def show(seq: int, count: int, zone: str = "hand") -> dict:
        return {
            "kind": "delta",
            "seq": seq,
            "delta_type": "show",
            "seat": 0,
            "cards": cards(count),
            "from_zone": {"zone": zone, "seat": 0 if zone == "hand" else None},
        }

    def move(seq: int, count: int, reason: str, to_zone: str = "processing") -> dict:
        return {
            "kind": "delta",
            "seq": seq,
            "delta_type": "card_move",
            "frame_id": 1,
            "depth": 1,
            "reason": reason,
            "owner": 0,
            "cards": cards(count),
            "from_zone": {"zone": "hand", "seat": 0},
            "to_zone": {"zone": to_zone, "seat": None},
        }

    payloads = [
        show(1, 1),
        show(2, 3, "deck"),
        move(3, 5, "PUT"),
        move(4, 4, "USE"),
        move(5, 2, "DISCARD", "discard"),
        {"kind": "delta", "seq": 6, "delta_type": "hp_change", "seat": 0, "amount": -1},
    ]
    decorate_records_holds(payloads)
    assert {
        payload["seq"]: payload["hold_ms"] for payload in payloads if "hold_ms" in payload
    } == {1: 1000, 2: 2000, 3: 3000}, (
        "500×(N+1)：1 张 1000 / 3 张 2000 / 5 张 3000"
    )
    assert all("hold_ms" not in payload for payload in payloads[3:]), (
        "使用段 / 弃置 / 非展示记录不许带 hold_ms"
    )


def test_the_narrative_hides_opponent_hand_and_deck_while_revealing_public_card_moves() -> None:
    """观察者过滤：牌堆 / 对手手牌只给张数，公开区的牌才给牌名；同一份记录换观察者会变。

    种子的判据（M6 P0 票 03 换池后重扫）：随机 4 人局的记录流里必须出现**手牌 → 手牌**的
    转手（这条测的正是"转手的牌对第三方仍只显示张数"）。换成 25 名启用池后 seed 11 不再
    出现这种移动，按同一判据从 1 起重扫到 seed 29（判据本身未放宽）。
    """
    session = Session(seed=29, ai="random", timeout_seconds=None, player_count=4)
    _play_to_end(session)
    records = session.records()
    payloads = [_record_payload(record) for record in records]
    first_turn = next(
        payload["seq"]
        for payload in payloads
        if payload.get("kind") == "timing" and payload.get("timing") == "TURN_START"
    )

    entries = _narrative(
        records,
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    checked = 0
    for payload in payloads:
        if payload.get("kind") != "delta" or payload.get("delta_type") != "card_move":
            continue
        if payload["seq"] <= first_turn:
            continue  # 开局发牌：不进叙事（见模块注释）
        to_zone = payload["to_zone"]
        from_zone = payload["from_zone"]
        if to_zone["zone"] != "hand" or int(to_zone["seat"]) == session.human_seat:
            continue
        if from_zone["zone"] not in ("deck", "hand"):
            continue
        if from_zone.get("seat") == session.human_seat:
            # 人类**自己交出去**的牌本来就对他可见（【仁德】等）：这一条测的是"别人的
            # 手牌不漏"，不是"自己给出去的牌也不许看"。M6 票 03 换池后 seed 29 的第一个
            # 转手正是人类给牌，故按可见性判据收窄断言范围（判据未放宽）。
            continue
        line = _line_at(entries, payload["seq"])
        assert line is not None, f"对手摸 / 拿牌的 {payload['seq']} 没有叙事行"
        assert "【" not in line["text"], f"对手手牌牌名漏进叙事：{line['text']}"
        # U4-06 / D14：牌堆来源写「摸牌」，手牌来源（转手）才写「获得」。
        wording = r"摸牌 \d+ 张牌" if from_zone["zone"] == "deck" else r"获得 \d+ 张牌"
        assert re.search(wording, line["text"]), line["text"]
        checked += 1
    assert checked >= 5, f"覆盖太少（只检查到 {checked} 次对手摸牌），断言谈不上机械"

    # 身份：开局逐座暗发；没有阵亡亮明时一条都不能出现。
    early = Session(seed=11, ai="random", timeout_seconds=None, player_count=4)
    early_entries = _narrative(
        early.records(),
        viewer=early.human_seat,
        heroes=early.hero_assignments,
        pack_id=early.pack.pack_id,
    )
    early_text = _line_text(early_entries)
    for label in ("主公", "忠臣", "反贼", "内奸"):
        assert label not in early_text, f"暗置身份 {label} 漏进叙事：\n{early_text[:800]}"

    # 牌堆：洗牌记录不进叙事（顺序只归引擎）。
    shuffle_seqs = {
        payload["seq"] for payload in payloads if payload.get("delta_type") == "deck_shuffle"
    }
    assert shuffle_seqs, "真一局里应当有洗牌记录，否则这条断言是空转"
    assert all(entry["seq"] not in shuffle_seqs for entry in entries), "洗牌记录进了叙事"

    # 同一份记录、换观察者：别人手里转手的牌对第三个座位仍然只显示张数。
    hidden_give = next(
        payload
        for payload in payloads
        if payload.get("kind") == "delta"
        and payload.get("delta_type") == "card_move"
        and payload["from_zone"]["zone"] == "hand"
        and payload["to_zone"]["zone"] == "hand"
        and payload["from_zone"]["seat"] is not None
        and payload["to_zone"]["seat"] is not None
    )
    outsider = next(
        seat
        for seat in range(session.rule_config.player_count)
        if seat not in (hidden_give["from_zone"]["seat"], hidden_give["to_zone"]["seat"])
    )
    outsider_entries = _narrative(
        records,
        viewer=outsider,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    outsider_line = _line_at(outsider_entries, hidden_give["seq"])
    assert outsider_line is not None and "【" not in outsider_line["text"], outsider_line
    receiver_entries = _narrative(
        records,
        viewer=hidden_give["to_zone"]["seat"],
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    receiver_line = _line_at(receiver_entries, hidden_give["seq"])
    assert receiver_line is not None and "【" in receiver_line["text"], (
        f"收牌的人看得到自己拿到的牌：{receiver_line}"
    )


def test_the_narrative_says_draw_for_the_deck_and_gain_for_other_origins() -> None:
    """D14：牌堆→手牌写「摸牌」，非牌堆来源（顺 / 借刀 / 获得）才写「获得」。

    与 :func:`test_the_narrative_uses_the_display_contract_for_cards_and_damage_colors`
    同一份合成记录形状：两行只差 `from_zone.zone`，措辞必须跟着换。
    """
    hidden = [
        {
            "card_id": 301,
            "type": "slash",
            "name": "杀",
            "suit": "spade",
            "rank": 7,
            "color": "black",
        }
    ]
    sword = [
        {
            "card_id": 302,
            "type": "qinggang_sword",
            "name": "青釭剑",
            "suit": "spade",
            "rank": 6,
            "slot": "weapon",
            "attack_range": 2,
            "color": "black",
        }
    ]

    def move(
        seq: int,
        cards: list[dict],
        *,
        from_zone: dict,
        to_zone: dict,
        reason: str,
    ) -> dict:
        return {
            "kind": "delta",
            "delta_type": "card_move",
            "frame_id": 0,
            "depth": 0,
            "seq": seq,
            "reason": reason,
            "owner": to_zone["seat"],
            "from_zone": from_zone,
            "to_zone": to_zone,
            "cards": cards,
        }

    records = [
        # 叙事从 `TURN_START` 起讲（开局发牌不进叙事）；这条只用于把 `started` 置真。
        {
            "kind": "timing",
            "timing": "TURN_START",
            "seq": 0,
            "frame_id": 0,
            "depth": 0,
            "actor": 0,
        },
        move(
            1,
            hidden,
            from_zone={"zone": "deck", "seat": None},
            to_zone={"zone": "hand", "seat": 1},
            reason="DRAW",
        ),
        move(
            2,
            sword,
            from_zone={"zone": "equip", "seat": 1},
            to_zone={"zone": "hand", "seat": 0},
            reason="LOSE",
        ),
    ]

    entries = _narrative(records, viewer=0, heroes=("guojia", "simayi"))
    draw_line = _line_at(entries, 1)
    gain_line = _line_at(entries, 2)
    assert draw_line is not None and gain_line is not None
    assert re.search(r"摸牌 \d+ 张牌", draw_line["text"]), draw_line["text"]
    assert "获得" not in draw_line["text"], (
        f"牌堆→手牌是「摸牌」，不是「获得」（D14）：{draw_line['text']}"
    )
    assert "【青釭剑】" in gain_line["text"] and "获得" in gain_line["text"], (
        f"非牌堆来源才写「获得」：{gain_line['text']}"
    )
    assert "摸牌" not in gain_line["text"], gain_line["text"]


def test_the_dimeng_swap_is_one_summary_line_with_counts_and_no_card_faces() -> None:
    """票 04：交换 = **一次原子交换** ⇒ 简易事件流只出现一条摘要，不写牌 id / 牌面。

    判据走**真实产出路径**：真引擎跑一段【缔盟】（``test_hero_lin`` 的构造局面与驱动），
    再把它的记录流喂给服务端叙事生成器与 ``visible_record``（牌桌 / 回放共用同一条链）。
    """
    import test_hero_lin as lin

    mine = (lin._cards("slash")[0], lin._cards("dodge")[0])
    hand_a = (lin._cards("ex_nihilo")[0],)
    hand_b = (lin._cards("duel")[0], lin._cards("peach")[0])
    # 座位 0 = 鲁肃、1 / 2 = 被交换的两人、3 = 凑满 4 人的空座（身份局没有 3 人布局）。
    seats = lin._lusu_seats(hand=mine, others=(hand_a, hand_b)) + [SeatSpec()]
    used = tuple(card for spec in seats for card in spec.hand)
    state = build_state(
        pack=lin.PACK,
        seats=seats,
        deck=deck_excluding(lin.PACK, *used),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine, _owner = lin._run_dimeng(state)

    swaps = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "hand_swap"
    ]
    assert len(swaps) == 1, f"一次交换恰一条 hand_swap：{swaps}"
    swap = swaps[0]
    assert (swap.a_lost, swap.a_gained, swap.b_lost, swap.b_gained) == (1, 2, 2, 1)

    entries = _narrative(engine.records, viewer=3, heroes=(), pack_id=state.pack_id)
    swap_lines = [entry for entry in entries if "交换了手牌" in entry["text"]]
    assert len(swap_lines) == 1, f"简易事件流里交换只该有一条摘要：{swap_lines}"
    line = swap_lines[0]
    assert line["seq"] == swap.seq
    assert line["text"] == (
        "座位1 与 座位2 交换了手牌（座位1 失去 1 张、获得 2 张；"
        "座位2 失去 2 张、获得 1 张）"
    ), line["text"]
    # **不含牌面**：卡牌段一律是 `【牌名】`；摘要里一个都没有。
    assert "【" not in line["text"], f"交换摘要写出了牌名：{line['text']}"
    assert all(segment["cls"] != "card" for segment in line["segments"]), line["segments"]
    # 交换本身不产生任何「亮出」行（票面 §1.2）。
    assert not [
        entry for entry in entries if entry["kind"] == "line" and "亮出" in entry["text"]
    ], "交换不该产生亮出事件"

    # 同一份事实（谁和谁换了、各几张）在人类下发的记录流里照旧可读。
    payload = visible_record(swap, viewer=3)
    assert (payload["a"], payload["b"]) == (1, 2)
    assert (payload["a_lost"], payload["a_gained"]) == (1, 2)
    assert (payload["b_lost"], payload["b_gained"]) == (2, 1)
    text = json.dumps(payload, ensure_ascii=False)
    for key in ("card_id", '"name"', '"suit"', '"rank"'):
        assert key not in text, f"交换摘要下发给人类时带牌面字段 {key}：{payload}"


def test_the_swapped_cards_never_reach_the_stage_while_they_are_in_processing() -> None:
    """票 04 的补正（用户 2026-12-12）：交换窗口里处理区那几张牌**不画**，对谁都一样。

    交换的四步 ``silent``（不落 ``card_move``），但牌真的在处理区：舞台的扣置判据读
    ``Engine.processing_concealed``（按移动形状维护，与落不落记录无关），
    ``display._processing_display`` 对集合里的牌**整张不画**。少维护这一份，任何在窗口里
    拿到视图的人都会看见四张正面的牌；而第三人的视图通常落在交换之后，才显得"没有牌"——
    这正是用户观察到的"两边名牌、别人没有"的来由。

    判据：交换停在【连营】的那一问时，**参与方**与**第三人**的 ``snapshot.processing``
    都是空的，且引擎那一侧确实是"扣置"状态（对照，证明确实有牌在处理区）。
    """
    import test_hero_lin as lin
    from sgs_web.serve import GameRegistry

    mine = (lin._cards("slash")[0],)
    hand_a = (lin._cards("ex_nihilo")[0], lin._cards("duel")[0])
    hand_b = (lin._cards("dodge")[0], lin._cards("peach")[0])
    state = lin.build_state(
        pack=lin.PACK,
        seats=[
            lin.SeatSpec(hero=lin.LU_SU, hp=3, hp_max=3, hand=mine),
            lin.SeatSpec(hero="mou_zhugejin", hp=3, hp_max=3, hand=hand_a),
            lin.SeatSpec(hero="jie_luxun", hp=3, hp_max=3, hand=hand_b),
        ],
        deck=lin.deck_excluding(lin.PACK, *mine, *hand_a, *hand_b),
        turn_seat=0,
        phase=lin.Phase.PLAY,
    )
    state.player(1).charge_points = 1
    engine = lin.Engine.from_state(state, seed=7)
    players = [
        lin._LuSuScript(activate=False),
        lin._MingzheSeat(),
        lin._LianyingSeatFor("hero.jie_luxun.lianying"),
    ]
    lin._drive(engine, players, lambda e: lin._play_idle(e, 0))
    lin._submit_dimeng(engine, 1, 2)
    lin._drive(
        engine,
        players,
        lambda e: (
            e.pending is not None
            and str(getattr(e.pending, "skill_id", "")) == "hero.jie_luxun.lianying"
        ),
    )
    assert state.processing != [], "对照：交换的牌停在处理区"
    assert engine.processing_concealed == frozenset(state.processing), (
        "处理区里的交换牌全部不公开"
    )

    def _snapshot(seat: int) -> dict:
        session = Session(
            seed=0,
            player_count=4,
            ai="random",
            human_seat=seat,
            hero_pool=None,
            timeout_seconds=None,
            pack=lin.PACK,
        )
        session.engine = engine
        payload = GameRegistry(runs_dir="/tmp/unused").view(
            session, after=-1, logs_after=0
        )
        return payload["snapshot"]

    assert _snapshot(1)["processing"] == [], "参与方（座位 1）也不画处理区那几张"
    assert _snapshot(2)["processing"] == [], "参与方（座位 2，正被问连营）同样不画"
    assert _snapshot(0)["processing"] == [], "第三人（座位 0）不画"
    assert _snapshot(1)["players"][1]["hand_count"] == 0, (
        "手牌读数：牌已交出去（张数照旧公开）"
    )


def test_the_swap_payload_names_the_own_cards_only_for_the_two_participants() -> None:
    """票 04 的交换动画数据面：``swap_out`` / ``swap_in`` **只发给交换的本人**。

    网页记录里那条 ``hand_swap`` 仍然只有计数（引擎记录流一个字节不动）；动画要的
    「换出 / 换入的是哪几张」由服务端按查看者补：本人拿自己的两份清单（换出 = 交换前的
    自己手牌、换入 = 对方的），**第三人一个键都没有**（只能画牌背）。
    """
    import test_hero_lin as lin
    from sgs_web.serve import GameRegistry

    mine = (lin._cards("slash")[0], lin._cards("dodge")[0])
    hand_a = (lin._cards("ex_nihilo")[0],)
    hand_b = (lin._cards("duel")[0], lin._cards("peach")[0])
    state = lin._dimeng_play_state(hand=mine, others=(hand_a, hand_b))
    engine, _owner = lin._run_dimeng(state)
    swap = next(
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "hand_swap"
    )
    assert (swap.a, swap.b) == (1, 2)

    def _entry_for(seat: int) -> dict:
        session = Session(
            seed=0,
            player_count=4,
            ai="random",
            human_seat=seat,
            hero_pool=None,
            timeout_seconds=None,
            pack=lin.PACK,
        )
        session.engine = engine
        payload = GameRegistry(runs_dir="/tmp/unused").view(
            session, after=-1, logs_after=0
        )
        return next(
            record for record in payload["records"] if record.get("seq") == swap.seq
        )

    a_entry = _entry_for(1)
    assert [card["card_id"] for card in a_entry["swap_out"]] == list(hand_a)
    assert [card["card_id"] for card in a_entry["swap_in"]] == list(hand_b)
    assert all(card.get("display_name") for card in a_entry["swap_in"]), (
        "换入的牌要按与手牌同一份卡面契约下发（前端直接画正面）"
    )
    b_entry = _entry_for(2)
    assert [card["card_id"] for card in b_entry["swap_out"]] == list(hand_b)
    assert [card["card_id"] for card in b_entry["swap_in"]] == list(hand_a)

    # 第三人（鲁肃本人，不在交换里）⇒ 一个键都没有：两条腿都只能画牌背。
    outsider = _entry_for(0)
    assert "swap_out" not in outsider and "swap_in" not in outsider, outsider
    assert (outsider["a"], outsider["b"]) == (1, 2), "谁和谁换了仍然是公开事实"
    assert (outsider["a_lost"], outsider["a_gained"]) == (1, 2)


def test_the_narrative_has_round_and_phase_dividers_before_the_lines_they_introduce() -> None:
    session = Session(seed=11, ai="random", timeout_seconds=None, player_count=4)
    _play_to_end(session)
    entries = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )

    dividers = [entry for entry in entries if entry["kind"] == "divider"]
    assert dividers, "简易流必须有轮次 / 阶段分隔"
    assert any("第 1 轮" in entry["text"] for entry in dividers), [e["text"] for e in dividers]
    assert any("出牌阶段" in entry["text"] for entry in dividers), [e["text"] for e in dividers]

    # 分隔线在它所引出的第一行**之前**（同一批增量里也不会反过来）。
    phase_index = next(
        index
        for index, entry in enumerate(entries)
        if entry["kind"] == "divider" and "出牌阶段" in entry["text"]
    )
    assert phase_index + 1 < len(entries)
    after = entries[phase_index + 1]
    assert after["seq"] >= entries[phase_index]["seq"], (entries[phase_index], after)

    # 轮次按 TURN_START 的“同一座位再次出现”累计——与服务端顶栏 / 前端 roundNumber 同口径：
    # 一个座位第一次行动时轮次不变（同一轮里每个座位都标「第 1 轮」），座位重复才进下一轮。
    round_dividers = [
        entry["text"] for entry in entries if entry["kind"] == "divider" and "轮" in entry["text"]
    ]
    assert round_dividers[0].startswith("第 1 轮"), round_dividers[:3]
    assert any(text.startswith("第 2 轮") for text in round_dividers), round_dividers[-5:]
    # 第 1 轮的标号只在真正回到第一个座位之前出现：每名玩家一次。
    first_round = [text for text in round_dividers if text.startswith("第 1 轮")]
    assert len(first_round) == session.rule_config.player_count, first_round


def test_the_card_seat_and_skill_names_come_from_the_data_tables() -> None:
    # 显式发将（座位 0 = 诸葛亮 + 启发式档）：本判据要一条**真会发动**的「观星」进叙事；
    # 启用池变化会让默认随机发将把诸葛亮挤出本局，故钉住武将而不是赌种子。
    session = Session(
        seed=11,
        ai="heuristic",
        timeout_seconds=None,
        player_count=4,
        heroes=("zhugeliang", "guanyu", "diaochan", "lvbu"),
    )
    _play_to_end(session)
    entries = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    text = _line_text(entries)

    from sgs.data import load_heroes

    table = load_heroes(session.pack.pack_id)
    names = []
    for hero_id in session.hero_assignments:
        hero = table.by_id(hero_id) if hero_id else None
        if hero is not None:
            names.append(hero.name)
    assert names, "本局必须有武将"
    for name in names:
        assert name in text, f"武将名 {name} 没进叙事：\n{text[:800]}"

    # 技能名从武将面数据来（不是 skill_id / 描述全文）。
    skill_actions = [
        record
        for record in session.records()
        if getattr(record, "kind", None) == "action"
        and getattr(getattr(record, "action", None), "kind", None) == "ActivateSkill"
    ]
    assert skill_actions, "本局必须有技能发动"
    assert "观星" in text, f"技能中文名没进叙事：\n{text[:800]}"


def test_the_narrative_names_jie_heroes_from_the_supplement_tables() -> None:
    """M6 票 19：简易事件流的座位名同样读**两张表**——界将不能退回引擎 id。

    叙事与投影共用"武将 id → 中文名"这一份读取面（`load_hero_tables` 的并集）。四席
    全是界将：``0号位界刘备`` 这样的写法必须出现，而 ``0号位jie_liubei`` 不能出现。
    """
    from sgs.data import hero_by_id

    session = Session(
        seed=11,
        ai="heuristic",
        timeout_seconds=None,
        player_count=4,
        heroes=("jie_liubei", "jie_guanyu", "jie_diaochan", "jie_lvbu"),
    )
    _play_to_end(session)
    entries = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    text = _line_text(entries)

    names = [
        hero_by_id(hero_id, pack_id=session.pack.pack_id).name
        for hero_id in session.hero_assignments
        if hero_id is not None
    ]
    assert len(names) == 4
    for name in names:
        assert name in text, f"界将名 {name} 没进叙事：\n{text[:800]}"
    for hero_id in session.hero_assignments:
        assert hero_id not in text, f"叙事里出现了引擎 id（应翻成中文名）：{hero_id}"


def test_the_session_view_carries_incremental_narrative_by_the_record_cursor() -> None:
    """HTTP 载荷：`after` 是**记录 seq 游标**；下一批只带 seq 更大的叙事，拼起来等于全量。"""
    from sgs_web.serve import GameRegistry

    # 种子取 12 而不是 11：将池加入火包 OL 卧龙诸葛后，seed 11 把人位发给了「无名」，
    # 【天成】在**游戏开始时**就有一个选项询问 ⇒ 建局那一刻还没有任何 action 记录，
    # 叙事因此合法地为空。判据不放宽（"建局响应必须带叙事"），按仓纪律**重新选种**。
    # jie-shan-batch 票 01：界蔡文姬进池 ⇒ 种子 12 的发将面又落到「游戏开始时就有询问」的将上
    #（建局响应叙事为空）⇒ 按同一条判据从 1 起重扫 ⇒ 1（4 条叙事）。
    session = Session(seed=1, ai="random", timeout_seconds=None, player_count=4)
    registry = GameRegistry(runs_dir="/tmp/unused")
    first = registry.view(session, after=-1, logs_after=0)
    assert first["narrative"], "建局响应必须带叙事"
    assert all(entry["seq"] > -1 for entry in first["narrative"])

    pending = session.pending
    assert pending is not None
    session.submit_answer(pending.legal_actions[0])
    after = first["cursor"]
    second = registry.view(session, after=after, logs_after=0)

    assert all(entry["seq"] > after for entry in second["narrative"]), (
        "增量里出现了已下发过的叙事条目"
    )
    full = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
        # 票 08：事件流的两条通道（记录 + 引擎发动缓冲）——全量对照也要带上，否则
        # 增量路径多出的"发动【X】"行会被误判成顺序不一致。
        activations=session.engine.skill_activations,
    )
    merged = first["narrative"] + second["narrative"]
    assert [entry["seq"] for entry in merged] == [entry["seq"] for entry in full], (
        "两批拼接后的序号 / 顺序与全量不一致"
    )
    assert [entry["text"] for entry in merged] == [entry["text"] for entry in full]


def test_the_replay_payload_uses_the_same_observer_filtered_narrative(tmp_path: Path) -> None:
    """录像接口也下发叙事（同一份生成器）；按人类座位过滤，不把对手手牌写进条目。"""
    from sgs_web.replay import load_run, save_run

    # shanbao-jiangwei 票 01：姜维进启用池 ⇒ 固定种子的配将变了，种子 11 的「对手摸牌」
    # 只剩 3 条（< 5，覆盖断言失效）。按既有做法只换失效的那一颗：种子 18 = 62 条。
    session = Session(seed=18, ai="random", timeout_seconds=None, player_count=4)
    _play_to_end(session)
    save_run(tmp_path, session)
    run = load_run(tmp_path, next(path.stem for path in tmp_path.glob("*.jsonl")))

    assert run["narrative"], "回放载荷必须带叙事条目"
    expected = _narrative(
        run["records"],
        viewer=run["meta"]["human_seat"],
        heroes=run["meta"]["heroes"],
        pack_id=run["meta"]["pack_id"],
    )
    assert run["narrative"] == expected, "录像叙事与生成器 / 人类座位不一致"

    # 载入的 JSON 记录与引擎模型走的是同一条生成路径：两侧结果逐条相同。
    engine_entries = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    assert run["narrative"] == engine_entries, "模型记录与 JSON 记录生成了不同的叙事"

    # 观察者过滤在回放载入路径上也成立：对手摸牌只给张数。
    # 判据用**同一份可见性函数**（`cards_visible`）：从**人类自己的手牌**交出去的那张
    # （顺 / 借刀 / 突袭）对查看者是可见的，写牌名不算泄露。
    from sgs_web.visibility import cards_visible

    records = run["records"]
    checked = 0
    for record in records:
        if record.get("kind") != "delta" or record.get("delta_type") != "card_move":
            continue
        if record["to_zone"]["zone"] != "hand":
            continue
        if record["to_zone"]["seat"] == run["meta"]["human_seat"]:
            continue
        if record["from_zone"]["zone"] not in ("deck", "hand"):
            continue
        if cards_visible(record, run["meta"]["human_seat"]):
            continue  # 来源是人类自己的手牌 ⇒ 牌面对查看者可见
        line = _line_at(run["narrative"], record["seq"])
        if line is None:
            continue  # 开局发牌不进叙事
        assert "【" not in line["text"], line
        checked += 1
    assert checked >= 5, f"回放观测过滤覆盖太少：{checked}"


def test_a_replay_without_a_human_seat_is_not_omniscient(tmp_path: Path) -> None:
    """没有人类座位的录像（全是 AI）不能因为"查不到查看者"退化成全知。

    回放页的简易档在 U1 仍按观察者过滤；``viewer=-1`` 是一个不存在的座位——公开区与
    阵亡亮明照写，隐藏手牌 / 牌堆顺序一条都不写。U2 的上帝视角开关才传 ``None``。
    """
    from sgs_web.narrative import NO_VIEWER
    from sgs_web.replay import load_run, save_run

    session = Session(seed=11, ai="random", timeout_seconds=None, player_count=4)
    _play_to_end(session)
    save_run(tmp_path, session)
    name = next(path.stem for path in tmp_path.glob("*.jsonl"))
    meta_path = tmp_path / f"{name}.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["human_seat"] = None
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )

    run = load_run(tmp_path, name)

    expected = _narrative(
        run["records"], viewer=NO_VIEWER, heroes=meta["heroes"], pack_id=meta["pack_id"]
    )
    assert run["narrative"] == expected, "无人类座位时回放简易流没有走无视角过滤"
    assert run["narrative"] != _narrative(
        run["records"], viewer=None, heroes=meta["heroes"], pack_id=meta["pack_id"]
    ), "NO_VIEWER 与上帝视角（None）必须是两套结果"

    checked = 0
    for record in run["records"]:
        if record.get("kind") != "delta" or record.get("delta_type") != "card_move":
            continue
        if record["to_zone"]["zone"] != "hand":
            continue
        if record["from_zone"]["zone"] not in ("deck", "hand"):
            continue
        line = _line_at(run["narrative"], record["seq"])
        if line is None:
            continue  # 开局发牌不进叙事
        assert "【" not in line["text"], line
        checked += 1
    assert checked >= 5, f"无人类座位的过滤覆盖太少：{checked}"


def test_the_narrative_game_end_names_the_winner_once() -> None:
    """2 人局（无身份）的终局行不能把同一个赢家写两遍（"座位N 获胜 · 获胜座位：座位N"）。"""
    session = Session(seed=7, ai="random", timeout_seconds=None, player_count=2)
    _play_to_end(session)

    entries = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    end = next((entry for entry in entries if entry["text"].startswith("对局结束")), None)
    assert end is not None, "完整一局必须有终局行"
    assert end["text"].count("获胜座位") == 1, end["text"]
    assert end["text"].count("获胜") == 1, end["text"]


def test_the_narrative_only_reveals_identities_the_journal_revealed() -> None:
    """身份行只由 ``identity_reveal``（阵亡亮明）驱动；开局暗发的座位一条都不写。

    与 :func:`test_the_narrative_hides_opponent_hand_and_deck_while_revealing_public_card_moves`
    的早期快照互补：那条钉"还没亮明时没有身份"，这条钉"亮明之后只写亮明了的那一座"。
    """
    from sgs.data import IDENTITY_LABELS

    # M6 票 18 换池（版本 50 → 54）后 seed 11 的座位 1 变成界将（叙事行缺武将名），
    # 按同一判据（每个座位都发到标准版武将）重扫到 seed 42。
    session = Session(seed=42, ai="random", timeout_seconds=None, player_count=4)
    _play_to_end(session)
    entries = _narrative(
        session.records(),
        viewer=session.human_seat,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    payloads = [_record_payload(record) for record in session.records()]
    revealed = {
        payload["seat"]: payload["identity"]
        for payload in payloads
        if payload.get("kind") == "delta" and payload.get("delta_type") == "identity_reveal"
    }
    assert revealed, "这一局必须有阵亡亮明，否则这条断言是空转"
    label_by_value = {
        getattr(identity, "value", str(identity)): label
        for identity, label in IDENTITY_LABELS.items()
    }

    lines = [entry for entry in entries if "亮明身份" in entry["text"]]
    assert len(lines) == len(revealed), (
        f"亮明行数 {len(lines)} 与 identity_reveal 数 {len(revealed)} 不一致："
        f"{[line['text'] for line in lines]}"
    )
    for line in lines:
        match = re.match(r"座位(\d+) .+亮明身份：(.+)$", line["text"])
        assert match is not None, line["text"]
        seat = int(match.group(1))
        assert seat in revealed, f"未亮明的座位 {seat} 出现在叙事里：{line['text']}"
        assert match.group(2) == label_by_value[revealed[seat]], line["text"]

    for seat in range(session.rule_config.player_count):
        if seat in revealed:
            continue
        assert not any(
            f"座位{seat}" in line["text"] and "亮明身份" in line["text"] for line in lines
        ), f"座位 {seat} 没有亮明记录，却有亮明行"


# ---------------------------------------------------------------------------
# U2-11（D4 / D10）：【五谷丰登】的服务端派生状态
#
# 这是**最高缝**：一次断言同时覆盖"亮牌弹窗能看见什么"（完整亮牌 + 获得者 + 目标条 +
# 当前目标）与"公开处理区不被查看者过滤误伤"。派生只读结算栈与记录流，**不改记录流**：
# 金录像 / 记录流字节在派生前后逐字节相等（本段最后一条钉住）。
# ---------------------------------------------------------------------------


class _HarvestDriver:
    """4 座构造局面的脚本参与者：座位 0 打五谷；可选在目标 0 上用无懈（及反无懈）。

    只用于构造"真会话走到五谷取牌步"的前置，不测规则本身；无懈窗口的识别用
    "栈顶帧是不是无懈"（反无懈窗口里栈顶是那张无懈的 USE / RESOLVE 帧）。
    """

    def __init__(self, *, nullify: bool, reverse: bool) -> None:
        self.nullify = nullify
        self.reverse = reverse
        self.used: set[str] = set()

    def respond(self, engine, query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == "harvest":
                    return action
            return next(a for a in query.legal_actions if isinstance(a, EndPhase))
        if query.kind == QueryKind.SELECT_CARDS:
            return query.legal_actions[0]
        if query.kind == QueryKind.RESPOND and query.cause is WindowCause.NULLIFY:
            top = engine.stack.frames[-1] if engine.stack.frames else None
            reversing = getattr(getattr(top, "data", {}).get("card"), "type", None) == "nullify"
            if (
                self.nullify
                and query.actor == 1
                and not reversing
                and getattr(query, "target", None) == 0
                and "first" not in self.used
            ):
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "nullify":
                        self.used.add("first")
                        return action
            if self.reverse and query.actor == 2 and reversing and "reverse" not in self.used:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "nullify":
                        self.used.add("reverse")
                        return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _harvest_game(
    *,
    nullify: bool = False,
    reverse: bool = False,
    dead_seat: int | None = None,
    ask_policy: AskPolicy | None = None,
):
    """构造一局 4 座局面并返回 ``(engine, driver)``：座位 0 手牌是五谷，牌堆有序。

    座位 1 / 2 的手牌按需放无懈（反无懈需要两张）。牌堆 = 其余实体牌，顺序即数据表顺序，
    故亮出的牌可预测；测试只比较"记录里亮出的集合 / 顺序"与载荷，不硬编码牌 id。

    ``dead_seat`` 让一个座位在构造期就阵亡：五谷的目标表**只收存活角色**（票 19 的
    "取 3 名目标"就是靠它造出来的），亮牌张数也是 3。``ask_policy`` 缺省是引擎口径
    （``None`` ⇒ 引擎缺省 OFF）；票 19 的真会话用**网页缺省**（``auto_skip`` ON），
    否则每个目标的无懈窗口都会问人类一次（`tests/test_web.py` 的库里口径是 OFF）。
    """
    from sgs.data import RuleConfig as _RuleConfig

    pack = _context_pack()
    harvest = cards_of_type(pack, "harvest")[0]
    nullifies = cards_of_type(pack, "nullify")
    used = {harvest}
    seats = [SeatSpec(hand=(harvest,)), SeatSpec(), SeatSpec(), SeatSpec()]
    if nullify or reverse:
        used.add(nullifies[0])
        seats[1] = SeatSpec(hand=(nullifies[0],))
    if reverse:
        used.add(nullifies[1])
        seats[2] = SeatSpec(hand=(nullifies[1],))
    if dead_seat is not None:
        seats[dead_seat] = SeatSpec(alive=False)
    deck = tuple(card_id for card_id in range(len(pack.deck.cards)) if card_id not in used)
    state = build_state(
        pack=pack,
        seats=seats,
        deck=deck,
        turn_seat=0,
        rule_config=_RuleConfig(first_seat=0),
    )
    engine = Engine.from_state(
        state, seed=1, ask_policy=AskPolicy() if ask_policy is None else ask_policy
    )
    return engine, _HarvestDriver(nullify=nullify, reverse=reverse)


def _drive_to_harvest_pick(engine, driver, seat: int):
    """推进到**指定座位**的五谷取牌询问并返回它；其余询问由 ``driver`` 脚本应答。"""
    for _ in range(4_000):
        query = engine.pending
        if query is not None and query.kind == QueryKind.SELECT_CARDS and query.actor == seat:
            return query
        if query is None:
            engine._step()
            if engine.finished:  # pragma: no cover - 构造局面不会走到终局
                raise AssertionError(f"还没走到座位 {seat} 的五谷取牌步，对局已结束")
            continue
        engine.submit(driver.respond(engine, query))
    raise AssertionError(f"步数上限内没有走到座位 {seat} 的五谷取牌步")


def _web_session_for(engine, *, human_seat: int) -> Session:
    """把**构造出来的引擎**包进一个真 :class:`Session`（``pending_payload`` 需要真会话）。

    只替换 ``engine``：``human_seat`` / ``pack`` 由会话自己的构造参数给；``participants``
    在本段之后不再使用（驱动由 :func:`_drive_to_harvest_pick` 负责）。
    """
    session = Session(
        seed=0,
        player_count=4,
        ai="random",
        human_seat=human_seat,
        hero_pool=None,
        timeout_seconds=None,
        pack=_context_pack(),
    )
    session.engine = engine
    return session


def test_a_real_session_derives_the_full_harvest_state_and_the_chain_key() -> None:
    """真会话（4 座构造局面）走到目标 1 的取牌步：载荷带齐亮牌 / 获得者 / 目标条 / 当前目标。

    目标 0 已取走第一张亮牌；目标 1 正在取牌。完整亮牌集合必须来自记录里那条
    ``deck → processing`` 的移动（帧私有 ``revealed`` 会每取一张缩短一次），位置不能变。
    """
    engine, driver = _harvest_game()
    first = _drive_to_harvest_pick(engine, driver, 0)
    first_payload = pending_payload(_web_session_for(engine, human_seat=0))
    first_harvest = first_payload["harvest"]
    assert first_harvest is not None
    key = first_harvest["key"]
    revealed_ids = [card["card_id"] for card in first_harvest["revealed"]]
    assert len(revealed_ids) == 4, "X = 存活角色数（4 座）"
    assert [card["taken_by"] for card in first_harvest["revealed"]] == [None] * 4
    assert [target["status"] for target in first_harvest["targets"]] == [
        "current", "pending", "pending", "pending",
    ]
    assert first_harvest["current"] == 0
    assert first_harvest["active"] is True

    # 目标 0 取第一张（= 第一张剩余亮牌）；同时钉"超时取第一张剩余亮牌"的服务端口径。
    fallback = fallback_action(first)
    assert isinstance(fallback, SelectCards), fallback
    assert fallback.picks == (0,)
    engine.submit(fallback)

    second = _drive_to_harvest_pick(engine, driver, 1)
    session = _web_session_for(engine, human_seat=1)
    before = dump_journal(session.records())
    payload = pending_payload(session)
    after = dump_journal(session.records())

    harvest = payload["harvest"]
    assert harvest is not None, "五谷结算中必须下发派生状态"
    assert harvest["key"] == key, "同一个链键跨 X 个目标（不同 seq / actor）不变"
    assert harvest["title"] == "五谷丰登", "标题读牌面名，前端不抄第二份"
    assert harvest["hint"] == HARVEST_REQUIREMENT
    assert harvest["source"] == 0
    assert [card["card_id"] for card in harvest["revealed"]] == revealed_ids, (
        "完整亮牌集合 + 亮牌顺序（含已被取走的）"
    )
    assert [card["taken_by"] for card in harvest["revealed"]] == [0, None, None, None]
    assert harvest["revealed"][0]["description"], "卡面展示字段随亮牌下发（悬停可读）"
    assert [target["seat"] for target in harvest["targets"]] == [0, 1, 2, 3]
    assert [target["status"] for target in harvest["targets"]] == [
        "taken", "current", "pending", "pending",
    ]
    assert harvest["targets"][0]["card"] == revealed_ids[0], "目标条带已拿走的牌 id"
    assert harvest["targets"][0]["seat"] == 0
    assert harvest["targets"][-1]["cancelled"] is False
    assert harvest["targets"][-1]["reason"] is None, "'先指定后取消'的保留位暂为 null"
    assert harvest["current"] == 1
    assert [slot["card"]["card_id"] for slot in payload["slots"]] == revealed_ids[1:], (
        "当前取牌面 = 剩余亮牌（按亮牌顺序）"
    )
    fallback = fallback_action(second)
    assert isinstance(fallback, SelectCards)
    assert fallback.picks == (0,), "超时 = 第一张剩余亮牌（服务端 fallback_action）"
    assert second.slots[0].card.card_id == revealed_ids[1]

    assert payload["context"]["requirement"] == HARVEST_REQUIREMENT
    assert payload["context"]["name"] == "五谷丰登"
    assert payload["harvest"]["revealed"][0]["card_id"] == revealed_ids[0]
    assert after == before, "派生是只读的：调用前后记录流逐字节不变"

    # 409 里附带的裸 Query 拿不到引擎 ⇒ 键仍在、值为 None（前端 fail-closed 不开窗）。
    bare = pending_payload(second, human_seat=1)
    assert bare["harvest"] is None


def test_a_nullify_window_in_a_harvest_resolution_still_carries_the_active_harvest_state() -> None:
    """D4 / review-fix 的生产时序证据：无懈窗口发生在**亮牌之后**。

    引擎的 ``reveal_harvest`` 落在 ``USE_AFTER_DESIGNATE_TARGET``，收集式无懈窗口落在
    ``RESOLVE_BEFORE_EFFECT``——所以无懈 / 反无懈的 ``RESPOND`` pending 上 ``harvest``
    仍然活跃、还有当前目标。前端"整段结算持续显示"因此不是为不可达状态加的 hack。
    若将来把亮牌挪到无懈窗口之后，这条会红：到时持久展示路径必须重新评估。
    """
    engine, driver = _harvest_game(nullify=True)
    window = None
    for _ in range(400):
        pending = engine.pending
        if pending is None:
            engine._step()
            if engine.finished:  # pragma: no cover - 构造局面不会走到终局
                break
            continue
        if pending.kind == QueryKind.RESPOND and pending.cause is WindowCause.NULLIFY:
            window = pending
            break
        engine.submit(driver.respond(engine, pending))
    assert window is not None, "没走到五谷的无懈窗口"

    harvest = harvest_state(engine)
    assert harvest is not None, "无懈窗口必须已经在亮牌帧之后"
    assert harvest["active"] is True
    assert harvest["revealed"], "无懈窗口打开时亮牌已经发生（D4 的持续显示依赖这一点）"
    assert harvest["current"] is not None

    payload = pending_payload(_web_session_for(engine, human_seat=window.actor))
    assert payload["kind"] == "RESPOND"
    assert payload["cause"] == "NULLIFY"
    assert payload["harvest"] is not None, "RESPOND 载荷同样要带 harvest（前端持久显示读它）"
    assert payload["harvest"]["key"] == harvest["key"]
    assert payload["harvest"]["current"] == harvest["current"]


def _registry() -> object:
    """一个空注册表（不登记会话、不落盘）：走到 ``view`` / ``answer`` / ``advance_clock`` 三条产品路由。"""
    from sgs_web.serve import GameRegistry

    return GameRegistry(runs_dir="/tmp/unused")


def _registry_view(session: Session, *, after: int = -1, logs_after: int = 0) -> dict:
    """一次真 ``view()`` 载荷（只建一个空注册表，不登记会话、不落盘）。"""
    return _registry().view(session, after=after, logs_after=logs_after)


def test_the_view_payload_carries_the_active_harvest_state_with_an_ai_pick() -> None:
    """D 方案（table-ux-overhaul 票 18）：**视图级** `harvest` = 与 `pending.harvest` 同一份派生。

    生产事实：五谷的整段结算里**只有一部分目标会变成一条 pending**——AI 目标的取牌在
    `Session.drive()` 内部同步答完，浏览器收不到那次询问。故"谁拿走了哪张"必须挂在**每一次
    视图下发**上（`view.harvest`），不能只挂询问载荷；客户端因此每一拍都能重画亮牌面。

    这里走到目标 1 的取牌步：目标 0（AI）已经拿走了第一张牌 ⇒ 视图级载荷里就要标出来。
    """
    engine, driver = _harvest_game()
    first = _drive_to_harvest_pick(engine, driver, 0)
    engine.submit(fallback_action(first))
    second = _drive_to_harvest_pick(engine, driver, 1)
    assert second.actor == 1
    session = _web_session_for(engine, human_seat=1)
    payload = _registry_view(session)
    harvest = payload["harvest"]
    assert harvest is not None, "结算中视图级 harvest 必须键恒在（不能只挂 pending）"
    pending_harvest = (payload["pending"] or {}).get("harvest")
    assert pending_harvest is not None
    assert harvest["key"] == pending_harvest["key"], "两处是同一个链键（同一份派生）"
    assert [card["taken_by"] for card in harvest["revealed"]] == [0, None, None, None], (
        "AI（座位 0）拿走的牌在**视图级**载荷里就标出来，不等下一条带 harvest 的询问"
    )
    assert [target["status"] for target in harvest["targets"]] == [
        "taken", "current", "pending", "pending",
    ]
    assert harvest["current"] == 1
    assert [card["taken_by"] for card in pending_harvest["revealed"]] == [0, None, None, None]
    # 结算结束后帧出栈 ⇒ 视图级同样是 None（键恒在：客户端 fail-closed 关窗）。
    for _ in range(4_000):
        pending = engine.pending
        if pending is None:
            engine._step()
            if engine.finished:  # pragma: no cover - 构造局面不会走到终局
                break
            continue
        engine.submit(driver.respond(engine, pending))
        if harvest_state(engine) is None:
            break
    assert harvest_state(engine) is None
    assert _registry_view(session)["harvest"] is None, "结算结束 ⇒ view.harvest 是 None"


def test_the_view_harvest_derivation_is_cached_by_the_record_cursor(monkeypatch) -> None:
    """轮询是最热入口：**没有新记录**的空转不许重扫整条记录流（票 18 / 票 01 的纪律）。

    缓存的键 =（记录条数, 五谷帧 id），由 `Session.harvest_cache` 持有；`view` 与 `pending`
    两处派生共用，故一次视图下发最多扫一次。
    """
    engine, driver = _harvest_game()
    first = _drive_to_harvest_pick(engine, driver, 0)
    engine.submit(fallback_action(first))
    second = _drive_to_harvest_pick(engine, driver, 1)
    session = _web_session_for(engine, human_seat=1)
    scans: list[int] = []
    original = _projection._harvest_revealed_ids

    def counting(*args, **kwargs):
        scans.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(_projection, "_harvest_revealed_ids", counting)
    before = len(engine.records)
    payload = _registry_view(session)
    assert payload["harvest"] is not None
    assert len(scans) == 1, f"一次视图下发只许扫一次记录流（实得 {len(scans)} 次）"
    # 空转（同一游标、没有新记录）：命中缓存，一次都不许再扫。
    empty = _registry_view(session, after=payload["cursor"], logs_after=payload["log_seq"])
    assert empty["harvest"] is not None
    assert len(engine.records) == before
    assert len(scans) == 1, f"空转轮询重扫了记录流（实得 {len(scans)} 次）"
    # 新记录（下一问的应答）⇒ 键变了，允许再扫一次。
    engine.submit(fallback_action(second))
    _registry_view(session, after=payload["cursor"], logs_after=payload["log_seq"])
    assert len(scans) == 2, f"新记录之后应恰好再扫一次（实得 {len(scans)} 次）"


# ---------------------------------------------------------------------------
# 票 19：五谷**逐目标**可见 —— drive() 在每名目标取牌后交还控制权
#
# 生产事实（票 18 的残余缺口）：AI 目标的取牌在 `Session.drive()` 里一次驱动跑完，浏览器只
# 收到最后一批记录。修法 = 接入层在**每名目标取牌后**让出一次（与票 14 的 L0 边界同一种
# 机制），中间状态由下一次取增量带走。下面三条都走**真会话 + 真 GameRegistry**（answer /
# advance_clock / view 三条产品路由），不造载荷。
# ---------------------------------------------------------------------------


def _harvest_pause_session(*, dead_seat: int | None = None) -> Session:
    """真会话停在**人类（座位 0）自己的出牌询问**上；人类手里有【五谷丰登】。

    参与者的询问策略取**网页缺省**（``auto_skip`` ON）：这是 `GameRegistry.create` 建出来的
    会话语义（引擎库层缺省 OFF）。不打开它，每个目标的无懈窗口都会问人类一次，测试就走不到
    "除了自己那一问之外没有任何 pending"的生产形状。
    """
    engine, _ = _harvest_game(dead_seat=dead_seat, ask_policy=AskPolicy(auto_skip=True))
    session = _web_session_for(engine, human_seat=0)
    session.drive()
    assert session.pending is not None
    assert session.pending.kind == QueryKind.PLAY_PHASE, session.pending.kind
    return session


def _post_action(
    registry, session: Session, payload: dict, action: dict
) -> dict:
    """走 `GameRegistry.answer`（HTTP ``/answer`` 的那条路）提交一条**载荷原样**的候选。"""
    return registry.answer(
        session,
        {"action": action},
        after=payload["cursor"],
        logs_after=payload["log_seq"],
    )


def _use_harvest(session: Session, registry) -> dict:
    """人类用出五谷，返回**自己取牌那一问**的应答视图（``pending`` 就是那条取牌询问）。"""
    payload = registry.view(session, after=-1, logs_after=0)
    use = next(
        action
        for action in payload["pending"]["legal_actions"]
        if (action.get("card") or {}).get("type") == "harvest"
    )
    payload = _post_action(registry, session, payload, use)
    pick = payload["pending"]
    assert pick is not None and pick["kind"] == "SELECT_CARDS", pick
    assert pick["harvest"]["current"] == 0
    return payload


def _pick_moves(payload: dict) -> int:
    """这一份视图自带的记录里，``processing → hand`` 的取牌移动有几条（票 19 的「不多停」）。

    一次暂停点应当**恰好**带走一条取牌移动：多于一条 = 停了两次并成一份（前一个看不见），
    零条 = 停在别的东西上。
    """
    count = 0
    for record in payload["records"]:
        if record.get("kind") != "delta" or record.get("delta_type") != "card_move":
            continue
        if (record.get("from_zone") or {}).get("zone") != "processing":
            continue
        if (record.get("to_zone") or {}).get("zone") != "hand":
            continue
        count += 1
    return count


def _pause_views(registry, session: Session, *, limit: int = 8) -> tuple[list[dict], dict | None]:
    """从"上一份视图已经把暂停点交出去"起，逐次取增量，收集**暂停点上的中间视图**。

    返回 ``(中间视图列表, 结算结束后的第一份视图)``；后者用于断言"结算完就不再停"。
    每一步都是产品路径：``advance_clock``（= GET 路由先驱动）+ ``view``。
    """
    views: list[dict] = []
    cursor = session.next_cursor(-1)
    for _ in range(limit):
        if session.finished:
            return views, None
        registry.advance_clock(session)
        payload = registry.view(session, after=cursor, logs_after=0)
        cursor = payload["cursor"]
        if payload["harvest"] is None:
            return views, payload
        views.append(payload)
        if payload["pending"] is not None:
            return views, payload
    raise AssertionError(f"步数上限内五谷结算没有结束：{len(views)} 份中间视图")


def _taken_cards(payload: dict) -> list[int | None]:
    return [card["taken_by"] for card in payload["harvest"]["revealed"]]


def test_each_harvest_target_pick_is_observable_in_a_view() -> None:
    """票 19：AI 目标的取牌**每一张都能在一份视图里读到**（票 18 缺的断言）。

    4 座、人类坐 0：人类自己取一张之后，其余三名 AI 各取一张。修法前这三张要等整段结算
    跑完（``harvest`` 变 ``None``）才一起反映；现在每取一张就有一份视图，``taken_by``
    恰好每次多一个非空项，且那份视图里 ``harvest`` 非空。
    """
    session = _harvest_pause_session()
    registry = _registry()
    pick_payload = _use_harvest(session, registry)

    # 人类取牌那一次的应答就是第一个暂停点：没有 pending、`view.harvest` 半程状态。
    # 走 `GameRegistry.answer`（HTTP ``/answer`` 那条路），因此连"同一趟不再补推一步"
    # 也一起钉住（否则这份应答里会并进下一名目标的取牌）。
    first = _post_action(registry, session, pick_payload, pick_payload["pending"]["legal_actions"][0])
    assert first["pending"] is None, "人类取完牌应当停在逐目标暂停点上（不越过下一名目标）"
    assert first["harvest"] is not None
    assert _taken_cards(first).count(None) == 3, "只拿走了人类自己那一张"
    assert _pick_moves(first) == 1, "一份中间视图恰好带走一条取牌移动"

    views, after_end = _pause_views(registry, session)
    assert after_end is not None and after_end["harvest"] is None, "整段结算结束后不再有 harvest"
    every = [first, *views]
    assert len(every) == 4, f"4 名目标 ⇒ 4 份中间视图（实得 {len(every)}）"
    assert len({view["harvest"]["key"] for view in every}) == 1, (
        "同一个链键跨 X 个目标不变（票 18 的派生键）"
    )

    # 判据逐条：连续两次取增量之间，`revealed[*].taken_by` 至少多一个非空项。
    taken = [_taken_cards(view) for view in every]
    for before, after in zip(taken, taken[1:]):
        gained = sum(
            1 for old, new in zip(before, after) if old is None and new is not None
        )
        assert gained == 1, f"每一拍应当恰好多一张牌被拿走：{before} -> {after}"
    assert [sum(1 for by in row if by is not None) for row in taken] == [1, 2, 3, 4]

    # 目标条四态跟着走：已拿的翻成 taken，当前目标一路前移，最后一帧没有当前目标。
    statuses = [[target["status"] for target in view["harvest"]["targets"]] for view in every]
    assert statuses == [
        ["taken", "current", "pending", "pending"],
        ["taken", "taken", "current", "pending"],
        ["taken", "taken", "taken", "current"],
        ["taken", "taken", "taken", "taken"],
    ], statuses
    assert [view["harvest"]["current"] for view in every] == [1, 2, 3, None]


def test_the_harvest_pause_stops_once_per_target() -> None:
    """票 19：取 3 名目标 ⇒ **恰好 3 次**中间视图，不多不少；每名目标只停一次。

    3 名目标靠"座位 3 阵亡"造出来（死者不进目标表，也不占亮牌份额）。判据两条，一条数
    视图，一条数**记录**：每份中间视图自带的记录窗口里**恰好**一条 ``processing → hand``
    的取牌移动——多于一条 = 两次暂停被并成一份（前一个看不见），零条 = 停在别的东西上。

    人类取牌这一步走 ``Session.submit_answer``（而不是 HTTP 那条路），因为"这一趟停在
    暂停点上"这件事**就是它的返回值**（``GameRegistry.answer`` 拿它决定同一趟不再补推）。
    """
    session = _harvest_pause_session(dead_seat=3)
    registry = _registry()
    pick_payload = _use_harvest(session, registry)
    assert [target["seat"] for target in pick_payload["pending"]["harvest"]["targets"]] == [
        0, 1, 2,
    ]
    assert session.submit_answer(fallback_action(session.pending)) is True, (
        "人类取牌之后 drive 应当停在逐目标暂停点上（返回值 = 这件事）"
    )
    first = registry.view(
        session, after=pick_payload["cursor"], logs_after=pick_payload["log_seq"]
    )

    views, after_end = _pause_views(registry, session)
    every = [first, *views]
    assert len(every) == 3, f"3 名目标 ⇒ 恰好 3 份中间视图（实得 {len(every)}）"
    assert [sum(1 for by in _taken_cards(view) if by is not None) for view in every] == [1, 2, 3]
    assert [_pick_moves(view) for view in every] == [1, 1, 1], (
        "每份中间视图恰好带走一条取牌移动（不多停 = 不并批、不少停 = 不跳过目标）"
    )
    # 最后一名目标取完 ⇒ 没有当前目标（目标条全绿），然后下一次取增量结算结束。
    assert [view["harvest"]["current"] for view in every] == [1, 2, None]
    assert [target["status"] for target in every[-1]["harvest"]["targets"]] == ["taken"] * 3
    assert after_end is not None and after_end["harvest"] is None


def test_the_harvest_pause_is_pure_driving_throttling() -> None:
    """票 19：暂停只改"这一次驱动停在哪"——**记录流逐字节不变**。

    同种子同参与者两局：一局经 :class:`Session`（会逐目标让出），一局直接
    ``Engine.run(...)``。记录流相等 ⇒ 暂停没有多问一次、没有重放一步、没有多抽一个随机数
    （这些都会改变记录或让 AI 的子流错位）。
    """
    engine, _ = _harvest_game(ask_policy=AskPolicy(auto_skip=True))
    session = _web_session_for(engine, human_seat=0)
    session.participants = tuple(RandomPlayer(ai_stream(1, seat)) for seat in range(4))
    drives = 0
    while not session.finished:
        session.drive()
        drives += 1
        assert drives < 10_000, "挂起驱动没有推进（活锁）"
    assert drives > 1, "这一局应当至少让出一次（五谷的逐目标暂停）"

    plain, _ = _harvest_game(ask_policy=AskPolicy(auto_skip=True))
    plain.run(tuple(RandomPlayer(ai_stream(1, seat)) for seat in range(4)))

    assert dump_journal(session.records()) == dump_journal(plain.records), (
        "逐目标暂停是纯驱动节流：记录流必须与一次性跑法逐字节相同"
    )


@pytest.mark.parametrize(("reverse", "expected"), [(False, "invalid"), (True, "taken")])
def test_the_harvest_state_tells_a_nullified_target_from_a_reverse_nullified_one(
    reverse: bool, expected: str
) -> None:
    """被无懈（最终没拿到）⇒ ``invalid``；无懈后被反无懈救回（照常拿牌）⇒ ``taken``。

    两者都由**记录**派生：目标处理完了没有（帧游标）+ 有没有它的 ``processing → hand``
    移动；不解析无懈链，故反无懈救回天然落在正常态（D10 的判定口径）。
    """
    engine, driver = _harvest_game(nullify=True, reverse=reverse)
    query = _drive_to_harvest_pick(engine, driver, 1)
    assert query.actor == 1
    payload = pending_payload(_web_session_for(engine, human_seat=1))
    harvest = payload["harvest"]
    assert harvest is not None
    first = harvest["targets"][0]
    assert first["seat"] == 0
    assert first["status"] == expected, harvest["targets"]
    if reverse:
        assert first["card"] == harvest["revealed"][0]["card_id"]
        assert harvest["revealed"][0]["taken_by"] == 0
        assert harvest["revealed"][1]["taken_by"] is None, "其余亮牌还没被拿走"
    else:
        assert first["card"] is None
        assert harvest["revealed"][0]["taken_by"] is None, "被无懈的目标一张都没拿"
    assert [target["status"] for target in harvest["targets"][1:]] == [
        "current", "pending", "pending",
    ]
    assert all(target["cancelled"] is False for target in harvest["targets"])


def test_the_public_processing_slots_survive_foreign_masking_but_watched_faces_do_not() -> None:
    """D4 / D10 的两难分开钉：**处理区是公开的**（AI 目标拿牌时亮牌不能被抹），
    **观看授予**仍只在应答者手里（【遗计】牌堆顶的牌面继续 fail-closed，票 12 不改判）。"""
    engine, driver = _harvest_game()
    _drive_to_harvest_pick(engine, driver, 1)
    session = _web_session_for(engine, human_seat=0)  # 查看者 0，询问者 1 ⇒ foreign
    payload = pending_payload(session)
    assert payload["harvest"] is not None and payload["harvest"]["revealed"]
    assert all(slot["card"] is not None for slot in payload["slots"]), (
        "五谷的处理区槽位是公开事实，foreign 下也要带牌面"
    )
    assert payload["revealed"] == [], "观看授予仍整份抹掉"

    # 非处理区的槽位 + 观看授予：同一条 masking 仍要隐藏牌面。
    state = engine.state
    pack = _context_pack()
    hand_card = cards_of_type(pack, "slash")[0]
    processing_card = state.processing[0]
    slots = (
        Slot(ref=ZoneRef(Zone.PROCESSING), card=state.card(processing_card)),
        Slot(ref=ZoneRef(Zone.HAND, 1), card=state.card(hand_card)),
    )
    query = SelectCardsQuery(
        seq=99,
        actor=1,
        timing=Timing.RESOLVE_AFTER_EFFECT,
        prompt="请从选择面里选择一张牌。",
        legal_actions=(),
        view=project(state, 1),
        spec=SelectionSpec(zones=(Zone.PROCESSING, Zone.HAND), total=(1, 1)),
        slots=slots,
        revealed=(state.card(hand_card),),
    )
    masked = pending_payload(query, human_seat=None)
    assert masked["slots"][0]["card"]["card_id"] == processing_card
    assert masked["slots"][1]["card"] is None, "别人的手牌槽位照旧 only-position"
    assert masked["revealed"] == [], "观看授予照旧不下发"


# ---------------------------------------------------------------------------
# qunying 票 03a：SelectionSpec 的座位维 + 真会话的跨座位公开区面
# ---------------------------------------------------------------------------


def test_the_selection_spec_omits_seats_until_a_face_declares_them() -> None:
    """票 03a §4 [G1]：``seats is None`` **不进序列化**（与 ``max_per_suit`` 同一姿态）。

    ``SelectionSpec`` 随 ``SelectCardsQuery`` 落记录流；多一个 ``"seats": null`` 会让所有
    带选牌询问的金录像字节变化。这里把缺省载荷的键集逐字钉住，并断声明了座位维时它才出现。
    """
    plain = SelectionSpec(zones=(Zone.EQUIP, Zone.JUDGE), total=(1, 1))
    data = plain.model_dump(mode="json")
    assert data == {
        "zones": ["equip", "judge"],
        "total": [1, 1],
        "per_zone": [],
        "optional": False,
        "sequential": False,
    }, f"缺省载荷逐字节不变（没有 seats / max_per_suit 这两个键）：{data}"

    cross = SelectionSpec(zones=(Zone.EQUIP, Zone.JUDGE), total=(1, 1), seats=(0, 2))
    assert cross.model_dump(mode="json")["seats"] == [0, 2], (
        "声明了座位维才写它（前端 isPublicZonePick 读的就是这一格）"
    )


def _qianxun_play_session() -> tuple[Session, int, int]:
    """真会话：4 人局，人类座位 = 「锋势」陆逊，停在**出牌阶段**（【谦逊】可发动）。

    局面：座 0 装备区一把武器（自己也在池里）；座 1 判定区一张**转化过的**延时锦囊
    （产物 = 乐不思蜀）；座 2 / 3 空场。返回 ``(会话, 座 0 的武器, 座 1 的转化牌)``。
    """
    from sgs.skills.virtual import transformed_card

    pack = _context_pack()
    sword = cards_of_type(pack, "qinggang_sword")[0]
    converted = cards_of_type(pack, "slash")[0]
    product_source = cards_of_type(pack, "dodge")[0]
    hand = (cards_of_type(pack, "slash")[1],)
    used = {sword, converted, product_source, hand[0]}
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="qunying_luxun", hand=hand, equip=(sword,)),
            SeatSpec(judge=(converted,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=tuple(
            card_id for card_id in range(len(pack.deck.cards)) if card_id not in used
        ),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    state.virtual_judge[converted] = transformed_card(state, (product_source,), "indulgence")

    session = Session(
        pack=pack,
        seed=1,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        human_seat=0,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.drive()
    pending = session.pending
    assert pending is not None and str(pending.kind) == "PLAY_PHASE", pending
    return session, sword, converted


def _session_at_the_qianxun_move_face() -> tuple[Session, int]:
    """真会话：**代价事件**（代价②）先结算 → **效果事件** → 效果②，停在 ``SELECT_CARDS``。

    用户 2026-11-22 裁定第 4 条：代价与效果是两个事件 —— 代价结算完技能**再次可发动**，
    第二次点的技能才进效果清单（两套清单各有自己的步骤）。
    """
    from sgs.skills import active as module
    from sgs.skills.hero_qunying import QIANXUN

    session, _sword, converted = _qianxun_play_session()
    pending = session.pending
    session.submit_answer(
        next(
            action
            for action in pending.legal_actions
            if getattr(action, "skill_id", None) == QIANXUN
        )
    )
    pending = session.pending
    assert pending is not None and str(pending.kind) == "SELECT_OPTION", pending
    assert str(pending.skill_id).endswith(":cost")
    session.submit_answer(
        next(
            action
            for action in pending.legal_actions
            if action.choice == module.QIANXUN_COST_DAMAGE
        )
    )
    pending = session.pending
    assert pending is not None and str(pending.kind) == "PLAY_PHASE", (
        f"代价清算之后回到出牌阶段（效果事件窗口）：{getattr(pending, 'kind', None)}"
    )
    # 效果事件：技能再次可发动，清单换成"选效果 + 该效果自己的步骤"。
    session.submit_answer(
        next(
            action
            for action in pending.legal_actions
            if getattr(action, "skill_id", None) == QIANXUN
        )
    )
    pending = session.pending
    assert pending is not None and str(pending.kind) == "SELECT_OPTION", pending
    assert str(pending.skill_id).endswith(":effect"), (
        f"效果事件的第一问是选效果：{pending.skill_id}"
    )
    session.submit_answer(
        next(
            action
            for action in pending.legal_actions
            if action.choice == module.QIANXUN_EFFECT_MOVE
        )
    )
    pending = session.pending
    assert pending is not None and str(pending.kind) == "SELECT_CARDS", pending
    return session, converted


def test_a_real_session_reaches_the_cross_seat_qianxun_field_face() -> None:
    """票 03a §5 的真会话读数：效果② 下发**一份**跨座位面（``spec.seats`` 非空、槽位跨两座）。

    读取方逐格核：``spec.zones`` = 装备 + 判定、``spec.seats`` = 有牌的存活座位（含自己）、
    每个槽位的 ``ref`` 带**真实座位**、牌面非空（公开区）；再把**别人座位**的那张牌交上去，
    目的地池由服务端按反查出来的源座位算（源座位不在池里），搬完产物不丢。
    """
    session, converted = _session_at_the_qianxun_move_face()
    pending = session.pending
    payload = pending_payload(session)

    assert payload["kind"] == "SELECT_CARDS"
    spec = payload["spec"]
    assert spec["zones"] == ["equip", "judge"], (
        f"面 = 装备区 + 判定区（含被转化的延时锦囊）：{spec}"
    )
    assert spec["seats"] == [0, 1], (
        f"seats = 有牌的存活座位（自己也在池里）：{spec.get('seats')}"
    )
    assert "max_per_suit" not in spec, "缺省字段照旧不进载荷"
    slots = payload["slots"]
    assert [
        (slot["ref"]["seat"], slot["ref"]["zone"]) for slot in slots
    ] == [(0, "equip"), (1, "judge")], (
        f"槽位覆盖两个座位：{[slot['ref'] for slot in slots]}"
    )
    assert all(slot["card"] for slot in slots), (
        "公开区：应答者的载荷里牌面可见（不是隐藏槽）"
    )

    # 交上**别人座位**的那张牌（面内位置 1）⇒ 下一个询问是目的地，池里没有座 1。
    session.submit_answer(
        next(action for action in pending.legal_actions if tuple(action.picks) == (1,))
    )
    destination = session.pending
    assert destination is not None and str(destination.kind) == "SELECT_OPTION", destination
    assert str(destination.skill_id).endswith(":to")
    assert {str(item) for item in destination.options} == {"seat:0", "seat:2", "seat:3"}, (
        "源座位（座 1）不列为目的地：它不是「另一名角色」"
    )
    assert {str(action.choice) for action in destination.legal_actions} == {"seat:0", "seat:2", "seat:3"}, (
        "源座位由选中的那张牌反查（座 1）⇒ 它不是合法目的地"
    )
    session.submit_answer(
        next(
            action
            for action in destination.legal_actions
            if str(action.choice) == "seat:2"
        )
    )
    state = session.engine.state
    assert list(state.player(2).judge) == [converted], "牌搬到了座 2 的判定区"
    assert converted not in state.player(1).judge, "源座位判定区已空"
    assert state.virtual_judge[converted].type == "indulgence", (
        "判定区 → 判定区的移动保持产物（乐不思蜀还是乐不思蜀）"
    )


def test_the_qianxun_payload_carries_the_cost_event_manifest_first() -> None:
    """[C2][G1] 真会话载荷：第一次下发的是**代价事件**清单（选代价 + 代价③ 的两小步）。

    读的是**真实产出路径**（真引擎 → 真 ``pending_payload``；候选 / 池不是手抄的）。
    效果步骤一条都不在代价清单里；再走**真的预览端点**证明"选③ 之后光标落在选装备牌上、
    选① 时这两步不存在"。
    """
    from sgs.skills import active as module
    from sgs.skills.hero_qunying import QIANXUN

    session, sword, _converted = _qianxun_play_session()
    pending = session.pending
    payload = pending_payload(session)
    steps = payload["preactivations"][QIANXUN]

    assert [step["name"] for step in steps] == ["cost", "equip", "product"], (
        f"代价事件 = 选代价 + 代价③ 的两小步：{[s['name'] for s in steps]}"
    )
    assert [step["kind"] for step in steps] == ["option", "card", "option"]
    assert steps[1]["wording"] == "代价③：选择一张装备牌（手牌 / 装备区）当作延时类锦囊的原料"
    assert steps[2]["wording"] == "代价③：选择当作哪一种延时类锦囊（乐不思蜀 / 兵粮寸断 / 闪电）"
    for branch_step in steps[1:]:
        assert branch_step["pool"], f"{branch_step['name']} 应当有候选行"
        for row in branch_step["pool"]:
            assert row["when"][0] == module.QIANXUN_COST_EQUIP, (
                f"分支行只挂在代价③ 上：{row['when']}"
            )
    equip_rows = {row["when"][0]: tuple(row["options"]) for row in steps[1]["pool"]}
    assert equip_rows[module.QIANXUN_COST_EQUIP] == (str(sword),), (
        f"代价③ 的原料 = 自己的装备牌：{equip_rows}"
    )
    assert not {"effect", "card", "to", "type"} & {step["name"] for step in steps}, (
        "效果事件的步骤一条都不许混进代价清单（[G1] 的前半）"
    )

    registry = _registry_with(session)
    seq = pending.seq
    status, after_three = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "cost", "values": [module.QIANXUN_COST_EQUIP]},
            ],
        },
    )
    assert status == 200, after_three
    assert after_three["cursor"] == 1 and after_three["kind"] == "card", after_three
    assert set(after_three["options"]) == {str(sword)}, after_three

    status, after_equip = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "cost", "values": [module.QIANXUN_COST_EQUIP]},
                {"name": "equip", "values": [sword]},
            ],
        },
    )
    assert status == 200, after_equip
    assert after_equip["cursor"] == 1 and after_equip["kind"] == "card", after_equip
    assert after_equip["can_advance"] is True and after_equip["next"] == "product", (
        f"选牌步填满后停在原地等确认、可以进产物步：{after_equip}"
    )

    status, editing_product = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "cost", "values": [module.QIANXUN_COST_EQUIP]},
                {"name": "equip", "values": [sword]},
                {"name": "product", "values": []},
            ],
        },
    )
    assert status == 200, editing_product
    assert editing_product["cursor"] == 2 and editing_product["kind"] == "option", (
        editing_product
    )
    assert set(editing_product["options"]) == {
        "indulgence",
        "supply_shortage",
        "lightning",
    }, editing_product

    status, other_cost = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "cost", "values": [module.QIANXUN_COST_DAMAGE]},
            ],
        },
    )
    assert status == 200, other_cost
    assert other_cost["cursor"] == len(steps), (
        f"代价② 后面没有步骤（清单已填完）：{other_cost}"
    )
    assert other_cost["can_submit"] is True


def test_the_qianxun_payload_switches_to_the_effect_event_after_the_cost() -> None:
    """[C2][G1] 代价结算完：真会话载荷换成**效果事件**清单（选效果 + 各效果自己的步骤）。

    两件事在这一条里一起钉：① 清单确实换了（不是同一条静态清单变了个皮）；② 效果② 的
    两步只在"选了②"的行里出现、效果③ 的选类型只在"选了③"的行里出现；③ 真预览端点证明
    选① 时清单直接可提交、选② 停在选牌、选③ 停在选类型。
    """
    from sgs.skills import active as module
    from sgs.skills.hero_qunying import QIANXUN

    session, sword, converted = _qianxun_play_session()
    pending = session.pending
    session.submit_answer(
        next(
            action
            for action in pending.legal_actions
            if getattr(action, "skill_id", None) == QIANXUN
        )
    )
    pending = session.pending
    assert pending is not None and str(pending.skill_id).endswith(":cost")
    session.submit_answer(
        next(
            action
            for action in pending.legal_actions
            if action.choice == module.QIANXUN_COST_DAMAGE
        )
    )
    pending = session.pending
    assert pending is not None and str(pending.kind) == "PLAY_PHASE", (
        f"代价结算完回到出牌阶段：{getattr(pending, 'kind', None)}"
    )
    payload = pending_payload(session)
    steps = payload["preactivations"][QIANXUN]
    assert [step["name"] for step in steps] == ["effect", "card", "to", "type"], (
        f"效果事件 = 选效果 + ② 的两步 + ③ 的一步：{[s['name'] for s in steps]}"
    )
    assert [step["kind"] for step in steps] == ["option", "card", "seat", "option"], (
        "目的地是座位步（qunying 票 09：牌桌点将），不是左下角选项列表"
    )
    assert steps[1]["wording"] == "在场上（任何角色的装备区 / 判定区）点选要移动的那张牌"
    assert steps[2]["wording"] == "选择目的地角色（该区域已被废除或已有牌的，不能指定）"
    assert steps[3]["wording"] == "选择要获得的牌的类别（基本牌 / 锦囊牌 / 装备牌）"
    for branch_step, option in (
        (steps[1], module.QIANXUN_EFFECT_MOVE),
        (steps[2], module.QIANXUN_EFFECT_MOVE),
        (steps[3], module.QIANXUN_EFFECT_GAIN),
    ):
        assert branch_step["pool"], f"{branch_step['name']} 应当有候选行"
        for row in branch_step["pool"]:
            assert row["when"][0] == option, f"{branch_step['name']} 的行只挂在 {option} 上"
    card_rows = {row["when"][0]: tuple(row["options"]) for row in steps[1]["pool"]}
    assert card_rows[module.QIANXUN_EFFECT_MOVE] == (str(sword), str(converted)), (
        f"选牌步的候选 = 场上两个座位的牌：{card_rows}"
    )
    destination_rows = {row["when"][1]: tuple(row["options"]) for row in steps[2]["pool"]}
    assert destination_rows == {
        str(sword): ("seat:1", "seat:2", "seat:3"),
        str(converted): ("seat:0", "seat:2", "seat:3"),
    }, (
        f"目的地池按**选中的那张牌**的源座位现算（源座位不出现）：{destination_rows}"
    )
    assert all(not row.get("disabled") for row in steps[2]["pool"]), (
        "座位步没有置灰项：非法目的地不进池（旧口径的 disabled 已退场）"
    )

    registry = _registry_with(session)
    seq = pending.seq
    status, after_two = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "effect", "values": [module.QIANXUN_EFFECT_MOVE]},
            ],
        },
    )
    assert status == 200, after_two
    assert after_two["cursor"] == 1 and after_two["kind"] == "card", after_two
    assert set(after_two["options"]) == {str(sword), str(converted)}, after_two

    status, after_card = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "effect", "values": [module.QIANXUN_EFFECT_MOVE]},
                {"name": "card", "values": [converted]},
            ],
        },
    )
    assert status == 200, after_card
    assert after_card["cursor"] == 1 and after_card["next"] == "to", after_card

    status, editing_to = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "effect", "values": [module.QIANXUN_EFFECT_MOVE]},
                {"name": "card", "values": [converted]},
                {"name": "to", "values": []},
            ],
        },
    )
    assert status == 200, editing_to
    assert editing_to["cursor"] == 2 and editing_to["kind"] == "seat", editing_to
    assert set(editing_to["options"]) == {"seat:0", "seat:2", "seat:3"}, editing_to
    assert editing_to["can_submit"] is False

    status, after_gain = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "effect", "values": [module.QIANXUN_EFFECT_GAIN]},
            ],
        },
    )
    assert status == 200, after_gain
    assert after_gain["cursor"] == 3 and after_gain["kind"] == "option", after_gain
    assert set(after_gain["options"]) == {"basic", "trick", "equipment"}, after_gain

    status, other_effect = _preview(
        registry,
        session,
        {
            "answers_seq": seq,
            "skill_id": QIANXUN,
            "answers": [
                {"name": "effect", "values": [module.QIANXUN_EFFECT_CARD]},
            ],
        },
    )
    assert status == 200, other_effect
    assert other_effect["cursor"] == len(steps), (
        f"效果① 后面没有步骤（清单已填完）：{other_effect}"
    )
    assert other_effect["can_submit"] is True


# ---------------------------------------------------------------------------
# qunying 票 02：判定区里的**转化牌按产物显示**（投影派生 + 悬浮源牌）
# ---------------------------------------------------------------------------

_JUDGE_CARD_KEYS = (
    "attack_range",
    "attribute",
    "card_id",
    "color",
    "description",
    "display_name",
    "kind",
    "name",
    "rank",
    "slot",
    "source_cards",
    "suit",
    "type",
    "virtual_sources",
)
"""判定区一张**普通**牌面的键集（引入本票之前的形状，[G1] 的冻结判据）。"""


def _judge_session(*, product: str | None = None) -> tuple[Session, int]:
    """真会话：4 人局，人类 = 座 0 的陆逊，座 1 判定区里躺着 ♠6【青釭剑】（实体牌）。

    ``product`` 决定 ``state.virtual_judge`` 里写什么（这是**判定区转化牌的唯一真源**，
    写方是引擎的 ``_to_judge``）：

    - ``None`` ⇒ 不写映射（判定区里没有转化牌的常态，[G1]）；
    - ``"indulgence"`` ⇒ 转化产物【乐不思蜀】（键 = 判定区那张来源实体牌，产物继承花色 / 点数）；
    - ``"pure"`` ⇒ **纯虚拟**产物（无来源实体牌，[G3]；今天没有生产者，留给将来的纯虚拟延时锦囊）。

    返回 ``(会话, 判定区那张牌的 id)``。
    """
    from sgs.skills.virtual import pure_virtual_card, transformed_card

    pack = _context_pack()
    sword = cards_of_type(pack, "qinggang_sword")[0]
    hand = (cards_of_type(pack, "slash")[0],)
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="qunying_luxun", hand=hand),
            SeatSpec(judge=(sword,)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, sword, hand[0]),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    if product == "indulgence":
        state.virtual_judge[sword] = transformed_card(state, (sword,), "indulgence")
    elif product == "pure":
        state.virtual_judge[sword] = pure_virtual_card(state, "indulgence")
    session = Session(
        pack=pack,
        seed=1,
        ai="random",
        timeout_seconds=None,
        player_count=4,
        human_seat=0,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.drive()
    assert session.pending is not None and str(session.pending.kind) == "PLAY_PHASE"
    return session, sword


def test_the_judge_payload_is_unchanged_without_converted_cards() -> None:
    """[G1] 判定区里**没有**转化牌的座位：牌面逐字节不变（旧金录像 / UI 冒烟不受影响）。

    钉法 = 冻结的键集 + 两条新键缺席：``converted`` / ``source`` 只在 ``virtual_judge`` 有
    映射时才出现，故常态座位拿到的仍是同一份 14 键实体牌面（与引入本票之前逐字相同）。
    """
    session, sword = _judge_session()
    snapshot = visible_snapshot(session)
    faces = [card for player in snapshot["players"] for card in player["judge"]]
    assert [card["card_id"] for card in faces] == [sword], "夹具：座 1 判定区那一张"
    for card in faces:
        assert tuple(sorted(card)) == _JUDGE_CARD_KEYS, (
            f"判定区常态牌面的键集变了：{sorted(card)}"
        )
        assert "converted" not in card and "source" not in card
    assert faces[0]["display_name"] == "青釭剑", "没有转化牌 ⇒ 画的仍是实体牌名"


def test_a_converted_judge_card_shows_its_product_face_and_source() -> None:
    """[§2.2] 判定区转化牌：缩略图读**产物**面（牌名 / 花色 / 点数），悬停源牌走 ``source``。

    真会话 + 真投影：``state.virtual_judge`` 的键是判定区里那张实体牌，产物的
    ``virtual_sources`` 才是源牌 id。身份键 ``card_id`` **不变**（选面 / 标签 / 落位动画按它
    认牌），牌面字段换成产物，另加 ``converted`` 与 ``source``（源牌完整牌面）。

    bug-batch 2026q5 票 09b / R10：**展示事实也换成产物的**（``type`` / ``slot`` /
    ``attack_range`` / ``description``）。此前只换 5 格牌面，一张方块装备牌当的
    【乐不思蜀】会被 ``cardCategory``（先读 ``slot``）/ 牌面插图（按 ``type``）画成装备牌——
    用户报障"先出现在装备区、再到判定区"。``kind`` 仍描述实体牌（``converted`` 单独说
    "此槽显示产物"）；判定区渲染零改动。
    """
    session, sword = _judge_session(product="indulgence")
    state = session.engine.state
    product = state.virtual_judge[sword]
    assert tuple(product.virtual_sources) == (sword,), "产物记着来源实体牌（引擎的写方形状）"
    source_ref = state.card(sword)

    snapshot = visible_snapshot(session)
    entry = next(
        card for card in snapshot["players"][1]["judge"] if card["card_id"] == sword
    )
    assert entry["name"] == "乐不思蜀" and entry["display_name"] == "乐不思蜀", (
        f"缩略图牌名 = 产物：{entry['name']} / {entry['display_name']}"
    )
    assert entry["type"] == "indulgence", (
        "展示事实（牌型 / 类别 / 插图）必须是产物的："
        f"{entry['type']}"
    )
    assert entry["slot"] is None and entry["attack_range"] is None, (
        f"装备槽 / 攻击范围是实体装备牌的事实，不能留在产物上：{entry}"
    )
    assert "武器" not in entry["description"], "描述也必须是产物的"
    assert entry["kind"] == "normal", (
        "kind 仍描述那张实体牌（`converted` 单独说'此槽显示产物'）"
    )
    assert (entry["suit"], entry["rank"]) == (source_ref.suit, source_ref.rank), (
        "产物继承来源牌的花色 / 点数（规则 §16.3）"
    )
    assert entry["converted"] is True, "新键：这是判定区里的转化牌"
    source = entry["source"]
    assert source is not None, "有一张来源实体牌 ⇒ source 是它的牌面（不是 null）"
    assert (source["name"], source["display_name"]) == ("青釭剑", "青釭剑"), (
        f"悬停读到的源牌：{source.get('name')}"
    )
    assert (source["suit"], source["rank"]) == (source_ref.suit, source_ref.rank)
    assert source["card_id"] == sword, "源牌 id = 判定区里那张实体牌"
    assert source["kind"] == "normal", "源牌是实体牌（不是再一次转化）"


def test_a_converted_judge_card_without_a_source_card_reports_no_source() -> None:
    """[G3] 纯虚拟产物（``virtual_sources`` 为空）⇒ ``source: null``，界面显示「无」。

    今天没有生产者（纯虚拟牌置入判定区没有实体牌可放，``_to_judge`` 直接跳过），这里按
    将来"纯虚拟延时锦囊"的载荷形状钉住读取方：**不猜**一张源牌出来。
    """
    session, sword = _judge_session(product="pure")
    snapshot = visible_snapshot(session)
    entry = next(
        card for card in snapshot["players"][1]["judge"] if card["card_id"] == sword
    )
    assert entry["converted"] is True
    assert entry["name"] == "乐不思蜀", "产物面照旧（纯虚拟牌没有花色 / 点数）"
    assert entry["suit"] is None and entry["rank"] is None
    assert entry["source"] is None, "没有源牌 ⇒ null（界面写「无」）"


def test_a_moved_transformed_judge_card_keeps_its_product() -> None:
    """[G2] 转化牌被**移动**出判定区之后，新座位仍按产物显示（映射的生死由搬牌原语管）。

    走 03a / 03b 的真会话路径：效果② 把座 1 判定区那张转化牌移到座 2 的判定区。移动**保持**
    ``virtual_judge`` 映射（进弃牌堆的清理由 ``move_card`` 负责，不在本票），故新座位的载荷
    仍是【乐不思蜀】+ 源牌面。
    """
    session, converted = _session_at_the_qianxun_move_face()
    pending = session.pending
    assert pending is not None and str(pending.kind) == "SELECT_CARDS"
    session.submit_answer(
        next(action for action in pending.legal_actions if tuple(action.picks) == (1,))
    )
    destination = session.pending
    assert destination is not None and str(destination.kind) == "SELECT_OPTION"
    session.submit_answer(
        next(
            action
            for action in destination.legal_actions
            if str(action.choice) == "seat:2"
        )
    )
    state = session.engine.state
    assert converted in state.player(2).judge, "牌搬到了座 2 的判定区"

    snapshot = visible_snapshot(session)
    assert all(
        card["card_id"] != converted for card in snapshot["players"][1]["judge"]
    ), "源座位的判定区已空"
    moved = next(
        card for card in snapshot["players"][2]["judge"] if card["card_id"] == converted
    )
    assert moved["name"] == "乐不思蜀" and moved["converted"] is True, (
        "移动之后仍按产物显示（映射被搬牌原语按同一张实体牌记回）"
    )
    assert moved["source"] is not None and moved["source"]["name"] == "闪", (
        f"源牌跟着走：{moved.get('source')}"
    )


def _two_row_watch_query(pack, *, actor: int = 0, target: int = 1):
    """构造一条**两行观看手牌**形状的 ``SELECT_CARDS`` 询问（票 93 的框架面；本票不带技能）。

    两副手牌各两张、``spec.total=(4,4)`` 且 ``max_per_suit=1``；``revealed`` = 两副手牌的
    并集（服务端授予应答者观看的那一份）。槽位顺序 = 载荷顺序（目标在前、自己在前为
    "行内顺序 = 载荷顺序"的固定读法服务）。
    """
    own = tuple(cards_of_type(pack, "slash")[:2])
    theirs = tuple(cards_of_type(pack, "dodge")[:2])
    used = set(own) | set(theirs)
    deck = tuple(card_id for card_id in range(len(pack.deck.cards)) if card_id not in used)
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hand=own), SeatSpec(hp=4, hand=theirs)],
        deck=deck,
    )
    seq = 77
    query = SelectCardsQuery(
        seq=seq,
        actor=actor,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请从选择面里选择牌。",
        legal_actions=(
            SelectCards(picks=(0, 1, 2, 3), answers_seq=seq),
            Pass(answers_seq=seq),
        ),
        view=project(state, actor),
        spec=SelectionSpec(zones=(Zone.HAND,), total=(4, 4), max_per_suit=1),
        slots=tuple(
            Slot(ref=ZoneRef(Zone.HAND, seat), card=state.card(card_id))
            for seat, card_ids in ((target, theirs), (actor, own))
            for card_id in card_ids
        ),
        revealed=tuple(state.card(card_id) for card_id in (*own, *theirs)),
    )
    return state, query, own, theirs


def test_the_two_row_watch_face_is_marked_and_masks_the_foreign_view() -> None:
    """票 93（§2.1 / §3 B4）：**两行观看面**的标记按原始询问的形状定，牌面仍按查看者收口。

    正反两面都断（`CODING_STANDARDS.md` §6）：应答者拿到两副手牌的牌面；非应答者拿到
    **同样的两行位置**（公开形状：哪两个座位的手牌在面里、要不要四色）但牌面全是 ``None``。
    """
    pack = _context_pack()
    state, query, own, theirs = _two_row_watch_query(pack)

    watcher = pending_payload(query, human_seat=0)
    assert watcher["dialog"] == "watchTwoRows", "应答者：两行观看面的显式标记"
    assert [slot["ref"]["seat"] for slot in watcher["slots"]] == [1, 1, 0, 0], (
        "槽位顺序 = 载荷顺序（行序由前端按 ref.seat 分两行）"
    )
    assert {slot["card"]["card_id"] for slot in watcher["slots"]} == set(own) | set(theirs)
    assert {card["card_id"] for card in watcher["revealed"]} == set(own) | set(theirs)
    assert watcher["spec"]["max_per_suit"] == 1

    stranger = pending_payload(query, human_seat=1)
    assert stranger["dialog"] == "watchTwoRows", (
        "形状是公开事实：非应答者也画两行位置（牌面另由 masking 抹掉）"
    )
    assert [slot["ref"]["seat"] for slot in stranger["slots"]] == [1, 1, 0, 0]
    assert all(slot["card"] is None for slot in stranger["slots"]), (
        f"非应答者不得看到任一手牌面：{stranger['slots']}"
    )
    assert stranger["revealed"] == []

    # 空选择面（凑不出四色）：没有槽位可分，靠服务端显式标记进入同一模板（§2.2）。
    empty = SelectCardsQuery(
        seq=78,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请从选择面里选择牌。",
        legal_actions=(Pass(answers_seq=78),),
        view=project(state, 0),
        spec=SelectionSpec(zones=(Zone.HAND,), total=(4, 4), max_per_suit=1),
        slots=(),
        revealed=(state.card(theirs[0]),),
    )
    assert pending_payload(empty, human_seat=0)["dialog"] == "watchTwoRows"
    assert pending_payload(empty, human_seat=1)["dialog"] == "watchTwoRows"


def test_the_two_row_watch_face_carries_card_tags_on_the_watched_hand() -> None:
    """用户明示（票 93 §2.1）：上行每张牌必须带服务端下发的 ``card.tags``——**不**因为
    它是别人的手牌就不发。标签可见性仍走 `visibility.tag_visible` 的既有口径。"""
    from sgs.data import CardTagType
    from sgs.state import CardTag

    pack = _context_pack()
    state, query, _own, theirs = _two_row_watch_query(pack)
    tagged = theirs[0]
    state.card_tags[tagged] = (
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=1,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    engine = Engine.from_state(state, seed=1)
    session = _web_session_for(engine, human_seat=0)
    engine.pending = query

    payload = pending_payload(session)
    target_slot = next(
        slot
        for slot in payload["slots"]
        if slot["ref"]["seat"] == 1
        and slot["card"]
        and slot["card"]["card_id"] == tagged
    )
    assert target_slot["card"]["tags"] == [
        {"skill_id": "hero.jie_zhenji.luoshen", "label": "洛神"}
    ], "上行（别人的手牌）也要带标签；标签可见性沿用 tag_visible"

    # 非应答者：牌面被抹，标签随牌面一起不给（不是"另开一条标签面"）。
    session.human_seat = 1
    engine.pending = query
    stranger = pending_payload(session)
    assert all(slot["card"] is None for slot in stranger["slots"])
    assert "洛神" not in json.dumps(stranger, ensure_ascii=False)


def test_the_two_row_watch_face_times_out_to_pass() -> None:
    """票 93 §2.2 / §3 B5：超时 = **放弃**。

    兜底优先级本来就是 `Pass` 优先，只要这一问的候选里有 `Pass`（技能侧 ``optional=True``）
    就天然落在这里；**不**在超时模块里加按模板的特判（那是第二份规则）。
    """
    pack = _context_pack()
    _state, query, _own, _theirs = _two_row_watch_query(pack)

    fallback = fallback_action(query)
    assert isinstance(fallback, Pass)
    assert fallback.answers_seq == 77


def test_harvest_state_is_none_when_no_harvest_frame_is_on_the_stack() -> None:
    """没有五谷结算帧 ⇒ ``None``；调用方（前端）据此 fail-closed 不开亮牌弹窗。"""
    engine, driver = _harvest_game()
    _drive_to_harvest_pick(engine, driver, 1)
    assert harvest_state(engine) is not None
    # 取完最后一张后帧会出栈：这里用"把栈清空"模拟结算结束后的状态（同一函数、只读）。
    frames = engine.stack.frames
    saved = list(frames)
    frames.clear()
    try:
        assert harvest_state(engine) is None
    finally:
        frames.extend(saved)


# ---------------------------------------------------------------------------
# M5-08a：火攻界面（真会话 / 记录流 / 投影 / 叙事）
#
# 引擎侧（M5-06）已经保证：目标过滤 `has_hand_cards`、目标亮 1 张（票 02 起是 `show`
# 公开 delta）、同花色弃牌可选（`Pass`）、无同花色时**不发询问**（自动放弃）。本段钉的是
# **界面读取方**：目标过滤只出现在有手牌的角色上（含自己）、亮牌走 U2 的亮牌模板、
# 亮出的那一张才公开、弃一张同花色 = 1 点火焰伤害、放弃 / 无同花色 = 0 伤害且事件流
# 可读、手牌区不残留「已知」。
# ---------------------------------------------------------------------------

_FIRE_PACK = None


def _fire_pack():
    """军争 160 档（惰性加载；火攻不在此档之外）。"""
    global _FIRE_PACK
    if _FIRE_PACK is None:
        from sgs.data import load_content_pack

        _FIRE_PACK = load_content_pack(deck_profile="standard_ex_160")
    return _FIRE_PACK


def _fire_card_id() -> int:
    return cards_of_type(_fire_pack(), "fire_attack")[0]


def _fire_suit_cards(suit) -> list[int]:
    return [
        index
        for index, card in enumerate(_fire_pack().deck.cards)
        if card.suit is suit and card.type != "fire_attack"
    ]


class _FireDriver:
    """火攻脚本：座位 1 = 目标（亮牌），其余 AI 座位按最小合法应答。

    只用于把**真会话**推到界面要读的那一步，不测规则本身；人类座位的询问由用例自己答。
    """

    def __init__(self, *, reveal=None, discard=None) -> None:
        self.reveal = reveal
        self.discard = discard

    def _pick(self, query, wanted):
        for action in query.legal_actions:
            if not isinstance(action, SelectCards) or len(action.picks) != 1:
                continue
            slot = query.slots[action.picks[0]]
            card = slot.card
            if card is None:
                continue
            if wanted(card):
                return action
        return None

    def respond(self, query):  # noqa: ANN001 - Participant 协议
        return self.answer(query)

    def answer(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
            return query.legal_actions[0]
        if query.kind == QueryKind.SELECT_CARDS:
            if self.reveal is not None:
                action = self._pick(query, lambda card: card.card_id == self.reveal)
                if action is not None:
                    return action
            if self.discard is not None:
                action = self._pick(query, lambda card: card.card_id == self.discard)
                if action is not None:
                    return action
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            return query.legal_actions[0]
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


class _FireSpyEngine(Engine):
    """记下每一次压栈的 ``DAMAGE`` 帧：属性（FIRE）与渠道牌只能这样从真会话观测。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.damage_frames: list[dict] = []

    def push_frame(self, kind, data, *, timing):  # type: ignore[no-untyped-def]
        frame = super().push_frame(kind, data, timing=timing)
        if kind is FrameKind.DAMAGE:
            self.damage_frames.append(dict(data))
        return frame


class _HaltSeat:
    """人类座位：把询问交给 ``Session.pending``，由用例显式应答（与产品同一条挂起驱动）。"""

    def respond(self, query):  # noqa: ANN001
        from sgs_web.session import Halt

        raise Halt(query)


def _fire_session(
    *,
    user_hand: tuple[int, ...],
    target_hand: tuple[int, ...] = (),
    other_hands: tuple[tuple[int, ...], ...] = ((), ()),
    top: tuple[int, ...] = (),
    human_seat: int = 0,
    spy: bool = False,
):
    """4 座构造局面：座位 0 = 火攻使用者、1 = 首个目标、2 / 3 = 其它（默认空手牌）。

    ``other_hands`` 给座位 2 / 3 的手牌；空手牌座位用来钉"不可指定"。
    """
    from sgs.data import RuleConfig as _RuleConfig

    pack = _fire_pack()
    fire = _fire_card_id()
    used = {fire, *user_hand, *target_hand, *top}
    for hand in other_hands:
        used.update(hand)
    seats = [
        SeatSpec(hp=4, hand=(fire, *user_hand)),
        SeatSpec(hp=4, hand=target_hand),
        SeatSpec(hp=4, hand=other_hands[0] if other_hands else ()),
        SeatSpec(hp=4, hand=other_hands[1] if len(other_hands) > 1 else ()),
    ]
    state = build_state(
        pack=pack,
        seats=seats,
        deck=(*top, *tuple(i for i in range(len(pack.deck.cards)) if i not in used)),
        turn_seat=0,
        rule_config=_RuleConfig(first_seat=0),
    )
    from sgs_web.session import Session as _Session

    session = _Session(
        seed=1,
        player_count=4,
        ai="random",
        human_seat=human_seat,
        hero_pool=None,
        timeout_seconds=None,
        pack=pack,
    )
    engine_cls = _FireSpyEngine if spy else Engine
    session.engine = engine_cls.from_state(state, seed=1)
    session.participants = tuple(
        _HaltSeat() if seat == human_seat else _FireDriver(reveal=None)
        for seat in range(4)
    )
    session.drive()
    return session


def _step_until(session: Session, predicate, answer=None):
    """推进到 ``predicate(pending)`` 成立的询问；其余询问按 ``answer`` 应答。"""
    for _ in range(500):
        pending = session.pending
        if pending is None:
            break
        if predicate(pending):
            return pending
        session.submit_answer(answer(pending) if answer is not None else _FireDriver().answer(pending))
    raise AssertionError("500 步内没有走到目标询问")


def _fire_use_action(pending, *, target: int):
    fire = _fire_card_id()
    for action in pending.legal_actions:
        if isinstance(action, UseCard) and action.card.card_id == fire and action.targets == (target,):
            return action
    raise AssertionError(f"出牌阶段没有对座位 {target} 使用火攻的候选")


def _reveal_deltas(session: Session) -> list[dict]:
    out = []
    for record in session.records():
        payload = _record_payload(record)
        if payload.get("kind") == "delta" and payload.get("delta_type") == "show":
            out.append(payload)
    return out


def test_fire_attack_target_index_lists_only_seats_with_hand_cards_including_self() -> None:
    """第 0 层目标过滤的读取方：候选索引的池只有有手牌的角色（含自己），空手牌不可点。"""
    spade = _fire_suit_cards(Suit.SPADE)[0]
    session = _fire_session(
        user_hand=(spade,),
        target_hand=(_fire_suit_cards(Suit.HEART)[0],),
        other_hands=(()),  # 座位 2 空手牌
    )
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    payload = pending_payload(session)
    entry = payload["candidate_index"][str(_fire_card_id())]
    assert entry["pool"] == [0, 1], "只有有手牌的角色在池里（座位 2 空手牌）"
    assert entry["combos"] == [[0], [1]], "可指定自己；空手牌座位 2 没有候选"
    assert entry["min_targets"] == 1 and entry["max_targets"] == 1

    snapshot = visible_snapshot(session)
    assert snapshot["players"][2]["hand_count"] == 0


def test_the_human_targets_fire_attack_reveal_step_is_a_table_direct_pick_without_leaking() -> None:
    """人类被指定：亮牌步 = **牌桌直选**（`dialog: null` + 可见槽），牌面只发给本人。

    spec §1 #12 / 票 09 ②：投影原先把**己方手牌**槽位塞进 `payload["revealed"]`
    ⇒ `dialog="reveal"` ⇒ 前端 `isRevealStep` 短路 `isOwnZonePick` ⇒ 亮牌弹窗。
    槽位本来就是 `reveal_hand=True` 铺的可见槽（牌面已在 `view.self_hand` 里），
    那份"授予"是**重复**的 ⇒ 槽位全是应答者自己的手牌时不再授予，`dialog` 随之变 `null`，
    界面走既有的 own-hand-pick（同一技能第二步「同花色弃牌」的先例）。

    这是**读取方**断言：前端 `candidates.js:isOwnZonePick` 读的就是 `dialog`（经
    `stepDialogKind`）与 `slots[].card`——引擎的真实槽位可见性与前端判据同源。
    """
    spade = _fire_suit_cards(Suit.SPADE)[0]
    heart = _fire_suit_cards(Suit.HEART)[0]
    session = _fire_session(user_hand=(spade, heart), target_hand=())
    # 对自己使用：在候选区里把目标改成 0（用法仍原样取自 legal_actions）。
    use = _fire_use_action(session.pending, target=0)
    session.submit_answer(use)
    reveal = _step_until(
        session,
        lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0,
    )
    assert reveal is not None
    payload = pending_payload(session)
    assert payload["dialog"] is None, "己方手牌的可选面是牌桌直选，不是亮牌弹窗"
    assert not payload["revealed"], (
        "己方手牌不是「观看授予」（`view.self_hand` 已有牌面）⇒ 不再塞进 revealed"
    )
    assert payload["harvest"] is None, "火攻没有五谷的 harvest 状态"
    assert payload["context"]["name"] == "火攻"
    assert "亮出" in payload["context"]["requirement"]
    own_hand = [card["card_id"] for card in payload["view"]["self_hand"]]
    slot_faces = [slot["card"] for slot in payload["slots"]]
    assert slot_faces and all(face is not None for face in slot_faces), (
        "槽位是目标自己的手牌（`reveal_hand=True`）⇒ 牌面对本人可见（前端直选的唯一判据）"
    )
    assert [face["card_id"] for face in slot_faces] == own_hand
    assert all(face["description"] for face in slot_faces), "卡面契约随可见槽下发"

    # 外人的载荷：不是询问者 ⇒ 没有 dialog / revealed，槽位只剩位置。
    foreign = pending_payload(session.pending, human_seat=1)
    assert foreign["dialog"] is None
    assert foreign["revealed"] == []
    assert foreign["slots"] and all(slot["card"] is None for slot in foreign["slots"])


def _assert_own_hand_direct_pick_payload(payload: dict, *, actor: int) -> None:
    """前端 `candidates.js:isOwnZonePick` 读的那几个键，逐条核（票 09 ④的回环判据）。

    ``isOwnZonePick`` = ``SELECT_CARDS`` ∧ 不是「提供一张 B」∧ `stepDialogKind` 为 null
    （= `dialog` 不是任何一个模板）∧ 槽位全在应答者自己的手牌 / 装备区且**牌面可见**。
    `isOwnHandSinglePick` 再加一条 `selectionCap == 1`。这里只在**引擎真实 pending 的载荷**
    上读同一批键——两处各自实现一份"槽位可见性"是本票要消灭的断点。
    """
    assert payload["kind"] == "SELECT_CARDS"
    assert payload["actor"] == actor
    assert payload["dialog"] is None, "牌桌直选的面不该带任何弹窗模板标记"
    assert not payload["revealed"], "自己手牌的牌面不是「观看授予」"
    assert payload["provide_type"] is None, "不是「提供一张 B」（那一档有自己的就地渲染）"
    assert payload["arrange"] is None, "不是排列面"
    slots = payload["slots"]
    assert slots, "面里要有槽位"
    for slot in slots:
        assert slot["ref"]["seat"] == actor, f"槽位必须来自应答者自己：{slot['ref']}"
        assert slot["ref"]["zone"] == "hand", f"这一步是自己的手牌区：{slot['ref']}"
        assert slot["card"] is not None, "槽位牌面必须可见（否则前端只会画「?」位置）"
    assert payload["spec"]["zones"] == ["hand"]
    assert payload["spec"]["total"] == [1, 1], "单张选择 ⇒ isOwnHandSinglePick（点一张即提交）"


class _SlashAtSeat:
    """座位 0 的脚本：出牌阶段对 ``target`` 使用【杀】并发动装备技（雌雄双股剑）。

    其余询问退到最小合法应答（放弃 / 结束阶段）——本用例只把会话推到目标 1 的弃手牌步。
    """

    def __init__(self, slash: int, target: int) -> None:
        self._slash = slash
        self._target = target
        self._fallback = _FireDriver()

    def respond(self, query):  # noqa: ANN001 - Participant 协议
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if (
                    isinstance(action, UseCard)
                    and action.card.card_id == self._slash
                    and action.targets == (self._target,)
                ):
                    return action
        if query.kind == QueryKind.SKILL_ACTIVATION:
            for action in query.legal_actions:
                if isinstance(action, ActivateSkill):
                    return action
        return self._fallback.answer(query)


def _double_sword_session(*, target_hand: tuple[int, ...]):
    """真会话：座位 0（男）持【雌雄双股剑】对座位 1（女，人类）用【杀】，停在目标的弃牌步。"""
    from sgs.data import Gender as _Gender
    from sgs.data import RuleConfig as _RuleConfig
    from sgs_web.session import Session as _Session

    pack = _context_pack()
    slash = cards_of_type(pack, "slash")[0]
    sword = cards_of_type(pack, "double_sword")[0]
    used = {slash, sword, *target_hand}
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=4, hand=(slash,), equip=(sword,), gender=_Gender.MALE),
            SeatSpec(hp=4, hand=target_hand, gender=_Gender.FEMALE),
            SeatSpec(hp=4, hand=()),
            SeatSpec(hp=4, hand=()),
        ],
        deck=tuple(i for i in range(len(pack.deck.cards)) if i not in used),
        turn_seat=0,
        rule_config=_RuleConfig(first_seat=0),
    )
    session = _Session(
        seed=1,
        player_count=4,
        ai="random",
        human_seat=1,
        hero_pool=None,
        timeout_seconds=None,
        pack=pack,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(
        _HaltSeat() if seat == 1 else _SlashAtSeat(slash, 1) for seat in range(4)
    )
    session.drive()
    return session


def test_the_own_hand_direct_pick_payloads_start_from_a_real_engine_pending() -> None:
    """票 09 ④：两个"自家手牌直选"的载荷必须**从引擎真实 pending 出发**核（不是合成 Query）。

    合成 ``Query`` 的用例（本文件 5b 段那类）掩盖了这个断点：它能构造出"槽位可见 + dialog
    为 null"，而**引擎**这一侧可能根本没铺可见槽（雌雄漏传 `reveal_hand`）、或者投影自己
    塞了 `revealed`（火攻）。两处各自实现一份"自己手牌的牌面可见性"正是本票要消灭的第二份
    真源。故这里走完整回环：真会话 → 真引擎询问 → `pending_payload` → 前端判据读的那几个键。
    """
    # ---- ① 雌雄双股剑：目标选「弃一张手牌」后的选择面 ----
    pack = _context_pack()
    target_hand = (
        cards_of_type(pack, "peach")[0],
        cards_of_type(pack, "dodge")[0],
    )
    session = _double_sword_session(target_hand=target_hand)
    option = session.pending
    assert option is not None and option.kind == QueryKind.SELECT_OPTION, (
        f"雌雄先说选择权在目标：{option and option.kind}"
    )
    assert option.actor == 1, "选择权在目标（人类座位）"
    session.submit_answer(
        next(
            action
            for action in option.legal_actions
            if isinstance(action, SelectOption) and action.choice == "discard_one"
        )
    )
    discard = session.pending
    assert discard is not None and discard.kind == QueryKind.SELECT_CARDS, (
        f"目标选「弃一张手牌」后进选牌步：{discard and discard.kind}"
    )
    payload = pending_payload(session)
    _assert_own_hand_direct_pick_payload(payload, actor=1)
    faces = [slot["card"]["card_id"] for slot in payload["slots"]]
    assert set(faces) == set(target_hand), "面里是目标自己的那几张手牌（牌面对本人可见）"

    # ---- ② 火攻：目标亮自己一张手牌的那一步 ----
    spade = _fire_suit_cards(Suit.SPADE)[0]
    heart = _fire_suit_cards(Suit.HEART)[0]
    fire_session = _fire_session(user_hand=(spade, heart), target_hand=())
    fire_session.submit_answer(_fire_use_action(fire_session.pending, target=0))
    fire_reveal = _step_until(
        fire_session,
        lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0,
    )
    assert fire_reveal is not None
    _assert_own_hand_direct_pick_payload(pending_payload(fire_session), actor=0)


def test_the_human_targets_reveal_is_public_and_leaves_no_known_marker() -> None:
    """亮牌只有那一张成为公开事实；未亮出的手牌不泄露；结算后没有「已知」残留。"""
    spade = _fire_suit_cards(Suit.SPADE)[0]
    heart = _fire_suit_cards(Suit.HEART)[0]
    session = _fire_session(user_hand=(spade, heart), target_hand=(), other_hands=((spade,),))
    session.submit_answer(_fire_use_action(session.pending, target=0))
    reveal = _step_until(session, lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0)
    chosen = next(
        action
        for action in reveal.legal_actions
        if isinstance(action, SelectCards)
        and reveal.slots[action.picks[0]].card is not None
        and reveal.slots[action.picks[0]].card.card_id == spade
    )
    session.submit_answer(chosen)
    _step_until(session, lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0)

    reveals = _reveal_deltas(session)
    assert len(reveals) == 1, "亮牌只落一条 show"
    assert reveals[0]["seat"] == 0 and reveals[0]["cards"][0]["card_id"] == spade
    assert reveals[0]["cards"][0]["name"] == session.engine.state.card(spade).name

    snapshot = visible_snapshot(session)
    for player in snapshot["players"]:
        assert "known" not in player and "revealed_cards" not in player, (
            "手牌区不写「已知」状态"
        )
        if player["seat"] != session.human_seat:
            assert "self_hand" not in player
    shown = visible_record(next(
        record
        for record in session.records()
        if getattr(record, "delta_type", None) == "show"
    ))
    assert shown["cards"][0]["display_name"] == session.engine.state.card(spade).name
    assert shown["cards"][0]["description"], "中央舞台的牌面沿展示契约（悬停可读）"


def test_fire_attack_same_suit_discard_deals_one_fire_damage() -> None:
    """点一张同花色手牌 = 一次真实提交 → 恰 1 点火焰伤害；亮牌进事件流 / 叙事。"""
    spades = _fire_suit_cards(Suit.SPADE)
    hearts = _fire_suit_cards(Suit.HEART)
    session = _fire_session(
        user_hand=(spades[0], spades[1], hearts[0]),
        target_hand=(),
        spy=True,
    )
    session.submit_answer(_fire_use_action(session.pending, target=0))
    reveal = _step_until(session, lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0)
    reveal_action = next(
        action
        for action in reveal.legal_actions
        if isinstance(action, SelectCards)
        and reveal.slots[action.picks[0]].card is not None
        and reveal.slots[action.picks[0]].card.card_id == spades[0]
    )
    session.submit_answer(reveal_action)

    discard = _step_until(session, lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0)
    payload = pending_payload(session)
    assert payload["spec"]["optional"] is True
    assert payload["context"]["name"] == "火攻"
    assert "同花色" in payload["context"]["requirement"]
    assert payload["reveal"]["seat"] == 0
    assert payload["reveal"]["card"]["card_id"] == spades[0], "使用者看得见亮出的那一张"
    assert [slot["card"]["card_id"] for slot in payload["slots"]] == [spades[0], spades[1]], (
        "选择面只铺同花色手牌"
    )
    assert any(action["kind"] == "Pass" for action in payload["legal_actions"])

    discard_action = next(
        action
        for action in discard.legal_actions
        if isinstance(action, SelectCards)
        and discard.slots[action.picks[0]].card is not None
        and discard.slots[action.picks[0]].card.card_id == spades[1]
    )
    session.submit_answer(discard_action)
    _step_until(session, lambda p: p.kind == QueryKind.PLAY_PHASE and p.actor == 0)

    from sgs.effects import DamageNature

    assert session.engine.state.player(0).hp == 3, "对自己使用 ⇒ 自己受到 1 点火焰伤害"
    assert session.engine.state.player(0).hp_max == 4
    frames = session.engine.damage_frames
    assert len(frames) == 1, "一次火攻伤害只压一个伤害帧"
    assert frames[0]["nature"] is DamageNature.FIRE, "属性 = 火焰（WEB 会话的真实帧）"
    assert frames[0]["channel"].card_id == _fire_card_id(), "渠道牌 = 火攻本体"
    assert spades[1] in session.engine.state.discard, "弃掉的那张进弃牌堆"
    assert _fire_card_id() in session.engine.state.discard, "火攻本体随后也进弃牌堆"
    assert any(
        record.get("kind") == "delta"
        and record.get("delta_type") == "hp_change"
        and record.get("seat") == 0
        and record.get("amount") == -1
        for record in (_record_payload(r) for r in session.records())
    ), "目标受到 1 点伤害"

    entries = _narrative(
        session.records(),
        viewer=0,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    text = _line_text(entries)
    # 票 07：展示与亮出分开——火攻的公开牌是「展示」（旧档 card_reveal 也走同一分支）。
    assert "展示" in text and "弃置" in text and "受到 1 点伤害" in text


def test_fire_attack_pass_with_a_same_suit_card_deals_no_damage() -> None:
    """有同花色也可以放弃：一条 Pass = 零伤害，手牌 / 弃牌堆都不动。"""
    spades = _fire_suit_cards(Suit.SPADE)
    session = _fire_session(user_hand=(spades[0], spades[1]))
    session.submit_answer(_fire_use_action(session.pending, target=0))
    reveal = _step_until(session, lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0)
    session.submit_answer(reveal.legal_actions[0])
    discard = _step_until(session, lambda p: p.kind == QueryKind.SELECT_CARDS and p.actor == 0)

    before_discard = tuple(session.engine.state.discard)
    pass_action = next(action for action in discard.legal_actions if isinstance(action, Pass))
    session.submit_answer(pass_action)
    _step_until(session, lambda p: p.kind == QueryKind.PLAY_PHASE and p.actor == 0)

    assert session.engine.state.player(0).hp == 4, "放弃 ⇒ 零伤害"
    hand = tuple(session.engine.state.player(0).hand)
    assert spades[0] in hand and spades[1] in hand, "同花色手牌留在手里"
    assert spades[0] not in session.engine.state.discard
    assert spades[1] not in session.engine.state.discard
    assert set(session.engine.state.discard) - set(before_discard) == {_fire_card_id()}, (
        "只有火攻本体进弃牌堆"
    )
    assert not any(
        record.get("delta_type") == "hp_change"
        for record in (_record_payload(r) for r in session.records())
    ), "放弃不产生任何体力变化"
    entries = _narrative(
        session.records(),
        viewer=0,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    assert "放弃" in _line_text(entries)


def test_fire_attack_without_a_same_suit_card_has_no_discard_query_and_narrates_auto_pass() -> None:
    """无同花色 ⇒ 引擎不发弃牌询问（自动放弃）；事件流写「放弃（无可弃的同花色牌）」。"""
    club = _fire_suit_cards(Suit.CLUB)[0]
    spade = _fire_suit_cards(Suit.SPADE)[0]
    heart = _fire_suit_cards(Suit.HEART)[0]
    club2 = _fire_suit_cards(Suit.CLUB)[1]
    spade2 = _fire_suit_cards(Suit.SPADE)[1]
    # 人类：梅花 + 黑桃（无红桃）；摸牌也只摸梅花 / 黑桃；目标亮一张红桃 ⇒ 没有同花色。
    session = _fire_session(
        user_hand=(club, spade), target_hand=(heart,), top=(club2, spade2)
    )
    driver = _FireDriver(reveal=heart)
    session.participants = (_HaltSeat(), driver, _FireDriver(), _FireDriver())
    session.submit_answer(_fire_use_action(session.pending, target=1))
    selection_queries = []
    for _ in range(200):
        pending = session.pending
        if pending is None:
            break
        if pending.kind == QueryKind.SELECT_CARDS and pending.actor == 0:
            selection_queries.append(pending)
        if pending.kind == QueryKind.PLAY_PHASE and pending.actor == 0:
            break
        session.submit_answer(_FireDriver().answer(pending))
    assert selection_queries == [], "没有同花色 ⇒ 使用者收不到弃牌询问（不是死步骤）"
    assert session.engine.state.player(1).hp == 4, "零伤害"

    entries = _narrative(
        session.records(),
        viewer=0,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    text = _line_text(entries)
    # 票 07：火攻的公开牌写「展示」（不是「亮出」）；放弃行仍按帧补。
    assert "展示" in text
    assert "放弃（无可弃的同花色牌）" in text, text
    assert "受到 1 点伤害" not in text


# ---------------------------------------------------------------------------
# M5-08b：铁索 1–2 目标 + 重铸入口（真会话 / 投影 / 叙事）
#
# 引擎侧（M5-03）已经保证：铁索是 1–2 目标的普通锦囊（可指定自己、无距离、0 目标非法、
# 同座不可重复、开无懈窗口、无次数限制），重铸是独立的 `Reforge` Action（仅出牌阶段、
# 不算使用、不开无懈、不消耗次数、牌进弃牌堆并摸一张、移动原因 `REFORGE`）。
# 本段钉的是**界面读取方**：候选索引里「使用」的组合与「重铸」分离、提交后两个目标
# 按各自状态独立翻转、重铸恰一次且不经过目标 / 无懈、事件流写「重铸」。
# ---------------------------------------------------------------------------

_IRON_PACK = None


def _iron_pack():
    """军争 160 档（惰性加载；铁索不在此档之外）。"""
    global _IRON_PACK
    if _IRON_PACK is None:
        from sgs.data import load_content_pack

        _IRON_PACK = load_content_pack(deck_profile="standard_ex_160")
    return _IRON_PACK


def _iron_card_id() -> int:
    return cards_of_type(_iron_pack(), "iron_chain")[0]


def _iron_card_ids() -> set[int]:
    return set(cards_of_type(_iron_pack(), "iron_chain"))


def _iron_session(*, hand=None, chained=(False, False, False, False)):
    """4 座构造局面：座位 0 = 人类、首回合出牌阶段；``chained`` 给各座初始横置态。

    与 :func:`_fire_session` 同一姿态：引擎行为真跑，只有人类座位的询问被挂起、由用例
    显式应答；其余座位走最小合法应答。``hand`` 缺省只有一张【铁索连环】。
    """
    from sgs.data import RuleConfig as _RuleConfig

    pack = _iron_pack()
    iron = _iron_card_id()
    user_hand = (iron,) if hand is None else tuple(hand)
    used = set(user_hand)
    seats = [
        SeatSpec(hp=4, hand=user_hand, chained=chained[0]),
        SeatSpec(hp=4, chained=chained[1]),
        SeatSpec(hp=4, chained=chained[2]),
        SeatSpec(hp=4, chained=chained[3]),
    ]
    state = build_state(
        pack=pack,
        seats=seats,
        deck=tuple(i for i in range(len(pack.deck.cards)) if i not in used),
        turn_seat=0,
        rule_config=_RuleConfig(first_seat=0),
    )
    from sgs_web.session import Session as _Session

    session = _Session(
        seed=1,
        player_count=4,
        ai="random",
        human_seat=0,
        hero_pool=None,
        timeout_seconds=None,
        pack=pack,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(
        _HaltSeat() if seat == 0 else _FireDriver() for seat in range(4)
    )
    session.drive()
    return session


def _iron_use_action(pending, targets):
    iron = _iron_card_id()
    for action in pending.legal_actions:
        if (
            isinstance(action, UseCard)
            and action.card.card_id == iron
            and action.targets == tuple(targets)
        ):
            return action
    raise AssertionError(f"出牌阶段没有对 {targets} 使用铁索的候选")


def _drive_until_human_play(session) -> list:
    """把人类座位推回出牌阶段；返回途中经过的无懈询问（真窗口，不是替身）。"""
    nullifies = []
    for _ in range(300):
        pending = session.pending
        if pending is None:
            break
        if pending.kind == QueryKind.PLAY_PHASE and pending.actor == 0:
            return nullifies
        if getattr(pending, "cause", None) == WindowCause.NULLIFY:
            nullifies.append(pending)
        session.submit_answer(_FireDriver().answer(pending))
    raise AssertionError("300 步内没有回到人类座位的出牌阶段")


def test_iron_chain_candidate_index_offers_self_and_one_or_two_targets() -> None:
    """候选索引：铁索可指定自己，组合只有 1 个或 2 个目标；重铸不冒充「使用」组合。"""
    session = _iron_session()
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    payload = pending_payload(session)
    iron = _iron_card_id()

    entry = payload["candidate_index"][str(iron)]
    assert entry["pool"] == [0, 1, 2, 3], "4 座存活 ⇒ 池是全部座位（含自己）"
    assert [0] in entry["combos"], "可以只指定自己"
    assert [0, 1] in entry["combos"] and [1, 2] in entry["combos"], "两个目标的组合都在"
    assert entry["min_targets"] == 1 and entry["max_targets"] == 2, "min=1 / max=2"
    assert [] not in entry["combos"], "重铸是独立 Action，不得把 0 目标混进使用组合"

    reforge = [
        action for action in payload["legal_actions"] if action["kind"] == "Reforge"
    ]
    assert len(reforge) == 1, "可重铸的牌各给一条独立 Reforge 候选"
    assert reforge[0]["card"]["card_id"] == iron
    assert "targets" not in reforge[0], "重铸没有目标字段（不是 UseCard 的变体）"


def test_iron_chain_single_self_target_toggles_and_opens_the_nullify_window() -> None:
    """1 个目标（自己）：横置状态翻转、开无懈窗口、不消耗使用次数。"""
    session = _iron_session(chained=(False, True, False, False))
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    session.submit_answer(_iron_use_action(pending, (0,)))

    nullifies = _drive_until_human_play(session)

    assert nullifies, "普通锦囊 ⇒ 使用后必须经过无懈窗口（真询问）"
    assert all(pending.kind == QueryKind.RESPOND for pending in nullifies)
    assert all(pending.cause == WindowCause.NULLIFY for pending in nullifies)
    assert all(
        any(action.kind == "Pass" for action in pending.legal_actions)
        for pending in nullifies
    ), "无懈窗口里至少有「放弃」"
    assert session.engine.state.player(0).chained is True, "自己：未横置 → 横置"
    assert session.engine.state.player(1).chained is True, "未指定的目标保持原状"
    assert _iron_card_id() in session.engine.state.discard, "结算后进弃牌堆"


def test_iron_chain_two_targets_toggle_each_seat_independently() -> None:
    """2 个目标：每个目标独立 toggle（已横置 → 重置、未横置 → 横置）。"""
    session = _iron_session(chained=(False, True, False, False))
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    session.submit_answer(_iron_use_action(pending, (1, 2)))

    nullifies = _drive_until_human_play(session)

    assert nullifies, "2 目标同样开无懈窗口"
    assert session.engine.state.player(1).chained is False, "已横置 → 重置"
    assert session.engine.state.player(2).chained is True, "未横置 → 横置"
    assert session.engine.state.player(0).chained is False, "未指定的自己不动"
    assert session.engine.state.player(3).chained is False, "未指定的座位不动"


def test_reforge_moves_the_card_to_discard_and_draws_one_without_nullify() -> None:
    """重铸 = 恰一次真实提交：弃置 + 摸一张、不经过目标步 / 无懈窗口、不消耗使用次数。"""
    from sgs.state import Reforge

    session = _iron_session(hand=(_iron_card_id(),))
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    payload = pending_payload(session)
    reforge = [action for action in pending.legal_actions if isinstance(action, Reforge)]
    assert len(reforge) == 1, "手里有可重铸的牌 ⇒ 恰一条 Reforge 候选"
    assert reforge[0].card.card_id == _iron_card_id()
    assert payload["legal_actions"].count(
        next(
            action for action in payload["legal_actions"]
            if action["kind"] == "Reforge"
        )
    ) == 1

    before_hand = tuple(session.engine.state.player(0).hand)
    before_deck = len(session.engine.state.deck)
    before_discard = tuple(session.engine.state.discard)
    before_counts = dict(session.engine.state.player(0).card_use_counts)

    session.submit_answer(reforge[0])

    after = session.pending
    assert after is not None and after.kind == QueryKind.PLAY_PHASE and after.actor == 0, (
        "重铸后直接回到出牌阶段：不进入目标选择、不开无懈窗口"
    )
    hand = tuple(session.engine.state.player(0).hand)
    assert _iron_card_id() not in hand, "重铸后牌离开手牌"
    assert len(hand) == len(before_hand), "弃一张 + 摸一张 ⇒ 手牌数不变"
    assert len(session.engine.state.deck) == before_deck - 1, "摸的那一张来自牌堆"
    assert _iron_card_id() in session.engine.state.discard, "牌进弃牌堆"
    assert set(session.engine.state.discard) - set(before_discard) == {_iron_card_id()}
    assert dict(session.engine.state.player(0).card_use_counts) == before_counts, (
        "重铸不算使用 ⇒ 不消耗任何使用次数"
    )

    moves = [
        record
        for record in (_record_payload(item) for item in session.records())
        if record.get("kind") == "delta"
        and record.get("delta_type") == "card_move"
        and record.get("reason") == "REFORGE"
    ]
    assert len(moves) == 1, "重铸只落一条 REFORGE 的移动记录"
    assert moves[0]["to_zone"]["zone"] == "discard"


def test_reforge_is_narrated_as_reforge_not_discard() -> None:
    """事件流（简易档）写「重铸」：既不写「弃置」，也不泄露 REFORGE / Reforge 英文。"""
    from sgs.state import Reforge

    session = _iron_session(hand=(_iron_card_id(),))
    session.submit_answer(next(
        action for action in session.pending.legal_actions if isinstance(action, Reforge)
    ))
    _drive_until_human_play(session)

    entries = _narrative(
        session.records(),
        viewer=0,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    text = _line_text(entries)
    reforge_move = next(
        record
        for record in (_record_payload(item) for item in session.records())
        if record.get("kind") == "delta"
        and record.get("delta_type") == "card_move"
        and record.get("reason") == "REFORGE"
    )
    line = _line_at(entries, reforge_move["seq"])
    assert line is not None, "重铸必须有一行事件流"
    assert "重铸" in line["text"] and "铁索连环" in line["text"], line["text"]
    assert "弃置" not in line["text"], line["text"]
    assert "REFORGE" not in text and "Reforge" not in text, text


def test_reforge_is_not_offered_for_non_reforgeable_cards() -> None:
    """重铸入口以 `legal_actions` 里的 Reforge 为唯一判据：不可重铸的牌没有。"""
    pack = _iron_pack()
    slash = cards_of_type(pack, "slash")[0]
    session = _iron_session(hand=(_iron_card_id(), slash))
    payload = pending_payload(session)
    reforge_cards = {
        action["card"]["card_id"]
        for action in payload["legal_actions"]
        if action["kind"] == "Reforge"
    }
    assert reforge_cards == {_iron_card_id()}, "只有可重铸的【铁索连环】有 Reforge 候选"
    assert slash not in reforge_cards


def test_reforge_is_not_offered_outside_the_play_phase() -> None:
    """非出牌阶段（真会话的【闪】窗口）里，手里有铁索也没有 Reforge 候选。"""
    session = Session(
        seed=17,
        player_count=8,
        ai="heuristic",
        timeout_seconds=None,
        pack=_iron_pack(),
    )
    pending = session.pending
    assert pending is not None and pending.kind != QueryKind.PLAY_PHASE, (
        "这个种子的人类首个询问不是出牌阶段（前置断言）"
    )
    hand = tuple(session.engine.state.player(session.human_seat).hand)
    assert _iron_card_ids() & set(hand), "手里确实有铁索，否则这条断言是空转"
    payload = pending_payload(session)
    assert all(action["kind"] != "Reforge" for action in payload["legal_actions"]), (
        "非出牌阶段不出现重铸候选"
    )


# ---------------------------------------------------------------------------
# 票 05（庞统移动版【连环】）：技能授予的重铸与**牌名级预发动**可以同时挂在一张牌上
#
# 验收报障（2026-11-02 实机）：♣【借刀杀人】点不出「重铸」。前端 `card-face.js:activateCard`
# 原先让 `cardPreactivationManifest` 抢在 `toggleFocus` 之前 ⇒ 焦点永远设不上，而重铸入口
# （`options.js:renderReforgeEntry`）只认 `state.focusCardId`。前端修法的前提是**服务端载荷**
# 真的把两样同时下发：本节钉的就是这份载荷（写方 = 引擎 `_build_query` 的
# ``card_preactivations`` + 【连环】的 ``_lianhuan_reforge``）。
# ---------------------------------------------------------------------------


def _reforge_preactivation_session():
    """4 座构造局面：座位 0 = 庞统移动版（出牌阶段、手里两张♣牌），座位 1 装备武器。

    用**构造局面**而不是种子：``card_preactivations`` 要有人装备武器才有持刀者池，
    "哪两张牌"必须是断言的一部分，不想随 AI / 武将池的改动漂。♣牌按**花色**挑（同名牌
    在标准 108 里各有两个版本，只有♣那两张会被【连环】授予重铸）。
    """
    pack = _context_pack()
    borrowed = next(
        card_id
        for card_id in cards_of_type(pack, "borrowed_sword")
        if pack.deck.cards[card_id].suit is Suit.CLUB
    )
    crossbow = next(
        card_id
        for card_id in cards_of_type(pack, "crossbow")
        if pack.deck.cards[card_id].suit is Suit.CLUB
    )
    weapon = cards_of_type(pack, "qinggang_sword")[0]
    used = {borrowed, crossbow, weapon}
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=3, hp_max=3, hand=(borrowed, crossbow), hero="pangtong_mobile"),
            SeatSpec(hp=4, equip=(weapon,)),
            SeatSpec(hp=4),
            SeatSpec(hp=4),
        ],
        deck=tuple(i for i in range(len(pack.deck.cards)) if i not in used),
        turn_seat=0,
        rule_config=RuleConfig(first_seat=0),
    )
    session = Session(
        seed=1,
        player_count=4,
        ai="random",
        human_seat=0,
        hero_pool=None,
        timeout_seconds=None,
        pack=pack,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(
        _HaltSeat() if seat == 0 else _FireDriver() for seat in range(4)
    )
    session.drive()
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE and pending.actor == 0, (
        "前置：构造局面的首个询问就是座位 0 的出牌阶段"
    )
    return session, borrowed, crossbow


def test_reforge_and_the_card_name_preactivation_coexist_on_one_card() -> None:
    """票 05 / 缺陷 A 的载荷前提：♣【借刀杀人】同时有 ``Reforge`` 与两步预发动清单。

    前端读方（`card-face.js:activateCard` / `options.js:renderReforgeEntry`）要在**同一份**
    pending 上同时画「使用【借刀杀人】」与「重铸【借刀杀人】」——缺任何一样，票 05 的两个
    入口就无处可挂。裸借刀在 ``legal_actions`` 里**没有** ``UseCard`` 候选（清单是它唯一的
    使用路径），故这条不是"顺手多下发一个键"，而是界面不能把点牌全让给重铸的原因。
    """
    from sgs.state import Reforge

    session, borrowed, crossbow = _reforge_preactivation_session()
    payload = pending_payload(session)

    assert set(payload["card_preactivations"]) == {"borrowed_sword"}, (
        f"牌名级预发动清单按卡牌类型下发：{set(payload['card_preactivations'])}"
    )
    steps = payload["card_preactivations"]["borrowed_sword"]
    assert [step["name"] for step in steps] == ["seat", "seat"], "两步都是选座位"
    assert [step["min"] for step in steps] == [1, 1]

    reforge_cards = {
        action["card"]["card_id"]
        for action in payload["legal_actions"]
        if action["kind"] == "Reforge"
    }
    assert reforge_cards == {borrowed, crossbow}, (
        f"♣借刀与♣装备各一条重铸候选：{reforge_cards}"
    )
    assert not any(
        action.get("kind") == "UseCard"
        and (action.get("card") or {}).get("card_id") == borrowed
        for action in payload["legal_actions"]
    ), "裸借刀没有 UseCard 候选 ⇒ 清单是它唯一的使用入口"

    entry = payload["candidate_index"][str(borrowed)]
    assert entry["combos"] == [] and entry["pool"] == [], "重铸牌只保留「可点」的条目"
    assert entry["min_targets"] == 0 and entry["max_targets"] == 0, (
        "重铸不进「使用」的目标聚合（票 05 的界面据 max_targets == 0 说「只能重铸」）"
    )

    # 重铸 ♣装备之后（票 §2 的服务端事实）：清单与另一张牌的重铸候选都还在。
    hand_before = tuple(session.engine.state.player(0).hand)
    session.submit_answer(next(
        action
        for action in session.pending.legal_actions
        if isinstance(action, Reforge) and action.card.card_id == crossbow
    ))
    after = session.pending
    assert after is not None and after.kind == QueryKind.PLAY_PHASE and after.actor == 0, (
        "重铸后直接回到出牌阶段"
    )
    payload_after = pending_payload(session)
    assert set(payload_after["card_preactivations"]) == {"borrowed_sword"}, (
        "重铸一张♣装备不改变另一张牌的预发动清单"
    )
    reforge_after = {
        action["card"]["card_id"]
        for action in payload_after["legal_actions"]
        if action["kind"] == "Reforge"
    }
    assert reforge_after == {borrowed}, "♣借刀的重铸候选仍在（界面的入口有东西可挂）"
    hand_after = set(session.engine.state.player(0).hand)
    assert borrowed in hand_after and crossbow not in hand_after, "重铸的那张走了、借刀还在"
    assert len(hand_after) == len(hand_before), "弃一张 + 摸一张 ⇒ 手牌数不变"
    assert payload_after["candidate_index"][str(borrowed)]["max_targets"] == 0


# ---------------------------------------------------------------------------
# M5-08c：酒界面（出牌阶段 / 濒死自救 / 每回合一次）
#
# 引擎侧（M5-04）已经保证：出牌阶段【酒】是**自己为目标**的 UseCard（目标恒为
# ``(source,)``）、每游戏回合一次（两种用法共用计数键）、回合末清 ``wine_active`` 与
# 计数、濒死自救只在**濒死者自己**的求桃窗口里出现且不产生加伤。本段钉的是**界面
# 读取方**：候选索引里「自己为目标 / 无目标步」、使用后本回合第二张【酒】从
# ``legal_actions`` 消失、求桃窗口里的【酒】可被自救、他人濒死没有【酒】入口、
# 回合末清理后下回合重新可用，以及仅「呈现」不等于自动提交。
# ---------------------------------------------------------------------------

_WINE_PACK = None


def _wine_pack():
    """军争 160 档（惰性加载；酒在标准 108 与 160 两档都有）。"""
    global _WINE_PACK
    if _WINE_PACK is None:
        _WINE_PACK = load_content_pack(deck_profile="standard_ex_160")
    return _WINE_PACK


def _wine_card_ids() -> list[int]:
    return cards_of_type(_wine_pack(), "wine")


def _wine_slash_id() -> int:
    return cards_of_type(_wine_pack(), "slash")[0]


class _WineDriver:
    """把 AI 座位推过「攻击 / 弃牌 / 响应」的脚本；人类座位的询问由用例自己答。

    ``slash_target`` 非空时，首个出牌阶段对那个座位用一张【杀】——用来把**真会话**
    推到求桃窗口，不测规则本身。其它时机一律「有 Pass 就 Pass，否则首个候选」。
    """

    def __init__(self, *, slash_target: int | None = None) -> None:
        self.slash_target = slash_target
        self.used_slash = False

    def respond(self, query):  # noqa: ANN001 - Participant 协议
        return self.answer(query)

    def answer(self, query):  # noqa: ANN001
        if query.kind == QueryKind.PLAY_PHASE and self.slash_target is not None and not self.used_slash:
            for action in query.legal_actions:
                if (
                    isinstance(action, UseCard)
                    and action.card.type == "slash"
                    and action.targets == (self.slash_target,)
                ):
                    self.used_slash = True
                    return action
        if query.kind == QueryKind.PLAY_PHASE:
            for action in query.legal_actions:
                if isinstance(action, EndPhase):
                    return action
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def _wine_session(*, player_count: int = 4, hand: tuple[int, ...] | None = None):
    """构造局面：座位 0 = 人类、首回合出牌阶段；``hand`` 缺省两张【酒】+ 一张【杀】。

    与 :func:`_iron_session` 同一姿态：引擎行为真跑，只有人类座位的询问挂起、由用例
    显式应答；其余座位走 :class:`_WineDriver` 的最小合法应答。
    """
    from sgs.data import RuleConfig as _RuleConfig

    pack = _wine_pack()
    wines = _wine_card_ids()
    user_hand = (
        (wines[0], wines[1], _wine_slash_id()) if hand is None else tuple(hand)
    )
    used = set(user_hand)
    seats = [SeatSpec(hp=4, hand=user_hand)]
    seats.extend(SeatSpec(hp=4) for _ in range(player_count - 1))
    state = build_state(
        pack=pack,
        seats=seats,
        deck=tuple(i for i in range(len(pack.deck.cards)) if i not in used),
        turn_seat=0,
        rule_config=_RuleConfig(first_seat=0),
    )
    from sgs_web.session import Session as _Session

    session = _Session(
        seed=1,
        player_count=player_count,
        ai="random",
        human_seat=0,
        hero_pool=None,
        timeout_seconds=None,
        pack=pack,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(
        _HaltSeat() if seat == 0 else _WineDriver() for seat in range(player_count)
    )
    session.drive()
    return session


def _wine_near_death_session(*, human_seat: int, human_hand: tuple[int, ...]):
    """构造 4 座：座位 0 对座位 1 用【杀】把 1 号打到濒死。

    ``human_seat`` = 1 时人类是濒死者（自救窗口）；= 2 时人类是旁观者（他人濒死窗口）。
    座位 1 的濒死者手里另有一张【酒】（仅人类为 2 时用来钉「不出现」）。
    """
    from sgs.data import RuleConfig as _RuleConfig

    pack = _wine_pack()
    wines = _wine_card_ids()
    slash = _wine_slash_id()
    hand0 = tuple(human_hand) if human_seat == 0 else (slash,)
    hand1 = tuple(human_hand) if human_seat == 1 else (wines[4],)
    hand2 = tuple(human_hand) if human_seat == 2 else ()
    seats = [
        SeatSpec(hp=4, hand=hand0),
        SeatSpec(hp=1, hand=hand1),
        SeatSpec(hp=4, hand=hand2),
        SeatSpec(hp=4),
    ]
    used = set()
    for spec in seats:
        used.update(spec.hand)
    state = build_state(
        pack=pack,
        seats=seats,
        deck=tuple(i for i in range(len(pack.deck.cards)) if i not in used),
        turn_seat=0,
        rule_config=_RuleConfig(first_seat=0),
    )
    from sgs_web.session import Session as _Session

    session = _Session(
        seed=1,
        player_count=4,
        ai="random",
        human_seat=human_seat,
        hero_pool=None,
        timeout_seconds=None,
        pack=pack,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = tuple(
        _HaltSeat() if seat == human_seat
        else (_WineDriver(slash_target=1) if seat == 0 else _WineDriver())
        for seat in range(4)
    )
    session.drive()
    return session


def _wine_actions(pending, card_id: int | None = None) -> list:
    return [
        action
        for action in pending.legal_actions
        if isinstance(action, UseCard)
        and action.card.type == "wine"
        and (card_id is None or action.card.card_id == card_id)
    ]


def _wine_use_records(session) -> list[dict]:
    """记录流里所有**被接受**的【酒】使用（按 seq 升序）。"""
    out = []
    for record in session.records():
        payload = _record_payload(record)
        if payload.get("kind") != "action" or not payload.get("accepted"):
            continue
        action = payload.get("action") or {}
        card = action.get("card") or {}
        if action.get("kind") == "UseCard" and card.get("type") == "wine":
            out.append(payload)
    return out


def _wine_change_records(session) -> list[dict]:
    return [
        _record_payload(record)
        for record in session.records()
        if _record_payload(record).get("delta_type") == "wine_change"
    ]


def test_wine_play_phase_needs_no_target_step_and_one_use_card_submits() -> None:
    """出牌阶段【酒】= 自己为目标、无目标步；提交一次 = 恰一条 UseCard，事件流可读。"""
    wines = _wine_card_ids()
    session = _wine_session()
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE and pending.actor == 0
    payload = pending_payload(session)

    # 候选索引：两张【酒】都只有「自己」这一组；没有第二个座位可点（= 无目标步）。
    for wine in wines[:2]:
        entry = payload["candidate_index"][str(wine)]
        assert entry["pool"] == [0], "【酒】的池只有自己（不给座位加目标高亮）"
        assert entry["combos"] == [[0]], "唯一的合法组合 = 对自己使用"
        assert entry["min_targets"] == 1 and entry["max_targets"] == 1
    wine_offers = _wine_actions(pending)
    assert len(wine_offers) == 2 and all(action.targets == (0,) for action in wine_offers), (
        "出牌阶段两张【酒】各一条候选，目标恒为自己"
    )

    first = next(action for action in wine_offers if action.card.card_id == wines[0])
    session.submit_answer(first)

    assert session.engine.state.player(0).wine_active is True, "出牌阶段使用 ⇒ 置加伤状态"
    uses = _wine_use_records(session)
    assert len(uses) == 1, "一次提交只产生一条被接受的 UseCard【酒】"
    assert uses[0]["action"]["targets"] == [0], "提交出去的就是对自己使用（原样取自候选）"
    changes = _wine_change_records(session)
    assert len(changes) == 1 and changes[0]["active"] is True and changes[0]["seat"] == 0

    entries = _narrative(
        session.records(),
        viewer=0,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    text = _line_text(entries)
    assert "使用【酒】" in text, f"事件流要能读出「使用【酒】」：{text}"
    assert "UseCard" not in text and "wine" not in text.lower(), text


def test_the_second_wine_is_not_offered_in_the_same_game_turn() -> None:
    """使用后本回合第二张【酒】从 legal_actions / 候选索引消失（牌仍留手里、置灰）。"""
    wines = _wine_card_ids()
    session = _wine_session()
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    first = next(action for action in _wine_actions(pending) if action.card.card_id == wines[0])
    session.submit_answer(first)

    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE and pending.actor == 0
    payload = pending_payload(session)
    assert not _wine_actions(pending), "同一游戏回合的第二张【酒】不得再进合法候选"
    assert str(wines[1]) not in payload["candidate_index"], (
        "第二张【酒】没有候选条目 ⇒ 界面按「候选消失」置灰，不产生非法应答"
    )
    snapshot = visible_snapshot(session)
    hand_ids = [card["card_id"] for card in snapshot["self_hand"]]
    assert wines[1] in hand_ids, "牌还在手里（只是本回合不能用）"
    assert dict(session.engine.state.player(0).card_use_counts).get("wine") == 1


def test_near_death_wine_self_rescue_recovers_one_without_the_bonus() -> None:
    """自己濒死：求桃窗口里有【酒】；提交一次 = 回复 1、不产生任何加伤 / wine_change。"""
    wines = _wine_card_ids()
    session = _wine_near_death_session(human_seat=1, human_hand=(wines[0],))
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.DODGE and pending.actor == 1
    session.submit_answer(next(action for action in pending.legal_actions if isinstance(action, Pass)))
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PEACH and pending.actor == 1, (
        "人类（濒死者）的求桃窗口"
    )
    payload = pending_payload(session)
    entry = payload["candidate_index"][str(wines[0])]
    assert entry["pool"] == [1] and entry["combos"] == [[1]], "目标恒为濒死者自己"
    offers = _wine_actions(pending)
    assert len(offers) == 1 and offers[0].targets == (1,)

    session.submit_answer(offers[0])

    assert session.engine.state.player(1).hp == 1, "【酒】自救回复 1 点"
    assert session.engine.state.player(1).wine_active is False, "濒死用法不产生加伤"
    assert not _wine_change_records(session), "濒死自救不得留下任何 wine_change"
    uses = _wine_use_records(session)
    assert len(uses) == 1 and uses[0]["action"]["targets"] == [1]

    entries = _narrative(
        session.records(),
        viewer=1,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    text = _line_text(entries)
    assert "使用【酒】" in text, text
    assert "回复 1 点体力" in text, f"自救要读得出回复 1 点：{text}"


def test_wine_is_not_offered_for_another_seats_near_death() -> None:
    """他人濒死：人类手里有【酒】也不进候选；界面因此没有【酒】入口、零 wine_change。"""
    wines = _wine_card_ids()
    peach_id = cards_of_type(_wine_pack(), "peach")[0]
    session = _wine_near_death_session(human_seat=2, human_hand=(wines[0], peach_id))
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PEACH and pending.actor == 2
    payload = pending_payload(session)
    assert not _wine_actions(pending), "对他人的濒死不能用【酒】"
    assert str(wines[0]) not in payload["candidate_index"], "没有【酒】的候选条目"
    snapshot = visible_snapshot(session)
    assert wines[0] in [card["card_id"] for card in snapshot["self_hand"]], (
        "牌仍在手里，只是这个窗口不能用"
    )
    peach = next(
        action
        for action in pending.legal_actions
        if isinstance(action, UseCard) and action.card.type == "peach"
    )
    assert peach.targets == (1,), "仍然可以用【桃】救别人（对照）"

    session.submit_answer(peach)

    assert session.engine.state.player(1).hp == 1
    assert not _wine_change_records(session)
    assert wines[0] in list(session.engine.state.player(2).hand), "【酒】未被误用 / 误弃"


def test_wine_is_available_again_after_turn_end_cleanup() -> None:
    """回合末清掉 wine_active 与「本回合已用」；下个自己的回合【酒】重新可用。"""
    wines = _wine_card_ids()
    session = _wine_session(player_count=2)
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE and pending.actor == 0
    first = next(action for action in _wine_actions(pending) if action.card.card_id == wines[0])
    session.submit_answer(first)
    assert session.engine.state.player(0).wine_active is True

    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    session.submit_answer(next(action for action in pending.legal_actions if isinstance(action, EndPhase)))
    # 2 人局：AI 的整个回合也跑完，挂起停在人类的下一个出牌阶段。
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE and pending.actor == 0
    assert session.engine.state.turn_seat == 0
    assert session.engine.state.player(0).wine_active is False, "回合末清理加伤状态"
    assert "wine" not in dict(session.engine.state.player(0).card_use_counts), (
        "回合末清理「本回合已用【酒】」"
    )
    payload = pending_payload(session)
    entry = payload["candidate_index"][str(wines[1])]
    assert entry["pool"] == [0] and entry["combos"] == [[0]]
    offers = _wine_actions(pending)
    assert [action.card.card_id for action in offers] == [wines[1]], (
        "下个自己的回合，手里剩下那张【酒】重新可用"
    )
    assert any(payload_record.get("timing") == "TURN_END" for payload_record in map(
        _record_payload, session.records()
    )), "确实经过了回合末（不是同一个回合的错觉）"


def test_offering_wine_submits_nothing_until_the_player_answers() -> None:
    """只把【酒】放进候选不等于提交：没有玩家应答时零 action、零 wine_change、牌不动。"""
    wines = _wine_card_ids()
    session = _wine_session()
    pending = session.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    records = [_record_payload(record) for record in session.records()]
    assert not [record for record in records if record.get("kind") == "action"], (
        "候选里出现【酒】不会替玩家自动使用"
    )
    assert not _wine_change_records(session)
    assert wines[0] in list(session.engine.state.player(0).hand)
    assert session.engine.state.player(0).wine_active is False
    assert session.pending is pending, "询问原样挂着，等玩家自己决定"


# ---------------------------------------------------------------------------
# M5-08d：新状态显示（新卡面 / 横置 / 酒 / 伤害飘字 / 事件流中文）
#
# 本票**只做展示**：`src/sgs/` 一行不改，`display.py` / `narrative.py` / `static/` 只读
# 服务端已下发的事实。本段钉的是服务端的**展示契约**：新牌名 / 属性的翻法、横置与酒的
# 状态字段、伤害数字的颜色（火红 / 雷蓝 / 普通白），以及新 delta 在事件流里的中文。
# DOM（虚线与泛红）由 `tests/support/ui_smoke.mjs` 的 M5-08d 组钉。
# ---------------------------------------------------------------------------


def _damage_classes(entries: list[dict], seat: int) -> list[str]:
    """某座位「受到 N 点伤害」那一条里的伤害数字颜色类（``dmg`` / ``dmg-fire`` / ...）。"""
    for entry in entries:
        segments = entry.get("segments") or []
        if entry.get("kind") != "line" or not segments:
            continue
        if segments[0].get("text") != f"座位{seat}" or "受到" not in entry["text"]:
            continue
        return [seg["cls"] for seg in segments if seg["cls"].startswith("dmg")]
    raise AssertionError(f"事件流里没有座位 {seat} 的受伤行：{[e['text'] for e in entries]}")


def _fire_attack_damage_session(*, target: int = 1):
    """真会话：人类（0）对 ``target`` 用火攻，弃一张同花色牌 ⇒ 目标吃 1 点火焰伤害。"""
    spades = _fire_suit_cards(Suit.SPADE)
    session = _fire_session(
        user_hand=(spades[0], spades[1]),
        target_hand=(spades[2],),
    )
    session.submit_answer(_fire_use_action(session.pending, target=target))
    discard = _step_until(
        session,
        lambda pending: pending.kind == QueryKind.SELECT_CARDS
        and pending.actor == session.human_seat,
    )
    discard_action = next(
        action
        for action in discard.legal_actions
        if isinstance(action, SelectCards)
        and discard.slots[action.picks[0]].card is not None
        and discard.slots[action.picks[0]].card.card_id == spades[1]
    )
    session.submit_answer(discard_action)
    _step_until(
        session,
        lambda pending: pending.kind == QueryKind.PLAY_PHASE
        and pending.actor == session.human_seat,
    )
    return session, target


def _attribute_slash_conduction_session(card_type: str):
    """真会话：0 号位对横置的 1 号位打出 ``card_type``，1 号位吃属性伤害后传导给 2 号位。"""
    card = cards_of_type(_iron_pack(), card_type)[0]
    session = _iron_session(hand=(card,), chained=(False, True, True, False))
    pending = session.pending
    action = next(
        item
        for item in pending.legal_actions
        if isinstance(item, UseCard) and item.card.card_id == card and item.targets == (1,)
    )
    session.submit_answer(action)
    _drive_until_human_play(session)
    return session


def test_m5_fire_slash_fire_attack_and_conduction_damage_floats_are_red() -> None:
    """火焰伤害飘红：火杀、火攻、以及“渠道牌沿用源伤害”的连环传导都取火焰色。"""
    fire_slash = _attribute_slash_conduction_session("fire_slash")
    entries = _narrative(
        fire_slash.records(),
        viewer=0,
        heroes=fire_slash.hero_assignments,
        pack_id=fire_slash.pack.pack_id,
    )
    assert _damage_classes(entries, 1) == ["dmg-fire"], "火杀命中 ⇒ 红"
    assert _damage_classes(entries, 2) == ["dmg-fire"], "传导沿用源渠道牌 ⇒ 仍红"
    conduction = _line_at(
        entries,
        next(
            record["seq"]
            for record in _delta_records(fire_slash, "hp_change")
            if record["seat"] == 2
        ),
    )
    assert conduction is not None and "受到 1 点伤害" in conduction["text"], conduction

    fire_attack, target = _fire_attack_damage_session()
    entries = _narrative(
        fire_attack.records(),
        viewer=0,
        heroes=fire_attack.hero_assignments,
        pack_id=fire_attack.pack.pack_id,
    )
    assert _damage_classes(entries, target) == ["dmg-fire"], "火攻的火焰伤害 ⇒ 红"


def test_m5_thunder_slash_and_lightning_damage_floats_are_blue() -> None:
    """雷电伤害飘蓝：雷杀（含传导）与既有的【闪电】都不回归成普通白。"""
    thunder_slash = _attribute_slash_conduction_session("thunder_slash")
    entries = _narrative(
        thunder_slash.records(),
        viewer=0,
        heroes=thunder_slash.hero_assignments,
        pack_id=thunder_slash.pack.pack_id,
    )
    assert _damage_classes(entries, 1) == ["dmg-thunder"], "雷杀命中 ⇒ 蓝"
    assert _damage_classes(entries, 2) == ["dmg-thunder"], "传导沿用源渠道牌 ⇒ 仍蓝"

    lightning = _lethal_lightning_session()
    entries = _narrative(
        lightning.records(),
        viewer=0,
        heroes=lightning.hero_assignments,
        pack_id=lightning.pack.pack_id,
    )
    assert _damage_classes(entries, 1) == ["dmg-thunder"], "【闪电】命中 ⇒ 蓝（既有雷电伤害）"


def test_m5_plain_damage_floats_stay_white() -> None:
    """普通伤害不变色：普通【杀】的伤害数字仍是默认色。"""
    session = _attribute_slash_conduction_session("slash")
    entries = _narrative(
        session.records(),
        viewer=0,
        heroes=session.hero_assignments,
        pack_id=session.pack.pack_id,
    )
    assert _damage_classes(entries, 1) == ["dmg"], "普通伤害 ⇒ 白"
    assert not [entry for entry in entries if _damage_classes(entries, 1) != ["dmg"]]


def _delta_records(session, delta_type: str) -> list[dict]:
    return [
        payload
        for payload in (_record_payload(record) for record in session.records())
        if payload.get("kind") == "delta" and payload.get("delta_type") == delta_type
    ]


def test_m5_narrative_reads_chain_reset_reveal_wine_and_reforge_in_chinese() -> None:
    """事件流（简易档）：横置 / 重置 / 亮牌 / 酒 / 重铸各有一行可读中文，没有英文枚举。"""
    # 横置 / 重置：同一张铁索让两个目标独立翻转 ⇒ 两个 chained_change 各一行。
    iron = _iron_session(hand=(_iron_card_id(),), chained=(False, True, False, False))
    iron.submit_answer(_iron_use_action(iron.pending, (1, 2)))
    _drive_until_human_play(iron)
    entries = _narrative(
        iron.records(),
        viewer=0,
        heroes=iron.hero_assignments,
        pack_id=iron.pack.pack_id,
    )
    changes = {record["seat"]: record for record in _delta_records(iron, "chained_change")}
    assert changes[1]["chained"] is False and changes[2]["chained"] is True, changes
    reset_line = _line_at(entries, changes[1]["seq"])
    chain_line = _line_at(entries, changes[2]["seq"])
    assert reset_line is not None and "重置" in reset_line["text"], reset_line
    assert chain_line is not None and "横置" in chain_line["text"], chain_line
    assert "chained_change" not in _line_text(entries)

    # 展示：火攻公开的那一张，事件流写「展示【牌名】」（票 07 起展示与亮出分开）。
    fire_attack, _target = _fire_attack_damage_session()
    reveals = _delta_records(fire_attack, "show")
    assert len(reveals) == 1, "前置：火攻恰好公开一张"
    entries = _narrative(
        fire_attack.records(),
        viewer=0,
        heroes=fire_attack.hero_assignments,
        pack_id=fire_attack.pack.pack_id,
    )
    reveal_line = _line_at(entries, reveals[0]["seq"])
    assert reveal_line is not None and "展示" in reveal_line["text"], reveal_line
    assert "亮出" not in reveal_line["text"], reveal_line
    assert "【" in reveal_line["text"] and "】" in reveal_line["text"], reveal_line
    assert "show" not in _line_text(entries) and "card_reveal" not in _line_text(entries)

    # 酒：状态变化有中文行（置位 / 加伤消失），且不落 wine / wine_change 英文。
    wine = _wine_session()
    first = next(
        action for action in _wine_actions(wine.pending) if action.card.card_id == _wine_card_ids()[0]
    )
    wine.submit_answer(first)
    entries = _narrative(
        wine.records(),
        viewer=0,
        heroes=wine.hero_assignments,
        pack_id=wine.pack.pack_id,
    )
    changes = _delta_records(wine, "wine_change")
    assert len(changes) == 1 and changes[0]["active"] is True, changes
    wine_line = _line_at(entries, changes[0]["seq"])
    assert wine_line is not None and "酒" in wine_line["text"], wine_line
    text = _line_text(entries)
    assert "wine_change" not in text and "wine" not in text.lower()

    # 重铸：写「重铸」不写「弃置」，也不落 REFORGE / Reforge / iron_chain 英文。
    reforge = _iron_session(hand=(_iron_card_id(),))
    from sgs.state import Reforge

    reforge.submit_answer(next(
        action for action in reforge.pending.legal_actions if isinstance(action, Reforge)
    ))
    _drive_until_human_play(reforge)
    entries = _narrative(
        reforge.records(),
        viewer=0,
        heroes=reforge.hero_assignments,
        pack_id=reforge.pack.pack_id,
    )
    moves = [
        record
        for record in _delta_records(reforge, "card_move")
        if record.get("reason") == "REFORGE"
    ]
    assert len(moves) == 1, moves
    reforge_line = _line_at(entries, moves[0]["seq"])
    assert reforge_line is not None and "重铸" in reforge_line["text"], reforge_line
    assert "弃置" not in reforge_line["text"], reforge_line
    text = _line_text(entries)
    for forbidden in ("REFORGE", "Reforge", "iron_chain", "FIRE"):
        assert forbidden not in text, f"事件流漏出英文枚举 {forbidden!r}：{text}"


_M5_NEW_CARD_TYPES = (
    "fire_slash",
    "thunder_slash",
    "wine",
    "iron_chain",
    "vine_armor",
    "silver_lion",
    "ancient_scimitar",
    "vermilion_feather_fan",
    "hualiu",
)
"""M5 新牌名（展示契约要逐张核对的闭集；【火攻】/【闪电】的**伤害属性**另由飘字测试钉）。"""


def test_m5_new_card_faces_come_from_the_server_display_contract() -> None:
    """新卡面：火杀 / 雷杀 = 「杀」+ 红 / 蓝；酒 / 铁索 / 五件装备 = 服务端牌名 + 描述 + 槽位 / 范围。"""
    from sgs_web.display import card_payload

    pack = _iron_pack()
    names = {card_type.id: card_type.name for card_type in pack.card_types}
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec()],
        deck=tuple(range(len(pack.deck.cards))),
    )
    faces = {
        card_type: card_payload(state.card(cards_of_type(pack, card_type)[0]))
        for card_type in _M5_NEW_CARD_TYPES
    }

    assert faces["fire_slash"]["display_name"] == "杀", "火杀卡面显示「杀」，不是「火杀」"
    assert faces["fire_slash"]["attribute"] == "火焰"
    assert faces["thunder_slash"]["display_name"] == "杀", "雷杀卡面显示「杀」"
    assert faces["thunder_slash"]["attribute"] == "雷电"
    for card_type in ("fire_slash", "thunder_slash"):
        assert faces[card_type]["description"], f"{card_type} 要带服务端描述（悬停读它）"

    for card_type in _M5_NEW_CARD_TYPES[2:]:
        face = faces[card_type]
        assert face["display_name"] == names[card_type], (
            f"{card_type} 的卡面名必须逐字取内容包的牌名：{face['display_name']!r}"
        )
        assert face["description"], f"{card_type} 的服务端描述为空"

    equipment = {
        "ancient_scimitar": ("weapon", 2),
        "vermilion_feather_fan": ("weapon", 4),
        "vine_armor": ("armor", None),
        "silver_lion": ("armor", None),
        "hualiu": ("horse_defense", None),
    }
    for card_type, (slot, attack_range) in equipment.items():
        face = faces[card_type]
        assert face["slot"] == slot, f"{card_type} 槽位 = {slot}（服务端 CardRef 派生）"
        assert face["attack_range"] == attack_range, (
            f"{card_type} 攻击范围 = {attack_range}（服务端 CardRef 派生）"
        )

    # 描述只有服务端一份：前端脚本不抄任何新牌名的描述全文（与既有 U1-04d 同一判据）。
    from sgs_web.descriptions import CARD_DESCRIPTIONS

    static = REPO_ROOT / "tools" / "sgs_web" / "static"
    scripts = {path.name: path.read_text(encoding="utf-8") for path in static.glob("*.js")}
    for card_type in _M5_NEW_CARD_TYPES:
        text = CARD_DESCRIPTIONS[card_type]
        for name, source in scripts.items():
            assert text not in source, f"{name} 硬编码了 {card_type} 的描述全文"


def test_m5_real_chained_and_wine_states_reach_the_seat_display_contract() -> None:
    """横置 / 酒是**投影事实**：真实铁索 toggle 与【酒】使用后，座位字段与展示契约同步。"""
    from sgs_web.display import seat_display

    iron = _iron_session(hand=(_iron_card_id(),), chained=(False, True, False, False))
    iron.submit_answer(_iron_use_action(iron.pending, (1, 2)))
    _drive_until_human_play(iron)
    view = project(iron.engine.state, 0)
    assert [player.chained for player in view.players[:3]] == [False, False, True], (
        "座位 1 已横置 ⇒ 重置；座位 2 未横置 ⇒ 横置"
    )
    assert seat_display(view.players[0])["chained"] is False
    assert seat_display(view.players[2])["chained"] is True
    snapshot = visible_snapshot(iron)
    assert [player["chained"] for player in snapshot["players"][:3]] == [False, False, True]

    wine = _wine_session()
    wine.submit_answer(next(
        action for action in _wine_actions(wine.pending)
        if action.card.card_id == _wine_card_ids()[0]
    ))
    view = project(wine.engine.state, 0)
    assert view.players[0].wine_active is True, "使用【酒】后投影为真"
    assert seat_display(view.players[0])["wine_active"] is True
    assert visible_snapshot(wine)["players"][0]["wine_active"] is True

    pending = wine.pending
    assert pending is not None and pending.kind == QueryKind.PLAY_PHASE
    wine.submit_answer(next(
        action for action in pending.legal_actions if isinstance(action, EndPhase)
    ))
    # 其余 AI 座位的回合也跑完，挂起停在人类的下一个出牌阶段。
    assert wine.engine.state.player(0).wine_active is False, "回合末清理"
    view = project(wine.engine.state, 0)
    assert view.players[0].wine_active is False
    assert seat_display(view.players[0])["wine_active"] is False


# ---------------------------------------------------------------------------
# yijiang-2014-round2 票 26：座位卡的全局距离增减读数
# ---------------------------------------------------------------------------


def _distance_bonus_payload(specs, *, pack=None):
    """真实 ``visible_snapshot`` 里每个座位的 ``distance_bonus``（票 26 的唯一读取方）。"""
    from types import SimpleNamespace

    from support import build_state

    resolved = _context_pack() if pack is None else pack
    used = [card for spec in specs for card in (*spec.hand, *spec.equip, *spec.judge)]
    state = build_state(
        pack=resolved,
        seats=specs,
        deck=tuple(
            card_id for card_id in range(len(resolved.deck.cards)) if card_id not in used
        ),
        turn_seat=0,
    )
    snapshot = visible_snapshot(
        SimpleNamespace(
            engine=Engine.from_state(state, seed=1), human_seat=0, pack=resolved
        )
    )
    return [player["distance_bonus"] for player in snapshot["players"]]


def test_the_seat_payload_carries_the_global_distance_bonus(monkeypatch) -> None:
    """票 26 §4：0 / −1 马 / −1 马 + 马术 = −2 / 只对某一座位的修饰器 = 0；
    另加**实体 +1 马与 −1 全局同时成立**的双向读数（2026-11-17 实机报障的回归）。

    读数走**真实产出路径**（``visible_snapshot`` → ``display.seat_display``），不直调
    ``distance_bonus``：这条断言防的是"算了却没下发"。
    """
    from support import SeatSpec

    pack = _context_pack()
    horses = {
        card.type: card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card.type in ("chitu", "jueying")
    }
    chitu, jueying = horses["chitu"], horses["jueying"]

    def sides(attack: int, defense: int) -> dict[str, int]:
        return {"attack": attack, "defense": defense}

    assert _distance_bonus_payload([SeatSpec(), SeatSpec()]) == [
        sides(0, 0),
        sides(0, 0),
    ], "没有距离修饰器 ⇒ 两侧都是 0（前端据此不画节点）"
    assert _distance_bonus_payload(
        [SeatSpec(equip=(chitu,)), SeatSpec()]
    ) == [sides(-1, 0), sides(0, 0)], "−1 进攻马：攻马槽 −1"
    assert _distance_bonus_payload(
        [SeatSpec(hero="machao", equip=(chitu,)), SeatSpec()]
    ) == [sides(-2, 0), sides(0, 0)], "马术 −1 + 进攻马 −1 = 攻马槽 −2（用户原话）"
    assert _distance_bonus_payload(
        [SeatSpec(), SeatSpec(equip=(jueying,))]
    ) == [sides(0, 0), sides(0, 1)], "+1 防御马只体现在客体侧 ⇒ 防马槽 +1"
    assert _distance_bonus_payload(
        [SeatSpec(hero="machao", equip=(jueying,)), SeatSpec()]
    ) == [sides(-1, 1), sides(0, 0)], (
        "马术 −1 + 防御马 +1 ⇒ 攻马槽 −1 **且** 防马槽 +1（两侧不抵消；"
        "2026-11-17 实机报障：旧实现只算净数 0，导致实体 +1 马不显示）"
    )
    assert _distance_bonus_payload(
        [SeatSpec(hero="machao", equip=(chitu, jueying)), SeatSpec()]
    ) == [sides(-2, 1), sides(0, 0)], "两个坐骑槽 + 马术同时成立：−2 / +1 各画各的"

    # 只对某一座位的修饰器：合成一条 DISTANCE 回调，**只**把"到座位 1"的距离 +1。
    from types import MappingProxyType, SimpleNamespace

    from sgs.skills import CarrierKind, Modifier, ModifierPoint, SkillDef
    from sgs.skills import catalog as catalog_module

    def _target_only(state, ctx, current):
        del state
        if ctx.owner != ctx.subject:
            return current
        return current + 1 if ctx.target == 1 else current

    synthetic = "test.ticket26.target_only_distance"
    definitions = dict(catalog_module.CATALOG)
    definitions[synthetic] = SkillDef(
        skill_id=synthetic,
        locked=True,
        carrier=CarrierKind.HERO,
        modifiers=(Modifier(ModifierPoint.DISTANCE, _target_only),),
    )
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(definitions))

    from sgs.effects import distance
    from support import build_state

    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec()],
        deck=tuple(
            card_id
            for card_id in range(len(pack.deck.cards))
            if card_id not in {chitu, jueying}
        ),
        turn_seat=0,
    )
    state.player(0).granted_skills.append(synthetic)
    assert distance(state, 0, 1) == 2, "前提：这条合成修饰器真的把距离 1 → 2"
    snapshot = visible_snapshot(
        SimpleNamespace(
            engine=Engine.from_state(state, seed=1), human_seat=0, pack=pack
        )
    )
    assert [player["distance_bonus"] for player in snapshot["players"]] == [
        sides(0, 0),
        sides(0, 0),
    ], "只对某一座位的修饰器不进全局读数（哨兵 target 让逐目标回调不命中）"


def test_a_two_way_relic_distance_modifier_is_counted_once() -> None:
    """PvE 遗物「距离 −1」是**双向**修饰器，读数只计一次（bug-batch 票 01 §要做什么 7 / R15）。

    报障（用户 2026-11-29 "否掉、没问题"的反面）：牌面只有一句「距离 −1」，规则层两个方向
    都减 1（`tests/test_relic_skills.py::test_the_distance_relic_shortens_distance_in_both_directions`
    钉住，本票**不动**它）。但 `distance_bonus` 的两趟只读查询各计一次 ⇒ 座位卡显示
    ``attack=-2``（实际每向 −1）。

    修法在**显示侧**：两趟查询各带一个可辨识的 ctx 标记，遗物回调在客体侧那一趟闭嘴
    （主体侧那一趟已经把它计进读数）。**结算语义不变**——`distance()` 不带那个标记。
    读数走真实产出路径（`visible_snapshot` → `display.seat_display`）。
    """
    from types import SimpleNamespace

    from sgs.effects import distance
    from sgs.skills.relics import RELIC_DISTANCE

    pack = _context_pack()
    state = build_state(
        pack=pack,
        seats=[SeatSpec() for _ in range(5)],
        deck=deck_excluding(pack),
        turn_seat=0,
        rule_config=RuleConfig(player_count=5),
    )
    state.player(0).relics = [RELIC_DISTANCE]
    engine = Engine.from_state(state, seed=1)
    snapshot = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    )
    bonuses = [player["distance_bonus"] for player in snapshot["players"]]
    assert bonuses[0] == {"attack": -1, "defense": 0}, (
        f"双向修饰器只计一次：攻马槽 −1、防马槽 0（报障：显示成 −2）：{bonuses[0]}"
    )
    assert bonuses[1:] == [{"attack": 0, "defense": 0}] * 4, (
        f"别的座位不受这条遗物影响：{bonuses[1:]}"
    )

    # 结算语义**不动**：五座里座位 0 与 3 的座位距离是 2，两向都 −1 ⇒ 1。
    assert (distance(engine.state, 0, 3), distance(engine.state, 3, 0)) == (1, 1), (
        "R15：规则层两个方向照旧各减 1（本票只改显示）"
    )


def test_every_distance_modifier_only_indexes_its_own_owner() -> None:
    """``distance_bonus`` 两侧都可能把座位槽换成哨兵：DISTANCE 回调只许索引 ``ctx.owner``。

    ``-1`` 在 Python 里仍是合法下标（末位），"读了哨兵"不会抛错、只会静默算错，故这条
    只能是**静态**闸门：扫描 ``CATALOG`` 里全部 ``ModifierPoint.DISTANCE`` 回调的源码，
    ``state.player(...)`` 的实参必须是 ``ctx.owner``（实例持有者恒是真座位），且不许直接
    下标 ``state.players``。新加的距离修饰器因此会被这条拦下，而不是等实机读数漂了才查。
    """
    import ast
    import inspect
    import textwrap

    from sgs.effects import ModifierPoint
    from sgs.skills import CATALOG

    handlers: dict[int, tuple[str, object]] = {}
    for skill_id, definition in CATALOG.items():
        for modifier in definition.modifiers:
            if modifier.point is ModifierPoint.DISTANCE:
                handlers.setdefault(id(modifier.handler), (skill_id, modifier.handler))
    assert {
        "equip.chitu",
        "hero.machao.mashu",
        "hero.jie_gongsunzan.yicong",
        "hero.shen_caocao_mobile.feiying",
        "hero.jie_weiyan_mobile.qimou",
        "hero.wuyi.benxi",
    } <= {skill_id for skill_id, _ in handlers.values()}, (
        "DISTANCE 回调清单变了（新增 / 删除都要重新看一遍哨兵判据）"
    )

    offenders: list[str] = []
    for skill_id, handler in handlers.values():
        tree = ast.parse(textwrap.dedent(inspect.getsource(handler)))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "player"
                and node.args
            ):
                arg = node.args[0]
                owned = (
                    isinstance(arg, ast.Attribute)
                    and arg.attr == "owner"
                    and isinstance(arg.value, ast.Name)
                    and arg.value.id == "ctx"
                )
                if not owned:
                    offenders.append(f"{skill_id}: {ast.unparse(node)}")
            if (
                isinstance(node, ast.Subscript)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "players"
            ):
                offenders.append(f"{skill_id}: {ast.unparse(node)}")
    assert not offenders, (
        "DISTANCE 回调把 subject / target 当座位索引了（distance_bonus 会在哨兵上取错座位）："
        + "；".join(offenders)
    )


# ---------------------------------------------------------------------------
# M5-bugfix（C / D）：真 HTTP 的点击顺序与预发动纯 CardRef
#
# 两条固定构造局面（`tests/support/m5_fixture_server.py`）经**真的** `serve._Handler`
# 建局 + 应答：不起端口、不起线程，但 HTTP 报文、路由、解析、状态码与 JSON 都是产品代码
# （与 :func:`_post_with_the_real_handler` 同一条缝）。
# ---------------------------------------------------------------------------

_FIXTURE_CARD_REF_KEYS = (
    "card_id",
    "type",
    "name",
    "suit",
    "rank",
    "slot",
    "attack_range",
    "color",
    "virtual_sources",
)


def _fixture_session_over_http(name: str):
    """经真 handler 建一局构造局面；返回 ``(registry, session_id, 建局响应体)``。"""
    from support.m5_fixture_server import FixtureRegistry

    registry = FixtureRegistry(runs_dir="/tmp/unused")
    status, body = _post_with_the_real_handler(registry, "/api/sessions", {"fixture": name})
    assert status == 200, body
    return registry, body["session_id"], body


def _fixture_answer(registry, session_id: str, after: int, action: dict):
    return _post_with_the_real_handler(
        registry,
        f"/api/sessions/{session_id}/answer?after={after}&logs=0",
        {"action": action},
    )


def test_a_real_http_iron_chain_answer_keeps_the_click_order() -> None:
    """M5-bugfix（C）：经真 HTTP 提交 ``targets=[3, 2]`` ⇒ 记录里的结算顺序也是 3 → 2。

    界面侧按点击顺序取候选（`answer.js`），服务端这一侧必须**照单接受**并原样结算：
    记录流里这次 ``UseCard`` 的 ``targets`` 是 ``(3, 2)``，随后两条 ``chained_change``
    的座位顺序 = 3、2（不是引擎默认的逆时针升序）。无懈窗口由人类放弃（同一局真窗口）。
    """
    registry, session_id, body = _fixture_session_over_http("iron_chain")
    pending = body["pending"]
    assert pending["kind"] == "PLAY_PHASE"
    seq = pending["seq"]
    iron_actions = [
        action
        for action in pending["legal_actions"]
        if action["kind"] == "UseCard" and action["card"]["type"] == "iron_chain"
    ]
    orders = {tuple(action["targets"]) for action in iron_actions}
    assert (3, 2) in orders and (2, 3) in orders, (
        "铁索声明了 preserve_target_order ⇒ 两种点击顺序都必须是合法候选"
    )
    clicked = next(action for action in iron_actions if tuple(action["targets"]) == (3, 2))

    status, answer = _fixture_answer(registry, session_id, body["cursor"], clicked)
    assert status == 200, answer
    records = list(answer["records"])
    cursor, pending = answer["cursor"], answer["pending"]
    # 无懈窗口是真询问：人类逐个「放弃」，直到铁索的两个目标都结算完。
    for _ in range(6):
        if pending is None:
            break
        passes = [
            action for action in pending["legal_actions"] if action["kind"] == "Pass"
        ]
        if not passes:
            break
        status, answer = _fixture_answer(registry, session_id, cursor, passes[0])
        assert status == 200, answer
        records.extend(answer["records"])
        cursor, pending = answer["cursor"], answer["pending"]

    changed = [
        record for record in records if record.get("delta_type") == "chained_change"
    ]
    assert [record["seat"] for record in changed] == [3, 2], (
        "铁索按使用者的点击顺序结算：先 3 后 2（记录流里的 chained_change 顺序）"
    )

    session = registry.get(session_id)
    accepted = [
        record
        for record in session.engine.records
        if record.kind == "action"
        and record.accepted
        and record.action.answers_seq == seq
    ]
    assert accepted, "这次使用必须作为 accepted=true 的 action 记录写进记录流"
    assert accepted[0].action.kind == "UseCard"
    assert accepted[0].action.targets == (3, 2), "记录里的目标顺序 = 提交的点击顺序"


def test_a_real_http_borrowed_sword_preactivation_needs_a_bare_card_ref() -> None:
    """M5-bugfix（D）：借刀预发动的应答必须用**纯 CardRef**（展示副本被服务端 400 拒绝）。

    报障原文 = ``UseCard.card.attribute Extra inputs are not permitted``：界面曾把展示卡
    原样塞进 ``UseCard.card``。修复在界面（``core.js:bareCardRef``），**不放宽**服务端
    ``CardRef``；这条真 HTTP 用例钉住两端：装饰过的应答 400、纯 CardRef 200，且这次使用
    出现在记录流里（accepted=true），卡面与提交的纯 CardRef 逐字段相同。
    """
    registry, session_id, body = _fixture_session_over_http("borrowed_sword")
    pending = body["pending"]
    assert pending["kind"] == "PLAY_PHASE"
    assert "borrowed_sword" in pending["card_preactivations"], (
        "借刀的可用性只在预发动清单上（裸候选已被收回）"
    )
    card = next(
        face
        for face in body["snapshot"]["self_hand"]
        if face["type"] == "borrowed_sword"
    )
    assert "display_name" in card and "attribute" in card, "快照里的手牌是带展示字段的副本"
    seq = pending["seq"]

    decorated = {
        "kind": "UseCard",
        "card": card,
        "targets": [1],
        "designations": [0],
        "answers_seq": seq,
    }
    status, rejected = _fixture_answer(registry, session_id, body["cursor"], decorated)
    assert status == 400, rejected
    assert "Extra inputs are not permitted" in rejected["error"], (
        "服务端的 CardRef 是严格模型：这正是界面必须投影成纯 CardRef 的原因"
    )

    bare = {key: card[key] for key in _FIXTURE_CARD_REF_KEYS if key in card}
    status, answer = _fixture_answer(
        registry,
        session_id,
        body["cursor"],
        {"kind": "UseCard", "card": bare, "targets": [1], "designations": [0], "answers_seq": seq},
    )
    assert status == 200, answer
    accepted = [
        record
        for record in answer["records"]
        if record["kind"] == "action"
        and record.get("accepted")
        and (record.get("action") or {}).get("answers_seq") == seq
    ]
    assert accepted, "这次使用必须出现在下发的记录流里（accepted=true）"

    session = registry.get(session_id)
    action_records = [
        record
        for record in session.engine.records
        if record.kind == "action" and record.accepted and record.action.answers_seq == seq
    ]
    assert action_records, "这次使用必须写进记录流"
    use = action_records[0].action
    assert use.kind == "UseCard"
    assert use.card.model_dump(mode="json") == bare, "记录里的牌面就是提交的纯 CardRef"
    assert use.targets == (1,) and use.designations == (0,), "持刀者 A / 附带指定 Bn 原样落账"


# ---------------------------------------------------------------------------
# M6 票 20：三条**构造 tape**（觉醒 / 额外回合 / 区域放置）经**真 handler**的往返
#
# 与 `tests/test_web.sh` 的 socket 版共用同一份计划（`support.web_client.m6_tape_handlers`）：
# 这里不起端口、不起线程，但 HTTP 报文、路由、解析、状态码与 JSON 都是产品代码
# （与 :func:`_post_with_the_real_handler` 同一条缝）。判据 = 每条 tape 都跑完且它的
# "原语真的发生了"旗标全部命中（觉醒 / turn_change(extra=true) / 快照里的 hero_zones）。
# ---------------------------------------------------------------------------


def test_the_m6_fixture_tapes_run_over_the_real_http_handler() -> None:
    from support import web_client
    from support.m6_fixture_server import FixtureRegistry

    for name in web_client.M6_TAPES:
        registry = FixtureRegistry(runs_dir="/tmp/unused")
        status, body = _post_with_the_real_handler(
            registry, "/api/sessions", {"fixture": name}
        )
        assert status == 200, body
        session_id = body["session_id"]
        assert body["deck_profile"] == "standard_108"
        choose, observe = web_client.m6_tape_handlers(name)
        state: dict = {}
        answers = 0
        while not body["finished"]:
            pending = body["pending"]
            assert pending is not None, f"{name}：未终局却没有待应答询问"
            observe("pending", body, pending, state)
            action = choose(pending, state)
            assert action is not None, f"{name}：固定策略没有可选候选"
            status, body = _fixture_answer(registry, session_id, body["cursor"], action)
            assert status == 200, body
            observe("answer", body, pending, state)
            answers += 1
            assert answers < 200, f"{name}：200 次应答仍未终局"
        assert answers >= 1, f"{name}：一次真实往返都没有"
        missing = [flag for flag in web_client.M6_TAPE_EXPECTATIONS[name] if not state.get(flag)]
        assert not missing, f"{name}：这些判据没命中：" + "；".join(
            web_client.M6_TAPE_FAILURES[name][flag] for flag in missing
        )
        session = registry.get(session_id)
        assert session.engine.finished
        assert session.engine.records[-1].kind == "game_end"


# ---------------------------------------------------------------------------
# U3-04：技能发动派生通道 `skill_events`（spec D8.2 / D9；票 04 的接入层半边）
#
# 引擎 / 记录流不动：接入层从**未裁剪**的记录流里派生「已接受、kind=ActivateSkill」
# 的那几条，给出 `{seq, seat, skill_id, name, targets}`。名字来自接入层展示表
# （`projection._skill_display_name`），前端不自建 skill_id → 中文映射。
# 同一份响应的 `records` 仍把 action 裁成 `{kind, answers_seq}`（不泄露 choices / picks）。
# ---------------------------------------------------------------------------


def _fanjian_activation_record(session: Session):
    """本局里第一条已接受的 `ActivateSkill` 记录（真会话：AI 周瑜反间人类座位）。"""
    for record in session.records():
        if getattr(record, "kind", None) != "action" or not getattr(record, "accepted", False):
            continue
        if getattr(getattr(record, "action", None), "kind", None) == "ActivateSkill":
            return record
    return None


def test_the_session_view_derives_skill_events_for_an_accepted_activation() -> None:
    """真会话（AI 周瑜反间人类座位）：`skill_events` 给出座位 / 技能 id / 中文名 / 目标，
    且同一响应的 `records` 仍把 action 裁成 `{kind, answers_seq}`（不泄露 choices）。"""
    from sgs_web.serve import GameRegistry

    session = _session_at_the_fanjian_suit_step(timeout_seconds=None)
    registry = GameRegistry(runs_dir="/tmp/unused")
    body = registry.view(session, after=-1, logs_after=0)

    activation = _fanjian_activation_record(session)
    assert activation is not None, "反间真会话里必须有已接受的 ActivateSkill 记录"
    action = activation.action
    assert action.kind == "ActivateSkill"
    assert action.skill_id == "hero.zhouyu.fanjian"
    assert action.choices == ("seat:1",), f"真记录里的指定编码：{action.choices}"

    events = [event for event in body["skill_events"] if event["seq"] == activation.seq]
    assert len(events) == 1, f"这条发动必须恰好派生一条 skill_events：{body['skill_events']}"
    event = events[0]
    assert set(event) == {"seq", "seat", "skill_id", "name", "targets", "hero"}, (
        f"skill_events 的字段形状必须稳定：{event}"
    )
    assert event == {
        "seq": activation.seq,
        "seat": 0,  # 应答这条 ActivateSkill 的那次询问的 actor（记录流已下发的公开事实）
        "skill_id": "hero.zhouyu.fanjian",
        "name": "反间",  # 中文名来自接入层展示表（projection._skill_display_name）
        "targets": [1],  # choices 里 `seat:` 前缀的选项，按出现顺序
        # 技能**原主**（skills-voice）：借来的技能按原主找台词，故这一位由 skill_id 的
        # 命名空间解析，不依赖"座位上是谁"。
        "hero": "周瑜",
    }, event

    # 同一响应的 records：那条 action 仍被裁成 {kind, answers_seq}，choices / picks 不泄露。
    visible = [record for record in body["records"] if record.get("seq") == activation.seq]
    assert len(visible) == 1, f"同一条记录必须原样下发一次：{visible}"
    clipped = visible[0]
    assert clipped["kind"] == "action"
    assert clipped["action"] == {
        "kind": "ActivateSkill",
        "answers_seq": action.answers_seq,
    }, f"records 里的 action 必须仍被裁成 {{kind, answers_seq}}：{clipped['action']}"
    assert "choices" not in clipped["action"] and "picks" not in clipped["action"], (
        f"下发体不得泄露具体选择：{clipped['action']}"
    )
    # 更宽的判据：这一批里**别人的** action 都只有这两个键（不是只裁了反间那一条）。
    # U4-06 / D13 起，查看者**自己的**应答按 viewer 展开（本夹具里人类是座位 1、还没有应答过，
    # 故这里仍应全是座位 0 的裁剪载荷）。
    query_actors = query_actor_map(session.records())
    for record in body["records"]:
        if record.get("kind") != "action" or not isinstance(record.get("action"), dict):
            continue
        actor = query_actors.get(record["action"].get("answers_seq"))
        if actor == body["human_seat"]:
            continue
        assert set(record["action"]) == {"kind", "answers_seq"}, (
            f"别人的 action 下发面被放宽了：{record['action']}"
        )


def test_skill_events_follow_the_record_cursor_and_only_cover_accepted_activations() -> None:
    """派生是**纯函数**且按与 `records` 同一游标增量：`seq > after`、
    只取已接受的 `ActivateSkill`、`seat:` 前缀按出现顺序解析成座位号。"""
    from sgs_web.projection import skill_events_after

    state = Session(seed=1, ai="random", timeout_seconds=None, player_count=2).engine.state
    records = [
        {"kind": "query", "seq": 1, "query": {"actor": 2}},
        # 已接受但不是技能发动：不产事件（使用牌 / 打出牌不飘技能名）。
        {"kind": "action", "seq": 2, "accepted": True,
         "action": {"kind": "UseCard", "answers_seq": 1, "targets": [0]}},
        # 未接受的技能发动：不产事件。
        {"kind": "action", "seq": 3, "accepted": False,
         "action": {"kind": "ActivateSkill", "answers_seq": 1,
                    "skill_id": "hero.zhouyu.fanjian", "choices": ["seat:0"]}},
        {"kind": "query", "seq": 4, "query": {"actor": 1}},
        # 已接受的技能发动：座位取应答那次询问的 actor；seat: 选项按顺序成 targets。
        {"kind": "action", "seq": 5, "accepted": True,
         "action": {"kind": "ActivateSkill", "answers_seq": 4,
                    "skill_id": "hero.zhouyu.fanjian",
                    "choices": ["seat:0", "heart", "seat:3"]}},
        {"kind": "query", "seq": 6, "query": {"actor": 0}},
        # 装备技（equip.<牌名 id>）走同一张展示表：中文名取装备牌名。
        {"kind": "action", "seq": 7, "accepted": True,
         "action": {"kind": "ActivateSkill", "answers_seq": 6,
                    "skill_id": "equip.qinggang_sword", "choices": []}},
    ]

    events = skill_events_after(records, after=-1, state=state)
    assert [event["seq"] for event in events] == [5, 7], (
        f"只产已接受的 ActivateSkill，且按记录顺序：{events}"
    )
    assert events[0] == {
        "seq": 5, "seat": 1, "skill_id": "hero.zhouyu.fanjian",
        "name": "反间", "targets": [0, 3], "hero": "周瑜",
    }, events[0]
    assert events[1]["name"] == "青釭剑", f"装备技的中文名取装备牌名：{events[1]}"
    assert events[1]["targets"] == [], "没有 seat: 选项 ⇒ targets 为空（制衡这类只飘名）"

    assert [event["seq"] for event in skill_events_after(records, after=5, state=state)] == [7], (
        "与 records 同一游标：只给 seq > after 的那几条"
    )
    assert skill_events_after(records, after=7, state=state) == []


def test_skill_events_carry_the_skills_own_hero_so_borrowed_skills_find_their_voice() -> None:
    """`hero` = **技能原主**（skills-voice，用户 2026-12-04 报障：左慈借技能没声音）。

    左慈【化身】借来的技能仍带原主命名空间（`hero.guanyu.wusheng`），所以"座位上是谁"不够用：
    台词素材在原主目录下。装备 / 遗物 / 合成键没有原主 ⇒ **不带**这个键（前端回退座位武将）。
    """
    from sgs_web.projection import skill_events_after

    state = Session(seed=1, ai="random", timeout_seconds=None, player_count=2).engine.state
    records = [
        {"kind": "query", "seq": 1, "query": {"actor": 0}},
        # 座位 0 是左慈，借来的是关羽的【武圣】——技能 id 仍是 `hero.guanyu.wusheng`。
        {"kind": "action", "seq": 2, "accepted": True,
         "action": {"kind": "ActivateSkill", "answers_seq": 1,
                    "skill_id": "hero.guanyu.wusheng", "choices": []}},
        {"kind": "query", "seq": 3, "query": {"actor": 1}},
        # 装备技没有原主：不带 hero 键。
        {"kind": "action", "seq": 4, "accepted": True,
         "action": {"kind": "ActivateSkill", "answers_seq": 3,
                    "skill_id": "equip.qinggang_sword", "choices": []}},
    ]

    events = skill_events_after(records, after=-1, state=state)

    borrowed, equip = events
    assert borrowed["hero"] == "关羽", f"借来的技能要按原主查表：{borrowed}"
    assert borrowed["seat"] == 0, "座位仍是发动者（左慈），与 hero 各管一件事"
    assert "hero" not in equip, f"装备技没有原主，不许带这个键：{equip}"


def test_skill_events_carry_the_variant_only_when_the_activation_has_one() -> None:
    """skills-voice 票 03：变体只在**有**的时候带（今天的唯一载体 = 整军的成功 / 失败）。

    记录流那一路永远不带这个键 ⇒ 既有载荷逐字节不变；前端按"键在不在"决定去
    ``voice/<技能>/<变体>/`` 还是 ``voice/<技能>/``。
    """
    from types import SimpleNamespace

    from sgs_web.projection import skill_events_after

    state = Session(seed=1, ai="random", timeout_seconds=None, player_count=2).engine.state
    activations = [
        SimpleNamespace(
            seq=3,
            seat=0,
            skill_id="hero.huangfusong.zhengjun",
            targets=(),
            variant="失败",
        ),
        SimpleNamespace(
            seq=4, seat=0, skill_id="hero.jie_zhouyu.yingzi", targets=(), variant=None
        ),
    ]

    events = skill_events_after([], after=-1, state=state, activations=activations)

    assert events[0]["variant"] == "失败", events[0]
    assert "variant" not in events[1], f"没有变体的发动不许带这个键：{events[1]}"


def test_skill_events_do_not_special_case_which_skill_specifies_targets() -> None:
    """票面点名的几类发动走**同一条** `seat:` 解析：仁德 / 青囊 / 结姻 / 离间 有线；
    制衡没有指定目标 ⇒ `targets` 空（前端只飘名 + 白光，不画线）。"""
    from sgs_web.projection import skill_events_after

    state = Session(seed=1, ai="random", timeout_seconds=None, player_count=2).engine.state
    cases = (
        ("hero.liubei.rende", "仁德", ["seat:1"], [1]),
        ("hero.huatuo.qingnang", "青囊", ["seat:2"], [2]),
        ("hero.sunshangxiang.jieyin", "结姻", ["seat:3"], [3]),
        ("hero.diaochan.lijian", "离间", ["seat:2", "seat:3"], [2, 3]),
        ("hero.sunquan.zhiheng", "制衡", [], []),
    )
    for skill_id, name, choices, targets in cases:
        records = [
            {"kind": "query", "seq": 1, "query": {"actor": 0}},
            {
                "kind": "action",
                "seq": 2,
                "accepted": True,
                "action": {
                    "kind": "ActivateSkill",
                    "answers_seq": 1,
                    "skill_id": skill_id,
                    "choices": choices,
                },
            },
        ]
        events = skill_events_after(records, after=-1, state=state)
        assert [(event["name"], event["targets"]) for event in events] == [(name, targets)], (
            f"{skill_id} 的派生：{events}"
        )


def test_skill_events_take_flow_picked_seats_from_the_engine_target_hints() -> None:
    """逐步问出来的座位（流水线 `PickSeats`）也要成 `skill_events[].targets`。

    用户 2026-12-15 口径「**指定了座位的技能就有线**」：记录流那条 `ActivateSkill` 的
    `choices` 只有一次交齐（预发动清单 / 复合提交）才带 `seat:`，逐步问出来的座位只活在
    引擎的 `Engine.skill_target_hints`（帧外只增缓冲）里 ⇒ 接入层按
    `(skill_id, seat, 序号不早于事件)` 把它并回**同一条**事件（不新增、不重复）。
    """
    from types import SimpleNamespace

    from sgs_web.projection import skill_events_after

    state = Session(seed=1, ai="random", timeout_seconds=None, player_count=2).engine.state
    skill_id = "hero.haozhao.zhengku"
    records = [
        {"kind": "query", "seq": 1, "query": {"actor": 0}},
        {
            "kind": "action",
            "seq": 2,
            "accepted": True,
            "action": {
                "kind": "ActivateSkill",
                "answers_seq": 1,
                "skill_id": skill_id,
                "choices": [],
            },
        },
    ]
    hints = [SimpleNamespace(seq=3, seat=0, skill_id=skill_id, targets=(1,))]
    events = skill_events_after(records, after=-1, state=state, target_hints=hints)
    assert len(events) == 1, f"一条发动只出一条事件（不新增一条）：{events}"
    assert events[0]["targets"] == [1], f"流水线里点选的座位要做目标线的落点：{events[0]}"
    # 缺省（旧录像 / 只读 jsonl 的读取方）⇒ 与改造前逐字同形。
    assert skill_events_after(records, after=-1, state=state)[0]["targets"] == []

    # 一次交齐的提交已有 choices 座位 ⇒ 以 choices 为准（既有行为不变），提示只被消费一次。
    filled = {
        "kind": "action",
        "seq": 2,
        "accepted": True,
        "action": {
            "kind": "ActivateSkill",
            "answers_seq": 1,
            "skill_id": skill_id,
            "choices": ["seat:0"],
        },
    }
    both = skill_events_after(
        records[:1] + [filled], after=-1, state=state, target_hints=hints
    )
    assert len(both) == 1 and both[0]["targets"] == [0], both


# ---------------------------------------------------------------------------
# lei 票 06：**非修饰类**技能的每一次发动都要产 `skill_events`（用户 2026-11-05 口径）
#
# U3-04 起这条通道只派生「已接受、且 `kind == ActivateSkill`」的动作记录——于是两类技能
# 一条都不产：
#   1. **锁定技**（【父荫】）：没有"是否发动"询问，派发环直接跑 handler，记录里没有应答；
#   2. **转化技**（【武圣】/【国色】）：确认被解析成**普通使用**（`_conversion_confirmation`
#      落的是解析后的 `UseCard`），记录里没有技能归属。
# 本票把两类补进**同一条**通道，判据仍读公共事实、仍落在现有 `skill_events` 形状上
# （前端一字不改，未来新技能自动获得特效）：
#
#   A. 记录流：已接受、且**点名了技能**的动作（`ActivateSkill` / `SubstituteJudgeCard`）；
#   B. 引擎的发动缓冲 `Engine.skill_activations`：派发环对**真正跑过**的每个非修饰类技能
#      （锁定技 / 强制段同路径）追加一条；转化技在候选被接受、进入使用链时追加一条。
#
# 修饰器-only 技能没有"发动瞬间"，因此不会被 B 记到（它们从不经过派发环）。
# ---------------------------------------------------------------------------


def _fuyin_engine() -> Engine:
    """诸葛瞻（座位 0）被座位 1 的【杀】指定：**父荫生效**（锁定技，没有激活询问）。

    与 `tests/test_hero_lei.py::test_fuyin_makes_the_first_slash_ineffective` 同一局面：
    走到【杀】结算完就停（不进罪论的结束阶段），记录流里因此**一条 `ActivateSkill`
    都没有**——这正是本条要钉的：特效不能靠激活应答。
    """
    pack = load_content_pack(deck_profile="standard_108")
    slash = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[
            # 手牌 0 张：生效时点（B6）的手牌数比较恒成立（使用者手里至少还有摸牌阶段的牌）。
            SeatSpec(hero="zhugezhan", hp=3, hp_max=3, hand=()),
            SeatSpec(hand=(slash,)),
        ],
        deck=tuple(card_id for card_id in range(60, 108) if card_id != slash),
        turn_seat=1,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)

    class _Attacker:
        def __init__(self) -> None:
            self.played = False

        def respond(self, query):
            kind = str(getattr(query.kind, "value", query.kind))
            if kind == "PLAY_PHASE" and not self.played:
                for action in query.legal_actions:
                    if isinstance(action, UseCard) and action.card.type == "slash":
                        self.played = True
                        return action
            return query.legal_actions[0]

    class _Victim:
        """成为【杀】的目标：自己的出牌阶段直接结束、技能一律不发动、**【闪】窗口放弃**
        （故"没有掉体力"只能是父荫）；其余询问取第一个合法项。

        不发动技能是为了让手牌数保持"不大于使用者"——父荫的触发条件之一。
        """

        def respond(self, query):
            kind = str(getattr(query.kind, "value", query.kind))
            if kind == "PLAY_PHASE":
                return next(
                    action for action in query.legal_actions if isinstance(action, EndPhase)
                )
            if kind in ("SKILL_ACTIVATION", "DODGE"):
                return next(
                    action for action in query.legal_actions if isinstance(action, Pass)
                )
            return query.legal_actions[0]

    attacker = _Attacker()
    victim = _Victim()

    def _slash_resolved(engine: Engine) -> bool:
        return any(
            getattr(record, "kind", None) == "timing"
            and record.timing == Timing.RESOLVE_AFTER_END
            and any(card.type == "slash" for card in record.cards)
            for record in engine.records
        )

    run_queries(engine, [victim, attacker], _slash_resolved)
    assert engine.state.player(0).hp == 3, "父荫生效：这张【杀】对诸葛瞻无效（没掉体力）"
    return engine


def test_skill_events_cover_a_locked_skill_that_never_asks_to_activate() -> None:
    """【父荫】：锁定技（派发环直接跑 handler）也要产一条发动事件。

    记录流里**没有** `ActivateSkill` 应答 ⇒ 这条只能来自引擎的发动缓冲；`seq` 锚在产生它
    的那条记录上（这里是 `USE_AFTER_BECOME_TARGET` 的 `timing` 记录）。
    """
    from sgs_web.projection import skill_events_after

    engine = _fuyin_engine()
    accepted = [
        record.action.kind
        for record in engine.records
        if getattr(record, "kind", None) == "action"
        and getattr(record, "accepted", False)
    ]
    assert "ActivateSkill" not in accepted, (
        f"父荫生效这一路不该有激活应答（否则这条用例证明不了什么）：{accepted}"
    )

    timing_seq = [
        record.seq
        for record in engine.records
        if getattr(record, "kind", None) == "timing"
        and record.timing == Timing.USE_AFTER_BECOME_TARGET
        and record.actor == 0
    ]
    assert len(timing_seq) == 1, "父荫生效的那次派发先落一条 USE_AFTER_BECOME_TARGET 记录"

    events = skill_events_after(
        engine.records,
        after=-1,
        state=engine.state,
        activations=engine.skill_activations,
    )
    fuyin = [event for event in events if event["skill_id"] == "hero.zhugezhan.fuyin"]
    assert len(fuyin) == 1, f"父荫生效必须恰好产一条发动事件：{events}"
    assert fuyin[0] == {
        "seq": timing_seq[0],  # 锚在产生它的那条记录（派发前刚落下的 timing 记录）
        "seat": 0,  # 技能持有者＝这次成为目标的人
        "skill_id": "hero.zhugezhan.fuyin",
        "name": "父荫",  # 中文名仍取接入层展示表
        "targets": [],  # 锁定技没有"指定目标"，只飘名 + 白光
        "hero": "诸葛瞻",  # 技能原主（借来的技能按原主找台词）
    }, fuyin[0]


def test_the_card_tag_effect_event_names_the_skill_instead_of_its_id() -> None:
    """用户 2026-11-07 报障：【定乱】牌的**标签自身效果**发动时，飘/叙的是
    `hero.feng_yujin.dingluan_mark` 这串 id，而不是「定乱」。

    根因：合成定义（`*_mark` 这类不在武将表技能清单里的标签效果）走
    ``_skill_display_name`` 查不到中文名，调用方退回 ``skill_id``。判据走真实产出路径：
    引擎真的跑一次标签效果（把带标记的牌弃进弃牌堆），`skill_events_after` 必须给出
    中文名「定乱」。``jieying_mark`` 同形（劫营），这里只钉本 effort 的这一条。
    """
    from sgs.data import CardTagType
    from sgs.state import CardTag, MoveReason
    from sgs_web.projection import skill_events_after

    pack = load_content_pack(deck_profile="standard_108")
    marked = cards_of_type(pack, "slash")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="feng_yujin", hand=(marked,)), SeatSpec(hand=())],
        deck=tuple(card_id for card_id in range(60, 108) if card_id != marked),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=7)
    engine.add_card_tag(
        marked,
        CardTag(
            tag_type=CardTagType.DINGLUAN,
            owner=0,
            skill_id="hero.feng_yujin.dingluan",
        ),
    )
    after = len(engine.records)
    engine.move_in_frame(
        None,
        engine.state.refs((marked,)),
        to_zone=ZoneRef(Zone.DISCARD),
        reason=MoveReason.DISCARD,
        owner=0,
    )
    events = skill_events_after(
        engine.records,
        after=after,
        state=engine.state,
        activations=engine.skill_activations,
    )
    mark = [
        event
        for event in events
        if event["skill_id"] == "hero.feng_yujin.dingluan_mark"
    ]
    assert len(mark) == 1, f"标签自身效果真的跑了一次才证明得了这条：{events}"
    assert mark[0]["name"] == "定乱", (
        "标签自身效果的中文名要按来源技能取（退回 id 就是实机报障的形状）：" f"{mark[0]}"
    )


def _wusheng_engine(*, submit: str) -> Engine:
    """关羽（座位 0）用【武圣】把一张红【闪】当【杀】对座位 1 使用。

    ``submit`` 选**哪条提交路**（两条路的记录面都只有普通使用，都没有技能归属）：

    - ``"confirm"``：人类 / 界面的路——`ActivateSkill(武圣, picks, choices)` 由服务端
      解析成 `UseCard(虚拟杀, (1,))`；
    - ``"direct"``：回放磁带 / AI 的路——直接提交内部池（`transform_actions`）里的那条。
    """
    pack = load_content_pack(deck_profile="standard_108")
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="guanyu", hp=4, hp_max=4, hand=(dodge,)),
            SeatSpec(hand=()),
        ],
        deck=tuple(card_id for card_id in range(60, 108) if card_id != dodge),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)
    used: dict[str, object] = {}

    class _Guanyu:
        def respond(self, query):
            kind = str(getattr(query.kind, "value", query.kind))
            if kind == "PLAY_PHASE" and "action" not in used:
                if submit == "confirm":
                    used["action"] = ActivateSkill(
                        skill_id="hero.guanyu.wusheng",
                        picks=(dodge,),
                        choices=("seat:1",),
                        answers_seq=query.seq,
                    )
                else:
                    used["action"] = next(
                        action
                        for action in query.transform_actions
                        if action.card.type == "slash" and action.targets == (1,)
                    )
                return used["action"]
            return query.legal_actions[0]

    class _Victim:
        def respond(self, query):
            return query.legal_actions[-1]

    run_queries(
        engine,
        [_Guanyu(), _Victim()],
        lambda e: "action" in used and e.pending is None,
    )
    engine.submitted = used["action"]  # 测试用：保留本次提交，便于断言"走的是哪条路"
    return engine


def test_skill_events_cover_a_conversion_skill_that_becomes_a_plain_use() -> None:
    """转化技（【武圣】）：确认被解析成普通 `UseCard`，记录面没有技能归属 ⇒
    引擎在候选被接受、进入使用链时记一条；两条提交路（界面确认 / 内部池直提）都覆盖。
    """
    from sgs_web.projection import skill_events_after

    for path in ("confirm", "direct"):
        engine = _wusheng_engine(submit=path)
        accepted = [
            record.action
            for record in engine.records
            if getattr(record, "kind", None) == "action"
            and getattr(record, "accepted", False)
        ]
        assert [getattr(action, "kind", None) for action in accepted] == ["UseCard"], (
            f"{path} 这条路的记录面只有普通使用（没有 ActivateSkill）：{accepted}"
        )
        assert accepted[0].card.is_virtual, "落账的是虚拟牌（转化产物）"

        events = skill_events_after(
            engine.records,
            after=-1,
            state=engine.state,
            activations=engine.skill_activations,
        )
        wusheng = [event for event in events if event["skill_id"] == "hero.guanyu.wusheng"]
        assert len(wusheng) == 1, f"{path}：转化技必须恰好产一条发动事件：{events}"
        assert isinstance(wusheng[0]["seq"], int), "seq 与 records 同一套游标"
        assert wusheng[0]["seat"] == 0, wusheng[0]
        assert wusheng[0]["name"] == "武圣", wusheng[0]
        assert wusheng[0]["targets"] == [1], (
            f"{path}：使用牌的目标是公开事实，可以直接画线：{wusheng[0]}"
        )


def test_skill_events_cover_an_accepted_action_that_names_its_skill() -> None:
    """判据是「**已接受的动作点名了技能**」，不按动作种类打表。

    `SubstituteJudgeCard`（【鬼才】/【鬼道】）自带 `skill_id`，但它不是 `ActivateSkill`：
    旧判据把它整类漏掉，与技能名无关。改判没有"指定目标"的口径 ⇒ `targets` 空。
    """
    from sgs_web.projection import skill_events_after

    state = Session(seed=1, ai="random", timeout_seconds=None, player_count=2).engine.state
    records = [
        {"kind": "query", "seq": 1, "query": {"actor": 0}},
        {
            "kind": "action",
            "seq": 2,
            "accepted": True,
            "action": {
                "kind": "SubstituteJudgeCard",
                "answers_seq": 1,
                "skill_id": "hero.simayi.guicai",
            },
        },
    ]
    events = skill_events_after(records, after=-1, state=state)
    assert [(event["skill_id"], event["name"], event["targets"]) for event in events] == [
        ("hero.simayi.guicai", "鬼才", []),
    ], f"改判的动作自带技能归属，应当照样产一条：{events}"


def test_an_unknown_locked_skill_gets_the_effect_without_any_table(monkeypatch) -> None:
    """**通用性**：一条"仓里谁都不认识"的锁定技，只凭声明就自动有特效。

    这条防的是"判据里混进技能白名单"：合成一条 ``locked`` 技能（登记进 ``CATALOG`` +
    授予座位），它挂一个什么都不做的 ``handler``——真实引擎派发环跑它，接入层照样产出
    ``{seat, skill_id, name(=skill_id 回退), targets: []}``。没有任何一处按技能名 / 技能 id
    分支，未来新技能因此自动被覆盖。
    """
    from types import MappingProxyType

    from sgs.skills import CarrierKind, Hook, SkillDef
    from sgs.skills import catalog as catalog_module
    from sgs_web.projection import skill_events_after

    synthetic = "test.lei06.synthetic_locked"

    def _noop(host, frame):  # noqa: ANN001 - 与 handler 协议一致
        return None

    definitions = dict(catalog_module.CATALOG)
    definitions[synthetic] = SkillDef(
        skill_id=synthetic,
        locked=True,
        carrier=CarrierKind.HERO,
        # 强制段默认静默（bug-batch 票 06 / R5-③）⇒ 本用例要观察"锁定技也产 skill_events"
        # 就得显式声明公告；判据（不靠技能白名单）不变。
        hooks=(Hook(Timing.PHASE_DRAW, handler=_noop, announce=True),),
    )
    monkeypatch.setattr(catalog_module, "CATALOG", MappingProxyType(definitions))

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(), SeatSpec()],
        deck=tuple(range(60, 108)),
        turn_seat=0,
        phase=Phase.DRAW,
    )
    state.player(0).granted_skills.append(synthetic)
    engine = Engine.from_state(state, seed=3)
    # 走到"合成技能真的跑过一次"为止（它挂在 PHASE_DRAW 上，两次 _step 内就到）。
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: len(e.skill_activations) > 0,
    )

    events = skill_events_after(
        engine.records,
        after=-1,
        state=engine.state,
        activations=engine.skill_activations,
    )
    ours = [event for event in events if event["skill_id"] == synthetic]
    assert len(ours) == 1, f"合成锁定技必须恰好产一条发动事件（不靠技能白名单）：{events}"
    assert ours[0]["seat"] == 0, ours[0]
    assert ours[0]["name"] == synthetic, "展示表里没有它就退回 skill_id（fail-visible）"
    assert ours[0]["targets"] == [], ours[0]


def test_every_non_modifier_catalog_skill_has_an_activation_channel() -> None:
    """**通用性**：遍历技能定义（``CATALOG``），每条**非修饰类**技能都落在一条
    「产出发动事实」的载体上 —— 未来的新技能因此自动有特效，不靠人记。

    判据只读声明的**载体**（不读技能名）：

    - ``hooks`` / ``seams`` ⇒ 派发环跑它：锁定技 / 觉醒技 / 强制段走引擎的发动缓冲，
      其余走已接受的 ``ActivateSkill``（两条汇进同一个 ``skill_events`` 通道）；
    - ``virtual_type_ids`` ⇒ 转化技（候选被接受时引擎记一条）；
    - ``rejudge_capable`` ⇒ 改判（``SubstituteJudgeCard`` 自带 ``skill_id``）；
    - 在 ``ACTIVATION_PLANS`` 里 ⇒ 出牌阶段的主动技（``ActivateSkill`` 记录）。

    只有 ``modifiers`` 的**纯修饰器**技能没有独立的"发动瞬间"（用户口径允许不画），故
    豁免——它们从不经过派发环，缓冲也不会记到它们。**只有 ``derived_skills`` 的派生源**
    同样豁免（夏侯霸【豹变】，sp1-xiahouba 票 02）：它自己不发动，发包出去的是 B 的实例，
    发动事实由 B 各自的载体产出。**零引擎效果的剧本层遗物**也豁免（孙子兵法，
    script-batch-2 票 02 / ADR-041）：它只在剧本结算时开一个兵法槽，引擎侧没有钩子 /
    修饰器 / 转化 / 改判，也没有"发动瞬间"可言。将来若出现**第六种载体机制**而没接上
    上面四条通道之一，这条会红：那时必须同时补上"它怎么产出发动事实"，否则新技能会静默
    没有特效。
    """
    from sgs.skills import ACTIVATION_PLANS, CATALOG

    channels: dict[str, tuple[str, ...]] = {}
    for skill_id, definition in CATALOG.items():
        carried = tuple(
            name
            for name, present in (
                ("派发环（钩子 / 接缝）", bool(definition.hooks or definition.seams)),
                ("转化技", bool(definition.virtual_type_ids)),
                ("改判", bool(definition.rejudge_capable)),
                ("出牌阶段主动技", skill_id in ACTIVATION_PLANS),
            )
            if present
        )
        channels[skill_id] = carried

    # 剧本层遗物：没有引擎效果（ADR-041 的"兵法槽是规则，不是遗物效果"）。
    script_layer_only = {"relic.sunzi_bingfa"}

    uncovered = {
        skill_id: definition
        for skill_id, definition in CATALOG.items()
        if not channels[skill_id]
        and not definition.modifiers
        and not definition.derived_skills
        and skill_id not in script_layer_only
    }
    assert not uncovered, (
        "这些技能既没有发动载体、也不是纯修饰器 ⇒ 它们的发动**没有**任何公共事实可派生：\n"
        + "\n".join(
            f"  - {skill_id}：hooks={definition.hooks} seams={definition.seams} "
            f"virtual={definition.virtual_type_ids} modifiers={definition.modifiers}"
            for skill_id, definition in uncovered.items()
        )
        + "\n  接上「派发环 / 转化 / 改判 / 主动技」之一，或说明它为什么不算一次发动。"
    )

    # 豁免不是空话：纯修饰器技能确实在目录里（否则上面那条判据覆盖不到豁免的反面）。
    modifier_only = [
        skill_id
        for skill_id, definition in CATALOG.items()
        if not channels[skill_id] and definition.modifiers
    ]
    assert modifier_only, "目录里应当有纯修饰器技能（它们没有发动瞬间，本条豁免的正是它们）"


# ---------------------------------------------------------------------------
# U4-06（spec D13）：`action` 记录按 viewer 放行**人类座位自己的**应答
#
# `ActionRecord` 不带座位：应答者 = 它的 `answers_seq` 指向的那次 `query` 的 actor
# （记录流已下发的公开事实）。契约：
# - viewer 是这条应答的 actor ⇒ 保留 card / choices / picks / targets / skill_id …，
#   `ActivateSkill` 另补接入层展示表的中文名 `skill_name`（与技能飘字同源）；
# - 其余 viewer ⇒ 仍裁成 `{kind, answers_seq}`（不泄露他选了什么）；
# - `viewer=None` ⇒ 全知通道不裁剪（docstring 的既有契约）；没有映射时 fail-closed。
# ---------------------------------------------------------------------------


def test_visible_record_expands_only_the_actors_own_action() -> None:
    """纯函数：同一张 `UseCard` 记录，应答者自己拿全展开，别人只拿两个键。"""
    from sgs.engine import ActionRecord
    from sgs.state import CardRef

    state = Session(seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS).engine.state
    hidden = CardRef(card_id=901, type="slash", name="黑桃杀", suit="spade", rank=7)
    record = ActionRecord(
        seq=10,
        accepted=True,
        action=UseCard(card=hidden, targets=(1,), designations=(0,), answers_seq=9),
    )
    actors = {9: 1}  # 第 9 条询问问的是座位 1 ⇒ 这条应答是座位 1 的

    own = visible_record(record, viewer=1, query_actors=actors)
    assert own["action"]["kind"] == "UseCard"
    assert own["action"]["card"]["card_id"] == 901
    assert own["action"]["card"]["name"] == "黑桃杀"
    assert own["action"]["targets"] == [1]
    assert own["action"]["designations"] == [0]

    other = visible_record(record, viewer=0, query_actors=actors)
    assert other["action"] == {"kind": "UseCard", "answers_seq": 9}, (
        f"别人的应答必须仍被裁成 {{kind, answers_seq}}：{other['action']}"
    )
    assert "黑桃杀" not in json.dumps(other, ensure_ascii=False), (
        f"别人的应答不得泄露他打出的牌：{other}"
    )

    # 没有答案映射（别的调用点 / 无法判定座位）⇒ fail-closed，保持裁剪。
    assert visible_record(record, viewer=1)["action"] == {
        "kind": "UseCard",
        "answers_seq": 9,
    }
    # `viewer=None` = 没有查看者 / 全知：docstring 的契约是不裁剪（内部调用与测试需要原始记录）。
    omniscient = visible_record(record)
    assert omniscient["action"]["card"]["card_id"] == 901
    assert omniscient["action"]["targets"] == [1]


def test_visible_record_names_the_actors_own_activated_skill() -> None:
    """`ActivateSkill` 的 `skill_name` 取自接入层展示表，与 `skill_events_after` 同源。"""
    from sgs.engine import ActionRecord

    state = Session(seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS).engine.state
    record = ActionRecord(
        seq=12,
        accepted=True,
        action=ActivateSkill(
            skill_id="hero.zhouyu.fanjian",
            choices=("seat:0",),
            answers_seq=11,
        ),
    )
    actors = {11: 3}

    own = visible_record(record, viewer=3, query_actors=actors, state=state)
    assert own["action"]["skill_id"] == "hero.zhouyu.fanjian"
    assert own["action"]["choices"] == ["seat:0"]
    assert own["action"]["picks"] == []
    assert own["action"]["skill_name"] == "反间", (
        f"自己的技能发动必须带中文名（不是 skill_id）：{own['action']}"
    )

    other = visible_record(record, viewer=0, query_actors=actors)
    assert other["action"] == {"kind": "ActivateSkill", "answers_seq": 11}
    assert "反间" not in json.dumps(other, ensure_ascii=False)


def _human_fanjian_session() -> Session:
    """人类（座位 0，周瑜）在自己的首个出牌阶段经复合动作发动【反间】。

    首个询问是【英姿】的 `SKILL_ACTIVATION`（人类自己先被问），按超时默认动作让过去，
    直到含 `hero.zhouyu.fanjian` 预发动清单的 `PLAY_PHASE`（与
    :func:`_session_at_the_fanjian_suit_step` 同一个 seed / 将面），故这条应答是**人类自己的**。
    """
    session = Session(
        seed=0,
        player_count=2,
        ai="random",
        human_seat=0,
        heroes=("zhouyu", "guanyu"),
        timeout_seconds=None,
    )
    for _ in range(20):
        pending = session.pending
        assert pending is not None, "还没走到出牌阶段就终局了"
        if (
            pending.kind == QueryKind.PLAY_PHASE
            and "hero.zhouyu.fanjian" in pending.preactivations
        ):
            break
        session.submit_answer(fallback_action(pending))
    else:
        raise AssertionError("没有走到带【反间】预发动入口的出牌阶段")
    session.submit_answer(
        ActivateSkill(
            skill_id="hero.zhouyu.fanjian",
            choices=("seat:1",),
            answers_seq=pending.seq,
        )
    )
    return session


def test_a_real_session_expands_the_human_seats_own_action_and_trims_the_others() -> None:
    """真会话 + 真 `GameRegistry.view`：自己的应答展开、别人的仍只留两个键。"""
    from sgs.engine import record_json
    from sgs_web.serve import GameRegistry

    session = _human_fanjian_session()
    _play_to_end(session)
    body = GameRegistry(runs_dir="/tmp/unused").view(session, after=-1, logs_after=0)

    query_actors = query_actor_map(session.records())
    actions = [
        record for record in session.records() if getattr(record, "kind", None) == "action"
    ]
    own = [r for r in actions if query_actors[r.action.answers_seq] == session.human_seat]
    foreign = [r for r in actions if query_actors[r.action.answers_seq] != session.human_seat]
    assert own, "这一局人类至少应答一次（发动【反间】）"
    assert foreign, "对手也必须应答过，否则「别人的应答被裁掉」没有样本"

    payloads = {
        record["seq"]: record for record in body["records"] if record.get("kind") == "action"
    }
    activation = next(r for r in own if r.action.kind == "ActivateSkill")
    shown = payloads[activation.seq]["action"]
    raw = json.loads(record_json(activation))["action"]
    assert shown["skill_id"] == "hero.zhouyu.fanjian"
    assert shown["choices"] == ["seat:1"]
    assert shown["picks"] == []
    assert shown["skill_name"] == "反间"
    assert {key: shown[key] for key in raw} == raw, (
        f"自己的应答必须整条展开（不是只补 skill_name）：{shown}"
    )

    hidden_keys = {"card", "choices", "picks", "targets", "skill_id", "skill_name"}
    for record in foreign:
        clipped = payloads[record.seq]["action"]
        assert clipped == {
            "kind": record.action.kind,
            "answers_seq": record.action.answers_seq,
        }, f"别人的应答必须仍被裁成 {{kind, answers_seq}}：{clipped}"
        assert not (hidden_keys & set(clipped)), f"别人的应答泄露了具体选择：{clipped}"
        card = getattr(record.action, "card", None)
        if card is not None:
            assert card.name not in json.dumps(payloads[record.seq], ensure_ascii=False), (
                f"别人的手牌牌名漏进了下发体：{payloads[record.seq]}"
            )


# ---------------------------------------------------------------------------
# retro（候选 3）：serve.py --quiet 关访问日志，启动 / 监听契约不变
# ---------------------------------------------------------------------------


def test_the_quiet_flag_reaches_make_server_and_keeps_the_listening_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``main`` 收下 ``--quiet``（及别名）并传给 ``make_server``；启动行一字不变。

    假 server 只补 ``main`` 用到的三样东西（``server_address`` / ``serve_forever`` /
    ``server_close``）：不绑端口、不 serve_forever，故这条用例是毫秒级的。
    """
    from sgs_web import serve

    calls: dict[str, object] = {}

    class _FakeServer:
        server_address = ("127.0.0.1", 54321)

        def serve_forever(self) -> None:
            raise KeyboardInterrupt  # main 自己会吞掉，仍走 finally 收尾

        def server_close(self) -> None:
            calls["closed"] = True

    def fake_make_server(port, runs_dir, host, quiet=False, state_dir=None):  # noqa: ANN001, ANN202
        calls.update(port=port, runs_dir=runs_dir, host=host, quiet=quiet, state_dir=state_dir)
        return _FakeServer()

    monkeypatch.setattr(serve, "make_server", fake_make_server)
    expected_line = (
        "sgs-web listening on http://127.0.0.1:54321/  " f"(runs: {serve.DEFAULT_RUNS_DIR})"
    )

    assert serve.main(["--port", "0", "--quiet"]) == 0
    assert calls["quiet"] is True and calls["closed"] is True
    assert expected_line in capsys.readouterr().out

    # 缺省行为：不带开关 ⇒ quiet=False（访问日志照旧）。
    calls.clear()
    assert serve.main(["--port", "0"]) == 0
    assert calls["quiet"] is False
    assert expected_line in capsys.readouterr().out

    # 别名同一件事。
    calls.clear()
    assert serve.main(["--port", "0", "--no-access-log"]) == 0
    assert calls["quiet"] is True


def test_quiet_suppresses_the_access_log_but_not_the_response(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``make_server(quiet=True)`` 的请求一条日志都不打，HTTP 响应照常。

    真绑定一个 ``127.0.0.1:0``（内核分配）但不 ``serve_forever``：报文仍经真的
    ``_Handler``，与 :func:`_post_with_the_real_handler` 是同一条缝。
    """
    from sgs_web.serve import make_server

    server = make_server(port=0, runs_dir="/tmp/unused", host="127.0.0.1", quiet=True)
    try:
        handler_cls = server.RequestHandlerClass
        assert handler_cls.quiet is True, "quiet 要挂在绑定后的处理器类上"
        response = _raw_response_from_the_real_handler(
            handler_cls, b"GET /api/heroes HTTP/1.1\r\nHost: test\r\n\r\n"
        )
    finally:
        server.server_close()

    status_line = response.split(b"\r\n", 1)[0]
    assert status_line.endswith(b" 200 OK"), status_line
    assert capsys.readouterr().out == "", "quiet 服务不该为这次请求打任何访问日志"


def test_without_quiet_the_access_log_stays_one_line_per_request(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """不传 ``quiet`` ⇒ 默认行为原样：每个请求一行 ``[sgs-web] …``。"""
    from sgs_web.serve import make_server

    server = make_server(port=0, runs_dir="/tmp/unused", host="127.0.0.1")
    try:
        handler_cls = server.RequestHandlerClass
        assert handler_cls.quiet is False
        response = _raw_response_from_the_real_handler(
            handler_cls, b"GET /api/heroes HTTP/1.1\r\nHost: test\r\n\r\n"
        )
    finally:
        server.server_close()

    status_line = response.split(b"\r\n", 1)[0]
    assert status_line.endswith(b" 200 OK"), status_line
    out = capsys.readouterr().out
    assert out.count("[sgs-web]") == 1, f"缺省 = 每请求一行；实际：{out!r}"


def test_the_skill_list_includes_a_cross_seat_granted_skill() -> None:
    """feng-zhangjiao 票 01：【黄天】是**别人（张角）的**技能，但此刻发给我 ⇒ 列进我的技能区。

    投影只在"本次询问真的给了我入口"（``offered`` 与候选同源）时才收别人的实例；
    魏势力座位与张角自己都不该看到它。
    """
    from types import SimpleNamespace

    from support import SeatSpec, build_state, cards_of_type, deck_excluding

    pack = _context_pack()
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="zhangjiao_mobile", identity=Identity.LORD, kingdom=Kingdom.QUN),
            SeatSpec(hero="yuji_mobile", hand=(dodge,), kingdom=Kingdom.QUN),
            SeatSpec(hero="simayi", kingdom=Kingdom.WEI),
            SeatSpec(kingdom=Kingdom.WEI),
        ],
        deck=deck_excluding(pack, dodge),
        rule_config=RuleConfig(player_count=4, starting_hand_size=1),
    )
    engine = Engine.from_state(state, seed=3)

    def at_seat1_play_phase(e) -> bool:
        return (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and e.pending.actor == 1
        )

    from support import run_queries

    run_queries(engine, [_FallThroughPlayer() for _ in range(4)], at_seat1_play_phase)
    assert engine.pending is not None and engine.pending.actor == 1

    session = SimpleNamespace(engine=engine, pending=engine.pending)
    mine = {entry["skill_id"]: entry for entry in build_skills(session, 1)}
    assert "hero.zhangjiao_mobile.huangtian" in mine, (
        "跨座位授予：张角的【黄天】此刻发给座位 1 ⇒ 要出现在座位 1 的技能区"
    )
    assert mine["hero.zhangjiao_mobile.huangtian"]["available"] is True
    assert mine["hero.zhangjiao_mobile.huangtian"]["ui"]["passive"] is False
    assert mine["hero.zhangjiao_mobile.huangtian"]["name"] == "黄天"

    # 别的座位**根本看不到**这条技能：跨座位授予只发给"这一问是问他"的那个座位。
    for other_seat in (0, 2, 3):
        ids = {entry["skill_id"] for entry in build_skills(session, other_seat)}
        if other_seat == 0:
            # 张角自己那一份是他的**本人**技能（不是跨座位授予），照常列出。
            assert "hero.zhangjiao_mobile.huangtian" in ids
            continue
        assert "hero.zhangjiao_mobile.huangtian" not in ids, (
            f"座位 {other_seat} 不该看到别人的技能"
        )


def test_the_skill_list_never_lists_another_seats_instance_twice() -> None:
    """跨座位准入只认**本人实例**：两张【八卦阵】分属两人时，我的清单里 `skill_id` 两两不同。

    报障（bug 6 / R12）：`build_skills` 的跨座位分支只比 `skill_id`——候选里出现
    `equip.eight_diagrams`（来自**我**的防具）时，它也把**别人**那条同 id 装备技列进我的
    技能清单 ⇒ 两个一模一样的「八卦阵」按钮（`test_web.py` 旧覆盖用字典把重复折叠了，所以
    门禁没抓到）。

    修法：跨座位实例只在"这一问问我 **且** 候选里有**我的**实例"时才列（我本人有同 id 实例
    ⇒ 候选已被它解释，别人的同 id 实例不是候选的来源），并按 `(owner, skill_id)` 去重、条目
    带 `owner`。锚来自**真候选生成口**（`legal_actions_for` 的 DODGE 面），不是手拼候选。
    """
    from types import SimpleNamespace

    from sgs.effects import legal_actions_for
    from sgs.state import DodgeContext, DodgeQuery

    pack = _context_pack()
    baguas = cards_of_type(pack, "eight_diagrams")
    assert len(baguas) >= 2, "前提：标准 108 里两张【八卦阵】"
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(equip=(baguas[0],)),
            SeatSpec(equip=(baguas[1],)),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=deck_excluding(pack, *baguas[:2]),
        turn_seat=0,
        rule_config=RuleConfig(player_count=4),
    )
    actions = legal_actions_for(
        state, 0, QueryKind.DODGE, answers_seq=1, payload=DodgeContext()
    )
    assert any(getattr(action, "skill_id", None) == "equip.eight_diagrams" for action in actions), (
        "前提：我是【闪】应答者，候选里真有我那条【八卦阵】"
    )
    query = DodgeQuery(
        seq=1,
        actor=0,
        timing=Timing.RESOLVE_BEFORE_EFFECT,
        prompt="【八卦阵】？",
        legal_actions=actions,
        view=project(state, 0),
    )
    session = SimpleNamespace(engine=Engine.from_state(state, seed=1), pending=query)

    mine = build_skills(session, 0)
    ids = [entry["skill_id"] for entry in mine]
    assert len(ids) == len(set(ids)), f"我的技能清单里 skill_id 必须两两不同：{ids}"
    bagua = [entry for entry in mine if entry["skill_id"] == "equip.eight_diagrams"]
    assert len(bagua) == 1, f"两张【八卦阵】里只该留我这一条：{ids}"
    assert bagua[0]["owner"] == 0, "留下的必须是**我**的实例（别人的同 id 实例不许进来）"
    assert bagua[0]["available"] is True, "候选里有我的实例 ⇒ 可点"
    assert all("owner" in entry for entry in mine), (
        f"清单按 (owner, skill_id) 去重 ⇒ 每条都要带 owner：{ids}"
    )

    # 反过来：座位 1 不是这一问的应答者 ⇒ 只列他自己的实例，也看不到我的那条。
    # （`build_skills` 在生产里只对 `human_seat` 调；这里读座位 1 只为核"跨座位那条不进别人清单"。）
    theirs = build_skills(session, 1)
    their_ids = [entry["skill_id"] for entry in theirs]
    assert len(their_ids) == len(set(their_ids)), their_ids
    their_bagua = [entry for entry in theirs if entry["skill_id"] == "equip.eight_diagrams"]
    assert [entry["owner"] for entry in their_bagua] == [1], (
        f"座位 1 只该看到自己那条【八卦阵】：{their_bagua}"
    )


def test_the_lord_skill_grant_is_listed_but_greyed_without_a_qualifying_card() -> None:
    """主公技授予同势力座位：**恒列**（画灰），可点亮与否仍只读候选。

    用户实机报障（2026-11-02）：【黄天】在发动者手里没有【闪】/【闪电】时整条消失，
    看不出"技能在、只是没牌可交"。
    """
    from types import SimpleNamespace

    from support import SeatSpec, build_state, cards_of_type, deck_excluding

    pack = _context_pack()
    # 座位 1 = 界吕布（群），手里**没有**能交的牌（一张【杀】）；牌堆里也把
    # 【闪】/【闪电】全部剔除——否则摸牌阶段摸到一张就又有了。
    slash = cards_of_type(pack, "slash")[0]
    forbidden = {
        card_id
        for card_id, card in enumerate(pack.deck.cards)
        if card.type in ("dodge", "lightning")
    }
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="zhangjiao_mobile", identity=Identity.LORD, kingdom=Kingdom.QUN),
            SeatSpec(hero="lvbu", hand=(slash,), kingdom=Kingdom.QUN),
            SeatSpec(hero="simayi", kingdom=Kingdom.WEI),
            SeatSpec(kingdom=Kingdom.WEI),
        ],
        deck=tuple(
            card_id
            for card_id in deck_excluding(pack, slash)
            if card_id not in forbidden
        ),
        rule_config=RuleConfig(player_count=4, starting_hand_size=1),
    )
    engine = Engine.from_state(state, seed=3)

    def at_seat1_play_phase(e) -> bool:
        return (
            e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and e.pending.actor == 1
        )

    from support import run_queries

    run_queries(engine, [_FallThroughPlayer() for _ in range(4)], at_seat1_play_phase)
    session = SimpleNamespace(engine=engine, pending=engine.pending)
    mine = {entry["skill_id"]: entry for entry in build_skills(session, 1)}
    entry = mine.get("hero.zhangjiao_mobile.huangtian")
    assert entry is not None, "同势力座位**恒列**主公技授予（否则看不出技能存在）"
    assert entry["available"] is False, "没有可交的牌 ⇒ 画灰（可用性仍只读候选）"
    assert entry["name"] == "黄天"

    # 魏势力座位不是授予对象 ⇒ 一条也不列。
    wei = {entry["skill_id"] for entry in build_skills(session, 2)}
    assert "hero.zhangjiao_mobile.huangtian" not in wei


# ---------------------------------------------------------------------------
# 武将牌展示载荷（票 07 / 票 02 §4.2 B4）：武将块 + 选项行 + n-of-m，服务端派生、全场可见
# ---------------------------------------------------------------------------

HERO_CARD_SKILL = "hero.jie_guanyu.wusheng"
# 选项 2 的真实选项 id（= src/sgs/skills/start.py:TIANCHENG_MAX_HP）
HERO_CARD_OPTION = "tiancheng:max_hp"
HERO_CARD_OPTION_TEXT = "增加 1 点体力上限，回复 1 点体力，摸 2 张牌"


def _shown_hero_card_session(*, hero_card=None, options=(HERO_CARD_SKILL, HERO_CARD_OPTION)):
    """构造会话并把挂起**换成**一次"展示武将牌"的选项询问（走真的 ``ask_option``）。"""
    from sgs.state import HeroCardRef  # noqa: PLC0415 - 只在票 07 用例里用

    session = Session(
        seed=20261107,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        human_seat=1,
        hero_pool=None,
    )
    card = (
        HeroCardRef(hero_id="jie_guanyu", index=2, total=3)
        if hero_card is None
        else hero_card
    )
    session.engine.ask_option(
        Frame(kind=FrameKind.SKILL, data={}),
        0,
        Timing.PHASE_PLAY_IDLE,
        skill_id="hero.wuming.tiancheng",
        options=options,
        disabled=(HERO_CARD_SKILL,) if HERO_CARD_SKILL in options else (),
        hero_card=card,
        option_texts={HERO_CARD_OPTION: HERO_CARD_OPTION_TEXT},
    )
    assert session.pending is not None
    return session


def test_the_pending_payload_carries_the_hero_card_and_every_option_row() -> None:
    """U1 的载荷契约（B4）：势力 / 名称 / 体力上限、n-of-m、技能描述全文、置灰标记。"""
    session = _shown_hero_card_session()

    payload = pending_payload(session)

    hero = payload["hero_card"]
    assert hero["hero_id"] == "jie_guanyu"
    assert (hero["index"], hero["total"]) == (2, 3), "第 k/m 张"
    assert hero["name"] == "界关羽", "名称从武将表派生（引擎只给 id）"
    assert hero["kingdom"] == "shu" and hero["kingdom_label"] == "蜀"
    assert hero["hp_max"] == 4

    rows = payload["option_details"]
    assert [row["choice"] for row in rows] == [HERO_CARD_SKILL, HERO_CARD_OPTION], (
        "置灰项保留原位（选项行与 query.options 同序）"
    )
    skill_row = rows[0]
    assert skill_row["skill_id"] == HERO_CARD_SKILL
    assert skill_row["text"] == "武圣", "技能名 = 数据表 HeroSkill.name"
    assert skill_row["description"] == SKILL_DESCRIPTIONS[HERO_CARD_SKILL], (
        "描述 = descriptions.json 原文，不截断"
    )
    assert len(skill_row["description"]) > 20
    assert skill_row["disabled"] is True

    option_row = rows[1]
    assert option_row["skill_id"] is None, "技能自己的效果行不是技能行"
    assert option_row["text"] == HERO_CARD_OPTION_TEXT, "选项文本由引擎给（含具体 X）"
    assert option_row["description"] is None, "非技能行没有技能描述"
    assert option_row["disabled"] is False

    assert [action["choice"] for action in payload["legal_actions"]] == [HERO_CARD_OPTION], (
        "置灰项不在候选里（可提交的只有效果行）"
    )


def test_the_hero_card_payload_is_public_to_a_viewer_who_is_not_the_actor() -> None:
    """全场可见（第二轮 R6）：查看者不是应答者时，武将牌与选项行**照样**下发。"""
    session = _shown_hero_card_session()
    assert session.pending is not None and session.pending.actor == 0
    assert session.human_seat == 1, "查看者 ≠ 询问者"

    payload = pending_payload(session)

    assert payload["hero_card"]["name"] == "界关羽"
    assert [row["text"] for row in payload["option_details"]] == [
        "武圣",
        HERO_CARD_OPTION_TEXT,
    ]


def test_the_hero_card_payload_also_lands_on_the_bare_409_path() -> None:
    """409 里附带的裸 ``Query`` 拿不到会话，但武将牌是数据面的公开事实 —— 照样派生。"""
    session = _shown_hero_card_session()
    query = session.pending
    assert query is not None

    payload = pending_payload(query, human_seat=1)

    assert payload["hero_card"]["name"] == "界关羽"
    assert payload["hero_card"]["hp_max"] == 4
    assert payload["option_details"][0]["description"] == SKILL_DESCRIPTIONS[HERO_CARD_SKILL]


def test_a_show_without_a_hero_card_keeps_the_n_of_m_and_the_effect_row() -> None:
    """池子抽空的那一次：没有武将牌，但 n-of-m 与效果行照旧（分母恒为 3）。"""
    from sgs.state import HeroCardRef  # noqa: PLC0415 - 只在票 07 用例里用

    session = _shown_hero_card_session(
        hero_card=HeroCardRef(hero_id=None, index=3, total=3),
        options=(HERO_CARD_OPTION,),
    )

    payload = pending_payload(session)

    assert payload["hero_card"] == {
        "hero_id": None,
        "index": 3,
        "total": 3,
        "name": None,
        "kingdom": None,
        "kingdom_label": None,
        "hp_max": None,
    }, "没有武将牌时仍给 n-of-m，武将块字段为 None（界面只画效果行）"
    assert payload["option_details"] == [
        {
            "choice": HERO_CARD_OPTION,
            "text": HERO_CARD_OPTION_TEXT,
            "description": None,
            "skill_id": None,
            "disabled": False,
        }
    ]


# ---------------------------------------------------------------------------
# wuming 票 01：**真引擎**发出的【天成】展示询问——标题 / 提示文案 / 武将块都落在真数据上
# ---------------------------------------------------------------------------


def _tiancheng_reveal_engine():
    """跑完开局发牌，停在【天成】的**第一次展示**询问上（池子钉成「关羽」）。

    mo-guanyu 票 01：魔·关羽进池（真名「关羽」第五版）后，旧种子 7 的展示面变成「锋·关羽」
    ⇒ 按同一条判据从 1 起重扫、只换失效的那一颗 = **5**（展示「关羽」，序号 1 / 3）。
    """
    engine = Engine.new_game(
        seed=5,
        rule_config=RuleConfig(player_count=2),
        pack=load_content_pack(deck_profile="standard_108"),
        pinned_hero="wuming",
        pinned_seat=0,
        hero_pool=(),
    )
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        if hero is not None and hero.true_name != "关羽":
            engine.note_drawn_true_name(hero.true_name)
    assert engine.grant_skill(0, "hero.guanyu.wusheng") is True
    assert engine.grant_skill(0, "hero.jie_guanyu.wusheng") is True
    engine._step()  # L0：派发点把第一次展示问出去
    assert engine.pending is not None
    return engine


def test_a_real_tiancheng_reveal_names_the_skill_and_carries_the_card_face() -> None:
    """票 08 的实机验收只能用合成载荷（当时没有真实调用者）；本票把技能写进数据面之后，
    `query_context` 的技能名与 `SkillDef.requirement` 才第一次在**真询问**上解析出来。

    这条同时钉住界面取材的三处来源：标题 = 技能名（不再是「选择」）、提示条 = 牌面原文逐字、
    正文段 = 服务端派生的武将块 + 带描述的选项行（含置灰行）。
    """
    from sgs.skills import TIANCHENG, TIANCHENG_REQUIREMENT

    engine = _tiancheng_reveal_engine()
    query = engine.pending

    context = query_context(engine, query)
    assert context is not None, "真询问必须给得出询问上下文（否则界面退回中性文案）"
    assert context["name"] == "天成", "技能名从数据表解析（短 id → 中文名）"
    assert context["requirement"] == TIANCHENG_REQUIREMENT, "提示条 = 牌面原文逐字"

    payload = pending_payload(query, human_seat=0)
    card = payload["hero_card"]
    assert card["name"] in {"关羽", "界关羽"} and (card["index"], card["total"]) == (1, 3)
    rows = payload["option_details"]
    assert rows[-1]["text"] == "增加 1 点体力上限，回复 1 点体力，摸 1 张牌"
    wusheng = [row for row in rows if str(row["skill_id"] or "").endswith(".wusheng")]
    assert len(wusheng) == 1 and wusheng[0]["disabled"] is True
    assert wusheng[0]["description"] == SKILL_DESCRIPTIONS[wusheng[0]["choice"]]
    assert str(query.skill_id).startswith(TIANCHENG)


# ---------------------------------------------------------------------------
# vital-fx 票 01：失去体力的事实源（引擎缓冲 → 投影 → 视图 → 前端 state）
#
# 「失去体力」与「受到伤害」在记录面同形（都落 `FrameKind.LIFE_DECREASE` / `hp_change`），
# 唯一判据是帧私有的 `LIFE_DECREASE_DAMAGE_KEY`；而那个键**不进记录流**。于是这一票照
# `damage_events` 的姿态加一条**只增缓冲** `Engine.life_loss_events`：只 `append`，不写
# 状态、不发记录、不取随机数 ⇒ 47 条金录像逐字节不变。
#
# 取数路径（`CODING_STANDARDS.md` §6）：【苦肉】走**真实会话**（点将黄盖 + 真出牌阶段
# 询问），伤害对照走**真实【杀】使用链**；护甲全吸收与多座位各掉血走人为局面（与引擎在
# 伤害链里压的帧逐字同形，先例见 `tests/test_damage_events.py`）。
# ---------------------------------------------------------------------------

KUROU = "hero.huanggai.kurou"
LIFE_LOSS_PACK = load_content_pack(deck_profile="standard_108")


def _life_after_count(engine: Engine) -> int:
    """记录流里 `LIFE_DECREASE_AFTER` 的条数（按帧数数，不按"发过没有"）。"""
    return sum(
        1
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.LIFE_DECREASE_AFTER
    )


def _life_decrease_frame(*, target: int, amount: int) -> dict:
    """与引擎在【苦肉】/【反间】一类"失去体力"里压的子帧逐字同形：**没有伤害键**。"""
    return {"target": target, "source": None, "amount": amount}


def _life_loss_engine(*, amount: int = 2, target: int = 1, hp=(4, 5)) -> Engine:
    """人为局面：压一条**没有** `LIFE_DECREASE_DAMAGE_KEY` 的帧（= 真正的失去体力）。"""
    specs = [SeatSpec(hp=hp[index], hp_max=5) for index in range(len(hp))]
    state = build_state(pack=LIFE_LOSS_PACK, seats=specs, deck=deck_excluding(LIFE_LOSS_PACK))
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.LIFE_DECREASE,
        _life_decrease_frame(target=target, amount=amount),
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    return run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: _life_after_count(e) >= 1,
    )


def _kurou_session() -> Session:
    """真会话：点将黄盖，停在第一问（出牌阶段）上——还没发动【苦肉】。"""
    session = Session(
        seed=11,
        ai="random",
        timeout_seconds=None,
        player_count=2,
        my_hero="huanggai",
    )
    query = session.pending
    assert query is not None, "开局第一问应当挂在人类座位上"
    return session


def _submit_kurou(session: Session) -> None:
    query = session.pending
    assert query is not None
    action = next(
        (
            candidate
            for candidate in query.legal_actions
            if isinstance(candidate, ActivateSkill) and candidate.skill_id == KUROU
        ),
        None,
    )
    assert action is not None, "点将黄盖的第一问就是出牌阶段：候选里必须有【苦肉】"
    session.submit_answer(action)


def test_kurou_through_a_real_session_records_exactly_one_life_loss_fact() -> None:
    """【苦肉】失去 1 点体力 ⇒ `engine.life_loss_events` 恰好 1 条、`amount == 1`。

    走**真实会话**（真发牌 / 真出牌阶段询问 / 真结算）：这条缓冲的唯一写入口就是
    「失去体力」帧的结算，没有另一条产品路径能伪造它。
    """
    from sgs.engine.game import LifeLossEvent

    session = _kurou_session()
    assert session.engine.life_loss_events == (), "开局还没有任何失去体力事实"

    _submit_kurou(session)

    events = session.engine.life_loss_events
    assert len(events) == 1, f"一次【苦肉】= 一次失去体力（不逐点、不重复）：{events}"
    event = events[0]
    assert isinstance(event, LifeLossEvent)
    assert (event.seat, event.amount) == (0, 1), "座位是发动者、数量是这次真的掉的血"
    assert session.engine.state.player(0).hp == 3, "规则面照常结算（缓冲不替代任何判据）"
    seqs = {
        record.seq
        for record in session.engine.records
        if getattr(record, "seq", None) is not None
    }
    assert event.seq in seqs, "锚点必须是本批里真实存在的一条记录（前端按记录序号释放）"
    assert all(
        record.kind != "life_loss_event" for record in session.engine.records
    ), "失去体力事实不进记录流（进了就会改 47 条金录像的字节）"


def test_a_real_slash_hit_records_no_life_loss_fact() -> None:
    """【杀】命中掉 1 点 ⇒ **0 条**：挨打是伤害，不是失去体力（判据只有那个帧私有键）。"""
    slash = cards_of_type(LIFE_LOSS_PACK, "slash")[0]
    state = build_state(
        pack=LIFE_LOSS_PACK,
        seats=[SeatSpec(hand=(slash,)), SeatSpec(hp=4)],
        deck=deck_excluding(LIFE_LOSS_PACK, slash),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=11)
    engine.start_use(state.card(slash), source=0, targets=(1,))

    run_queries(engine, [PassPlayer(), PassPlayer()], lambda e: ran_timing(e, Timing.DAMAGE_END))

    assert engine.state.player(1).hp == 3, "伤害照常结算"
    assert engine.damage_events, "对照组：伤害事实照样记一条"
    assert engine.life_loss_events == (), "受到伤害 ≠ 失去体力：一条都不记"


def test_a_fully_absorbed_hit_records_no_life_loss_fact() -> None:
    """护甲全吸收的伤害 ⇒ **0 条**（伤害链那帧 `hp_loss == 0`，一条 `hp_change` 都没有）。"""
    specs = [SeatSpec(hp=4, hp_max=4), SeatSpec(hp=3, hp_max=4)]
    state = build_state(pack=LIFE_LOSS_PACK, seats=specs, deck=deck_excluding(LIFE_LOSS_PACK))
    state.players[1].armor = 2
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": None,
            "nature": None,
            "chain": False,
            "amount": 2,
        },
        timing=Timing.DAMAGE_DEAL,
    )

    run_queries(engine, [PassPlayer(), PassPlayer()], lambda e: ran_timing(e, Timing.DAMAGE_END))

    assert engine.state.player(1).armor == 0 and engine.state.player(1).hp == 3, "全被护甲吸收"
    assert engine.damage_events, "全吸收也是一次伤害事件"
    assert engine.life_loss_events == (), "护甲吸收的那一帧 `hp_loss == 0` ⇒ 不是失去体力"


def test_each_seat_losing_hp_gets_its_own_fact() -> None:
    """多目标 / 连环传导：每掉一次体力各 1 条，不按"一批一条"吞掉。

    两条帧都**没有**伤害键（真正的失去体力），一起结算时各自留下自己的座位与数量。
    """
    specs = [SeatSpec(hp=4, hp_max=5), SeatSpec(hp=4, hp_max=5)]
    state = build_state(pack=LIFE_LOSS_PACK, seats=specs, deck=deck_excluding(LIFE_LOSS_PACK))
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.LIFE_DECREASE,
        _life_decrease_frame(target=1, amount=1),
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    engine.push_frame(
        FrameKind.LIFE_DECREASE,
        _life_decrease_frame(target=0, amount=2),
        timing=Timing.LIFE_DECREASE_BEFORE,
    )

    run_queries(engine, [PassPlayer(), PassPlayer()], lambda e: _life_after_count(e) >= 2)

    events = engine.life_loss_events
    assert sorted((event.seat, event.amount) for event in events) == [(0, 2), (1, 1)], (
        f"两次失去体力（两个座位、两个数量）必须各留一条事实：{events}"
    )
    assert (engine.state.player(0).hp, engine.state.player(1).hp) == (2, 3)


def test_a_single_life_loss_frame_with_amount_two_records_the_real_loss() -> None:
    """数量取 `before - after`（不是帧上的 `amount`）：这一次真的掉了 2 点。"""
    engine = _life_loss_engine(amount=2, target=1, hp=(4, 5))

    assert len(engine.life_loss_events) == 1
    assert engine.life_loss_events[0].amount == 2
    assert engine.state.player(1).hp == 3


def test_the_session_view_carries_life_loss_events_by_the_record_cursor() -> None:
    """视图：`GET /api/sessions/<id>?after=0` 带 `life_loss_events`；`after` 推过锚点后为空。

    本票只做**事件源**：字段与 `damage_events` 并列、用同一个 `after` 游标，前端只把它落进
    `state.lifeLossEvents`（排播 / 画面是票 02 / 03）。
    """
    from sgs_web.serve import GameRegistry

    session = _kurou_session()
    _submit_kurou(session)
    anchor = session.engine.life_loss_events[0].seq
    registry = GameRegistry(runs_dir="/tmp/unused")

    first = registry.view(session, after=0, logs_after=0)
    assert "life_loss_events" in first, "视图必须与 damage_events 并列下发这一路"
    assert first["life_loss_events"] == [{"seq": anchor, "seat": 0, "amount": 1}], (
        f"条目形状 = 引擎缓冲原样（{{seq, seat, amount}}）：{first['life_loss_events']}"
    )

    pushed = registry.view(session, after=anchor, logs_after=0)
    assert pushed["life_loss_events"] == [], "同一个 `after` 游标：推过锚点后不再重复下发"


def _life_loss_fact(*, seq: int, seat: int, amount: int):
    """一条**合成**的失去体力事实（投影层是纯函数：坏数据 / 排序只能用合成条目钉）。"""
    from sgs.engine.game import LifeLossEvent

    return LifeLossEvent(seq=seq, seat=seat, amount=amount)


def test_the_life_loss_projection_follows_the_same_record_cursor_as_damage() -> None:
    """投影：`seq > after` 才下发；游标推过锚点 ⇒ 空（不重复下发）。

    与 :func:`sgs_web.projection.damage_events_after` 逐条同构（同一批断言换名字）。
    """
    from sgs_web.projection import life_loss_events_after

    engine = _life_loss_engine(amount=2, target=1, hp=(4, 5))
    anchor = engine.life_loss_events[0].seq

    batch = life_loss_events_after(
        engine.records,
        after=-1,
        state=engine.state,
        events=engine.life_loss_events,
    )
    assert batch == [{"seq": anchor, "seat": 1, "amount": 2}], (
        f"条目形状只有 {{seq, seat, amount}}（失去体力没有来源 / 属性）：{batch}"
    )
    assert life_loss_events_after(
        engine.records, after=anchor, state=engine.state, events=engine.life_loss_events
    ) == [], "游标推过锚点 ⇒ 一条都不重复下发"


def test_the_life_loss_projection_uses_the_records_only_as_the_batch_upper_bound() -> None:
    """`records` 只定**这批的上界**：锚点记录还没进这批 ⇒ 留到下一次轮询（`seq > after` 照成立）。"""
    from sgs_web.projection import life_loss_events_after

    engine = _life_loss_engine(amount=1, target=1, hp=(4, 5))
    anchor = engine.life_loss_events[0].seq

    later = life_loss_events_after(
        [{"seq": anchor - 1}],
        after=-1,
        state=engine.state,
        events=engine.life_loss_events,
    )
    assert later == [], "锚点记录不在这一批 ⇒ 不下发（超出上界的留到下一次）"
    arrived = life_loss_events_after(
        [{"seq": anchor}],
        after=-1,
        state=engine.state,
        events=engine.life_loss_events,
    )
    assert [entry["seq"] for entry in arrived] == [anchor], "锚点一进这批就下发"


def test_the_life_loss_projection_only_clamps_seats_and_never_filters_by_viewpoint() -> None:
    """`state` 只用来**夹座位**；**不按视角过滤**——体力是公开事实（血条本来就公开）。"""
    from sgs_web.projection import life_loss_events_after

    engine = _life_loss_engine(amount=1, target=1, hp=(4, 5))
    anchor = engine.life_loss_events[0].seq
    seat_count = len(engine.state.players)

    out_of_range = life_loss_events_after(
        engine.records,
        after=-1,
        state=engine.state,
        events=[_life_loss_fact(seq=anchor, seat=seat_count, amount=1)],
    )
    assert out_of_range == [], "越界的座位是坏数据：宁可不下发也不让前端去量不存在的武将牌"

    other_seat = life_loss_events_after(
        engine.records,
        after=-1,
        state=engine.state,
        events=[_life_loss_fact(seq=anchor, seat=1, amount=1)],
    )
    assert [entry["seat"] for entry in other_seat] == [1], (
        "对手（非查看者）失去体力照常下发：投影不按视角过滤"
    )


def test_the_life_loss_projection_is_empty_for_static_journals() -> None:
    """只喂静态 jsonl 录像的读取方（不重跑引擎）只少这一路：`events` 缺省 ⇒ 空表，不抛错。"""
    from sgs_web.projection import life_loss_events_after

    engine = _life_loss_engine(amount=1, target=1, hp=(4, 5))

    assert life_loss_events_after(engine.records, after=-1, state=engine.state) == []


def test_the_life_loss_projection_sorts_the_batch_by_record_seq() -> None:
    """同一批多条按记录序号排（前端"逐条播、相邻错开"依赖这个次序）。"""
    from sgs_web.projection import life_loss_events_after

    engine = _life_loss_engine(amount=1, target=1, hp=(4, 5))
    anchor = engine.life_loss_events[0].seq

    batch = life_loss_events_after(
        [{"seq": anchor}],
        after=-1,
        state=engine.state,
        events=[
            _life_loss_fact(seq=anchor, seat=1, amount=1),
            _life_loss_fact(seq=1, seat=0, amount=2),
        ],
    )
    assert [entry["seq"] for entry in batch] == [1, anchor]


def test_the_appearance_kind_is_a_closed_set_with_one_builder_per_member() -> None:
    """外观组件的**种类**是闭集（票 05）：每个成员都必须有投影的数据构造器。

    加一个成员要同票落齐三件事（投影构造器 / 前端 kind 分派 / 票面与 `06` 的登记）；这条
    只钉机器能判的那一半——``set(AppearanceKind) == APPEARANCE_BUILDERS.keys()``，漏登
    新成员、或登记一个不存在的 kind，都即时变红。

    本轮闭集只有 ``AVATAR``（化身）：博图 / 渐营的「花色小窗」按用户 2026-11-13 的话
    **本轮不做、以后再说**，故这里写死成员集合，加第二个 kind 必须同时改这条断言（有意的
    摩擦：那意味着三处都要动）。
    """
    from sgs.skills import AppearanceKind
    from sgs_web.projection import APPEARANCE_BUILDERS

    assert {kind.value for kind in AppearanceKind} == {"avatar"}, (
        "本轮只落化身一个 kind（用户 2026-11-13：博图 / 渐营的花色小窗以后再说）"
    )
    assert set(APPEARANCE_BUILDERS) == set(AppearanceKind), (
        "每个外观组件种类都必须有投影构造器（漏登 = 界面上没有数据面）"
    )
    assert callable(APPEARANCE_BUILDERS[AppearanceKind.AVATAR])


def test_the_badge_kind_is_a_closed_set_with_one_provider_per_declarer() -> None:
    """小窗口类标签的**种类**是闭集（skill-display 票 01）：每条**声明**都必须有登记。

    与外观组件那条同一姿态，判据换个方向：``APPEARANCE_BUILDERS`` 按 kind 索引，故核
    "每个 kind 一条构造器"；标签登记表按 **skill id** 索引（与 ``catalog.ACTIVATION_PLANS``
    同姿态：注册表按 skill id 索引允许，派发逻辑里不许出现技能 id 名单），故核
    ``set(BADGE_PROVIDERS)`` **恰好等于**所有 ``SkillDef.badge is not None`` 的 skill id：
    **漏登**（声明了却不画）与**幽灵登记**（画一条没人声明的）都即时变红。

    本轮闭集只有 ``WINDOW``（座位常驻标签）；加成员必须同票交齐三件事（数据构造器 /
    前端对 ``parts`` 的消费若需要 / 票面与 `06` 的登记），故这里写死成员集合——加第二个
    kind 必须同时改这条断言（有意的摩擦）。**声明者名单**不写死：本票之后 03–09 票会各自
    再加声明，而"声明 ⇔ 登记"的等式对每一次新增都同样有效。

    本票只声明【裸衣】的两条定义（``hero.xuchu.luoyi`` / ``hero.jie_xuchu.luoyi``），两条
    登记指向同一个构造器、都是 ``SELF`` 档。
    """
    from sgs.skills import CATALOG, BadgeKind, BadgeScope
    from sgs_web.projection import BADGE_PROVIDERS

    assert {kind.value for kind in BadgeKind} == {"window", "zhengsu"}, (
        "本轮只落座位常驻标签一个 kind（弹窗类仍走 AppearanceKind）"
    )
    declared = {
        skill_id
        for skill_id, definition in CATALOG.items()
        if definition.badge is not None
    }
    assert set(BADGE_PROVIDERS) == declared, (
        "每条声明了 badge 的技能都必须有登记（漏登 = 标签永远不出现；"
        f"幽灵登记 = 画一条没人声明的东西）：多 {sorted(set(BADGE_PROVIDERS) - declared)}、"
        f"少 {sorted(declared - set(BADGE_PROVIDERS))}"
    )
    for specs in BADGE_PROVIDERS.values():
        assert specs, "每条声明至少一条标签 spec"
        for scope, builder in specs:
            assert isinstance(scope, BadgeScope), (
                "登记表的值是**一组** (落座位档, 构造器) 二元组（一条技能可以画多条）"
            )
            assert callable(builder)


# ---------------------------------------------------------------------------
# feng-guanyu 票 07：锋·关羽【义云】的两条座位标签（记录花色 / 被丙失效的目标）
# ---------------------------------------------------------------------------


def _guanyu_badge_state():
    """一个只有关羽 + 甄姬的人为局面（``hero_tags`` 的读取只依赖状态）。"""
    from types import SimpleNamespace

    from sgs.data import load_content_pack as _load

    pack = _load(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hero="feng_guanyu"), SeatSpec(hp=4, hero="zhenji")],
        deck=tuple(range(40, 50)),
    )
    engine = Engine.from_state(state, seed=1)
    session = SimpleNamespace(engine=engine, human_seat=1, pack=pack)
    return session, state


def _record_suits(state, seat: int, suits: tuple[str, ...]) -> None:
    """把义云的记录位段直接写进技能实例状态（写点的行为面住 ``test_hero_feng_guanyu``）。"""
    from sgs.skills import instance_key, resolve_instances

    yiyun = "hero.feng_guanyu.yiyun"
    instance = next(
        item
        for item in resolve_instances(state, include_suppressed=True)
        if item.skill_id == yiyun and item.owner == seat
    )
    flags = int(state.skill_state.get(instance_key(instance), 0))
    for index, suit in enumerate(("heart", "diamond", "spade", "club")):
        if suit in suits:
            flags |= 1 << (44 + index)
    state.skill_state[instance_key(instance)] = flags


def test_yiyun_badge_shows_recorded_suits_with_tones() -> None:
    """记录的花色逐段上色；``parts`` 拼接 == ``label``；空记录不画（fail-closed）。"""
    session, state = _guanyu_badge_state()

    assert visible_snapshot(session)["players"][0]["hero_tags"] == [], (
        "空记录不画（用户 2026-11-20 裁）"
    )

    _record_suits(state, 0, ("heart", "spade"))
    tags = visible_snapshot(session)["players"][0]["hero_tags"]
    assert tags == [
        {
            "tag": "yiyun",
            "label": "义云 ♥♠",
            "parts": [
                {"text": "义云 "},
                {"text": "♥", "tone": "red"},
                {"text": "♠", "tone": "black"},
            ],
        }
    ], "记录 = 集合（规范花色序），符号 / 红黑取 SUIT_LABELS"
    assert "".join(part["text"] for part in tags[0]["parts"]) == tags[0]["label"]
    assert visible_snapshot(session)["players"][1]["hero_tags"] == [], (
        "SELF 档只画在关羽自己的座位"
    )

    # 失去义云 ⇒ 实例闸把它摘掉（记录位仍在，但标签派生式消失）。
    state.player(0).lost_skills.append("hero.feng_guanyu.yiyun")
    assert visible_snapshot(session)["players"][0]["hero_tags"] == []


def test_yiyun_suppression_badge_lands_on_the_target() -> None:
    """被【丙】失效的目标座位画「义云」；解除后下一次投影自然消失。"""
    from sgs.state import SkillSuppression, SkillSuppressionScope

    session, state = _guanyu_badge_state()

    state.player(1).suppressed_skills.append(
        SkillSuppression(
            skill_id="hero.feng_guanyu.yiyun",
            scope=SkillSuppressionScope.UNTIL_BLACK_DISCARD,
        )
    )
    tags = visible_snapshot(session)["players"][1]["hero_tags"]
    assert tags == [{"tag": "yiyun_suppress", "label": "义云"}], (
        "ANY_SEAT 档：判据 = 失效记录里精确匹配义云的 id"
    )
    assert visible_snapshot(session)["players"][0]["hero_tags"] == [], (
        "关羽自己座位不因这条多画"
    )

    # 别的技能的失效记录不点亮它（不按 ALL_NON_LOCKED 扫）。
    state.player(1).suppressed_skills.clear()
    state.player(1).suppressed_skills.append(
        SkillSuppression(skill_id="hero.jie_guanyu.yijue")
    )
    assert visible_snapshot(session)["players"][1]["hero_tags"] == []
    state.player(1).suppressed_skills.clear()


def test_the_tiantao_option_labels_are_chinese_on_both_sides() -> None:
    """【天涛】三区选项的**按钮文案**：前端 `OPTION_LABELS` 与引擎 `TIANTAO_OPTION_TEXTS` 同文。

    三项是"手牌区 / 装备区 / 判定区"（用户注意 ②：三项**恒可选**，自己的区空着也照样能选）。
    与【义云】/【义汉】那一条同一条纪律：中文只住 `options.js:OPTION_LABELS`，而**引擎侧
    也要给一份**（服务端 `ask_option(..., option_texts=)` 下发到载荷里），两份必须逐字一致。
    """
    from sgs.skills import hero_yan as shen

    source = (
        REPO_ROOT / "tools" / "sgs_web" / "static" / "options.js"
    ).read_text(encoding="utf-8")
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))

    assert set(shen.TIANTAO_OPTION_TEXTS) == {
        shen.TIANTAO_HAND,
        shen.TIANTAO_EQUIP,
        shen.TIANTAO_JUDGE,
    }, "文案表 = 三个选项的闭集"
    for option, text in shen.TIANTAO_OPTION_TEXTS.items():
        assert option in labels, f"前端 OPTION_LABELS 缺 {option}（按钮会回落成 id 原文）"
        assert labels[option] == text, "前端与引擎的三区文案必须逐字一致"
        assert re.search(r"[\u4e00-\u9fff]", text), "按钮上应是中文"


def test_the_feng_guanyu_option_labels_are_chinese_on_both_sides() -> None:
    """【义云】/【心汉】四个选项的**按钮文案**：前端 `OPTION_LABELS` 与引擎同文。

    用户 2026-11-20 实机点名「把义云甲乙丙丁四个选项都改为中文的」——此前按钮上显示的是
    选项 id 原文（`options.js:optionText` 的 fallback = `choice` 本身，即 `yiyun:draw_two`）。

    本仓的既有纪律是"中文只住 `options.js:OPTION_LABELS`"，故引擎侧的 `option_texts`
    再全也不够：**两份必须都在、且逐字一致**。这里把前端那一份读出来与
    `hero_guanyu.OPTION_TEXTS` 逐条对齐（改一边漏另一边 ⇒ 红），并顺手钉住"按钮上不是 id"。
    """
    from sgs.skills import hero_guanyu as feng

    source = (
        REPO_ROOT / "tools" / "sgs_web" / "static" / "options.js"
    ).read_text(encoding="utf-8")
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))

    assert set(feng.OPTION_TEXTS) == set(feng.ALL_OPTIONS), "文案表 = 四个选项的闭集"
    for option, text in feng.OPTION_TEXTS.items():
        assert option in labels, f"前端 OPTION_LABELS 缺 {option}（按钮会回落成 id 原文）"
        assert labels[option] == text, "前端与引擎的四个选项文案必须逐字一致"
        assert text != option and re.search(r"[\u4e00-\u9fff]", text), "按钮上应是中文"


def test_the_jie_rende_basic_option_labels_are_chinese_on_both_sides() -> None:
    """界刘备【仁德】「视为使用一张基本牌」的按钮文案：前端 `OPTION_LABELS` 与引擎同文。

    bug-batch-2026q5 票 05（用户 R5）：候选**从牌堆现算**之后，选项 id 改成**牌名 id**
    （``slash`` / ``fire_slash`` / ``thunder_slash`` / ``peach`` / ``wine``）；引擎随询问
    下发的 ``option_texts`` 取数据表的牌名（``pure_virtual_card(...).name``）。按本仓既有
    纪律，中文在 `options.js:OPTION_LABELS` 里也要有一份、且**逐字一致**——否则按钮会
    回落成 "fire_slash" 这类 id 原文。
    """
    from sgs.skills import active as active_module
    from sgs.skills.virtual import pure_virtual_card

    source = (
        REPO_ROOT / "tools" / "sgs_web" / "static" / "options.js"
    ).read_text(encoding="utf-8")
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))

    pack = load_content_pack(deck_profile="standard_ex_160")
    state = build_state(
        pack=pack,
        # 受伤 ⇒ 【桃】可用；军争 160 档 ⇒ 火 / 雷【杀】与【酒】都有实体牌。
        seats=[SeatSpec(hero="jie_liubei", hp=3, hp_max=4), SeatSpec()],
        deck=deck_excluding(pack),
        turn_seat=0,
    )
    options = active_module._jie_rende_basic_options(state, 0)
    assert options == ("slash", "fire_slash", "thunder_slash", "peach", "wine"), (
        f"160 档的候选 = 3 杀 + 桃 + 酒；实得 {options}"
    )
    for option in options:
        text = pure_virtual_card(state, option).name
        assert re.search(r"[\u4e00-\u9fff]", text), f"{option} 的牌名应是中文"
        assert labels.get(option) == text, (
            f"前端 OPTION_LABELS 的 {option!r} 必须与引擎侧牌名 {text!r} 逐字一致"
        )



# ---------------------------------------------------------------------------
# 需要（使用 / 打出）牌的「需求 × 供给」：展示面已删（need-card-supply 票 05）
#
# 用户 2026-11-21 裁（spec §0.1b）：提示区的 supply 枚举不显示 ⇒ 票 01 的渲染与两个投影
# 键一起删（不留下没人读的字段）。展示侧已无读取方，这里只钉**缺席**：真 handler 的载荷里
# 两键不在——删掉即通过的空测试不算数，所以这条断言必须落在真·需要牌窗口上。
# ---------------------------------------------------------------------------

_NEED_CARD_PACK = load_content_pack(deck_profile="standard_108")
"""标准 108 张档（票 32：模块级加载必须写死档位）。"""


def _need_card_dodge_session():
    """推到一个**需要【闪】**的询问：座位 1 的 AI 用【杀】指定人类座位，人类手上有【闪】。"""
    pack = _NEED_CARD_PACK
    slash = cards_of_type(pack, "slash")[0]
    dodge = cards_of_type(pack, "dodge")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hand=(dodge,)), SeatSpec(hand=(slash,))],
        deck=deck_excluding(pack, slash, dodge),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    session = Session(
        seed=11, ai="heuristic", timeout_seconds=None, player_count=2, human_seat=0
    )
    session.engine = Engine.from_state(state, seed=11)
    session.drive()
    assert session.pending is not None and session.pending.kind == QueryKind.DODGE, (
        "构造局面没到【闪】窗口"
    )
    return session


def test_the_need_card_keys_are_gone_from_a_real_http_payload() -> None:
    """票 05 验收 1：起会话、推进到一次需要牌询问、经**真 handler** 读挂起载荷，两键**不在**。

    真 HTTP 是这条断言的要点：投影改坏了（比如又退回"键恒在、值为 ``None``"）在纯函数层
    看不出来，只有真 handler 交出的那份载荷能证明"没人读的键没有被留下"。
    """
    from sgs_web.serve import GameRegistry

    session = _need_card_dodge_session()

    registry = GameRegistry(runs_dir="/tmp/unused")
    registry.sessions[session.session_id] = session
    status, body = _get_with_the_real_handler(
        registry, f"/api/sessions/{session.session_id}?after=-1&logs=0"
    )

    assert status == 200
    pending = body["pending"]
    assert pending["kind"] == "DODGE", "这条断言必须落在真·需要牌窗口上（否则'没有键'不算证据）"
    assert "need_card_demand" not in pending, "票 05 删的是整键，不是置 None"
    assert "need_card_supplies" not in pending, "供给行表（渲染 + 载荷）按用户裁定一并删除"


# ---------------------------------------------------------------------------
# qunying 票 11：代价事件结算完 ⇒ 效果事件自动弹出（载荷面）
# ---------------------------------------------------------------------------


def _qianxun_play_phase_session(hero: str = "qunying_luxun") -> Session:
    """真会话 + 真引擎：人类座位 0 的出牌阶段（真 ``pending_payload`` 链路）。

    随机建局走不到【谦逊】的代价 / 效果两个事件，故引擎换成人为局面；会话壳、真引擎、
    ``pending_payload`` 这条读取方链路一字不换（与 :func:`_yiji_real_session` 同一手法）。
    """
    pack = _context_pack()
    hand = cards_of_type(pack, "slash")[0]
    # 座 1 装备区留一张武器：代价结算完之后效果② 的选牌步仍有候选，效果清单才存在
    # （空场时 `manifest` 判"填不出来"、整条不下发，自动展开也就无从谈起）。
    weapon = cards_of_type(pack, "qinggang_sword")[0]
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero=hero, hand=(hand,)), SeatSpec(equip=(weapon,))],
        deck=deck_excluding(pack, hand, weapon),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    session = Session(pack=pack, seed=1, ai="random", timeout_seconds=None, **TWO_PLAYERS)
    session.engine = Engine.from_state(state, seed=1)
    session.drive()
    return session


def test_a_real_session_hands_the_effect_event_to_auto_start_after_the_cost() -> None:
    """[G1][G4] 代价事件提交后，**下一份真 pending** 就带效果事件清单 + `auto_start`。

    读的是生产路径：真 ``Session`` 的挂起 → ``pending_payload``（投影那一份下发载荷）。
    提交的是客户端会拼的那个复合动作（``buildPreativationAction``：纯选项代价 ⇒
    ``picks=[]``、``choices=[选项文本]``），不是手抄的引擎内部调用。
    """
    from sgs.skills.active import QIANXUN, QIANXUN_COST_DISCARD

    session = _qianxun_play_phase_session()
    query = session.pending
    assert query is not None and query.kind == "PLAY_PHASE"
    before = pending_payload(session)
    assert before is not None
    assert "auto_start" not in before, "代价事件这一问还没有要自动展开的东西"
    cost_steps = before["preactivations"][QIANXUN]
    assert [step["name"] for step in cost_steps] == ["cost"], (
        f"这一问是代价事件（手牌里没有装备牌 ⇒ 代价③ 的选牌 / 选产物两步不出现）："
        f"{[step['name'] for step in cost_steps]}"
    )

    option = next(
        option
        for option in cost_steps[0]["pool"][0]["options"]
        if option == QIANXUN_COST_DISCARD
    )
    assert session.submit_answer(
        ActivateSkill(
            skill_id=QIANXUN,
            picks=(),
            choices=(option,),
            answers_seq=query.seq,
        )
    ) is False

    next_query = session.pending
    assert next_query is not None and next_query.kind == "PLAY_PHASE", (
        f"代价结算完的下一问仍是出牌阶段：{getattr(next_query, 'kind', None)}"
    )
    payload = pending_payload(session)
    assert payload is not None
    assert payload["auto_start"] == [QIANXUN], (
        f"下一份载荷点名自动展开【谦逊】的效果事件：{payload.get('auto_start')}"
    )
    assert [step["name"] for step in payload["preactivations"][QIANXUN]] == [
        "effect",
        "card",
        "to",
        "type",
    ], "载荷里带的是**效果事件**清单（不含代价步骤）"


def test_the_auto_start_key_is_absent_for_a_skill_without_a_second_event() -> None:
    """[G3] 没有第二个事件的 A 族技能：载荷里**没有** `auto_start` 这个键。

    「键的缺席」是其余技能载荷逐字节不变的保证（与 ``preview`` / ``default_choice``
    同一姿态）；它在真 pending 的真载荷上断言，而不是合成夹具。
    """
    session = _qianxun_play_phase_session(hero="huanggai")
    payload = pending_payload(session)
    assert payload is not None and payload["kind"] == "PLAY_PHASE"
    assert "auto_start" not in payload, (
        f"没有两个事件的技能不带自动展开键：{sorted(payload)}"
    )


# ---------------------------------------------------------------------------
# 接入层并发（settle-opening-race 票 01）：一次会话请求 = 一个原子步骤
#
# 背景：`GET /api/sessions/<id>` **不是只读的**——它会 `advance_clock`（驱动引擎 / 超时代答），
# 而接入层是 `ThreadingHTTPServer`。开局收口时前端 `finishPlayback` 的立即 refresh 不 await，
# 烟测 `settleOpening` 紧接着又补一条取增量 ⇒ 两条请求同时 `engine.run`，实测能把引擎打坏
# （`RuntimeError: 当前没有待应答的询问` 被当成连接丢失 / KeyError 404 / ValueError 400），
# 之后每条请求都错，烟测就停在那 60 s。这两条用例钉的是**两条请求的先后**，替身只负责把
# 竞争窗口拉开，不替引擎做任何决定。
# ---------------------------------------------------------------------------


def _create_two_player_session_via_handler(registry) -> dict:
    """走真的 ``POST /api/sessions`` 建一局 2 人局（与前端 ``startGame`` 同一条路）。"""
    status, created = _post_with_the_real_handler(
        registry,
        "/api/sessions",
        {
            "player_count": 2,
            "ai": "random",
            "seed": 20261123,
            "timeout_seconds": None,
        },
        quiet=True,
    )
    assert status == 200, (status, created)
    return created


def _increment_path(created: dict) -> str:
    """真客户端那一条取增量 URL（游标三件套原样带回）。"""
    return (
        f"/api/sessions/{created['session_id']}?after={created['cursor']}"
        f"&logs={created['log_seq']}&display={created.get('display_seq', 0)}"
    )


def _run_two_serialized_requests(
    monkeypatch: pytest.MonkeyPatch,
    registry,
    requests: dict[str, Callable[[], tuple[int, dict]]],
) -> dict[str, tuple[int, dict]]:
    """跑两条会话请求并断言它们**串行**：第一条卡在 ``advance_clock`` 里时，第二条不许进同一步。

    替身只把竞争窗口拉开（第一条进到 ``advance_clock`` 就停住），不替引擎做任何决定；放行之
    后断言进入顺序 = 发起顺序，两条都 200。红 = 两条请求同时推进引擎（把状态打坏的那个交错）。
    """
    from sgs_web.serve import GameRegistry

    names = list(requests)
    assert len(names) == 2, f"只用来跑一对请求：{names}"
    first_inside = threading.Event()
    second_inside = threading.Event()
    release = threading.Event()
    entries: list[str] = []
    original = GameRegistry.advance_clock

    def instrumented(self, session, *, drive=True):  # noqa: ANN001, ANN202
        entries.append(threading.current_thread().name)
        if len(entries) == 1:
            first_inside.set()
            assert release.wait(10), "第一条请求没有被放行"
        else:
            second_inside.set()
        return original(self, session, drive=drive)

    monkeypatch.setattr(GameRegistry, "advance_clock", instrumented)

    responses: dict[str, tuple[int, dict]] = {}

    def hit(name: str) -> None:
        responses[name] = requests[name]()

    threads = [threading.Thread(target=hit, args=(names[0],), name=names[0], daemon=True)]
    threads[0].start()
    assert first_inside.wait(10), f"第一条请求（{names[0]}）没有进到取增量"
    threads.append(threading.Thread(target=hit, args=(names[1],), name=names[1], daemon=True))
    threads[1].start()
    try:
        # 第一条还卡在 advance_clock 里：第二条若也进来，就是两条请求同时推进引擎（红）。
        assert not second_inside.wait(1.0), f"两条请求同时推进了引擎：{entries}"
    finally:
        release.set()
        for thread in threads:
            thread.join(10)
    assert not any(thread.is_alive() for thread in threads), "请求没有在预算内收尾"
    assert entries == names, f"第二条必须在第一条放行之后才进（串行）：{entries}"
    for name in names:
        status, body = responses[name]
        assert status == 200, f"{name} 没有拿到视图：{status} {body}"
    return responses


def test_two_concurrent_increments_on_one_session_are_serialized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两条取增量同时到：第二条必须等第一条落地，不许一起推进引擎。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    created = _create_two_player_session_via_handler(registry)
    path = _increment_path(created)
    responses = _run_two_serialized_requests(
        monkeypatch,
        registry,
        {
            "first": lambda: _get_with_the_real_handler(registry, path, quiet=True),
            "second": lambda: _get_with_the_real_handler(registry, path, quiet=True),
        },
    )
    for name, (_, body) in responses.items():
        assert body["pending"] is not None, (
            f"{name} 没有停在人类的第一个询问上：{body['pending']!r}"
        )


def test_an_answer_waits_for_the_in_flight_increment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """轮询撞提交：应答也要排在在飞的取增量之后（只锁取增量是不够的）。

    真实浏览器里，玩家的「提交」与还没回包的 2 s 轮询就是这一对请求——两条都会推进引擎
    （``submit_answer`` → ``drive`` 与 ``advance_clock``），交错同样能把状态打坏。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir="/tmp/unused")
    created = _create_two_player_session_via_handler(registry)
    status, first_view = _get_with_the_real_handler(
        registry, _increment_path(created), quiet=True
    )
    assert status == 200 and first_view["pending"] is not None, first_view
    pending = first_view["pending"]
    assert pending["legal_actions"], "人类第一问必须带候选（提交要原样取自它）"
    answer_path = (
        f"/api/sessions/{created['session_id']}/answer"
        f"?after={first_view['cursor']}&logs={first_view['log_seq']}"
        f"&display={first_view.get('display_seq', 0)}"
    )
    _run_two_serialized_requests(
        monkeypatch,
        registry,
        {
            "poll": lambda: _get_with_the_real_handler(
                registry, _increment_path(created), quiet=True
            ),
            "answer": lambda: _post_with_the_real_handler(
                registry, answer_path, {"action": pending["legal_actions"][0]}, quiet=True
            ),
        },
    )


# ---------------------------------------------------------------------------
# bug-batch 2026q4 票 03：界【遗计】的预发动清单（五步 + 第二轮按需出场）
# ---------------------------------------------------------------------------

JIE_YIJI = "hero.jie_guojia.yiji"
"""界郭嘉【遗计】：预发动清单 = 选项 + 两轮「选牌 → 选人」。"""


def _jie_yiji_first_ask():
    """真局面：座位 1 的界郭嘉受伤 ⇒ 停在**第一问**「是否发动【遗计】」。

    bug-batch 2026q4 票 12 起这一问的清单是**空的**（摸两张发生在接受之后）；返回
    ``(engine, 受伤前手牌)``。
    """
    from support import SeatSpec, build_state, cards_of_type, deck_excluding

    pack = load_content_pack(deck_profile="standard_108")
    hand = (
        cards_of_type(pack, "peach")[0],
        cards_of_type(pack, "dodge")[0],
        cards_of_type(pack, "peach")[1],
    )
    slash = cards_of_type(pack, "slash")[0]
    top = (cards_of_type(pack, "dodge")[1], cards_of_type(pack, "peach")[2])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(),
            SeatSpec(hp=3, hp_max=3, hero="jie_guojia", hand=hand),
            SeatSpec(),
            SeatSpec(),
        ],
        deck=(*top, *deck_excluding(pack, slash, *hand, *top)),
        processing=(slash,),
    )
    engine = Engine.from_state(state, seed=7)
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "card": state.card(slash),
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": 1,
            "channel": state.card(slash),
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
        },
        timing=Timing.DAMAGE_DEAL,
    )
    for _ in range(2000):
        pending = engine.pending
        if pending is not None and getattr(pending, "skill_id", None) == JIE_YIJI:
            return engine, hand
        assert not engine.finished, "伤害帧走完了却没问界【遗计】"
        engine._step()  # noqa: SLF001 - 与 `_ask_session` 的推进器同一手法
    raise AssertionError("步数上限内没走到界【遗计】的「是否发动」")


def _jie_yiji_second_ask(engine):
    """在第一问上答「发动」，推进到**带清单的第二问**（票 12 的两段式）。"""
    activate = next(
        action
        for action in engine.pending.legal_actions
        if isinstance(action, ActivateSkill) and action.skill_id == JIE_YIJI
    )
    engine.submit(activate)
    for _ in range(2000):
        pending = engine.pending
        if pending is not None and getattr(pending, "skill_id", None) == JIE_YIJI:
            return pending
        assert not engine.finished, "接受之后伤害帧走完了却没问第二问"
        engine._step()  # noqa: SLF001 - 与 `_ask_session` 的推进器同一手法
    raise AssertionError("步数上限内没走到界【遗计】的第二问")


def _jie_yiji_activation():
    """真局面 ⇒ 停在**带清单的第二问**（接受第一问之后）；返回 ``(engine, 受伤前手牌)``。"""
    engine, hand = _jie_yiji_first_ask()
    _jie_yiji_second_ask(engine)
    return engine, hand


def test_the_jie_yiji_activation_is_asked_twice_and_only_the_second_has_the_manifest() -> None:
    """票 12：两段式 —— 第一问只问「是否发动」、接受之后第二问才带清单。

    第一问的清单必须为空（摸两张还没发生，牌池铺不出新摸的牌），故界面按
    ``default_choice = "activate"`` 把它画成"提交 = 发动 / 放弃"（否则这一问只剩「放弃」，
    玩家根本发不动）。第二问带摸牌后的四步清单，且**不带** ``default_choice`` —— 提交必须是
    填完清单的复合动作。
    """
    engine, hand = _jie_yiji_first_ask()
    first = pending_payload(engine.pending, human_seat=1)

    assert first["kind"] == "SKILL_ACTIVATION"
    assert first["preactivation"] == [], "第一问不带清单"
    assert first["activation_preactivations"] == {}, "逐候选清单同样是空的"
    assert first["default_choice"] == "activate", (
        "第一问要按界【渐营】① 的形态默认 = 发动 —— 否则被动入口只剩「放弃」"
    )
    assert [action["kind"] for action in first["legal_actions"]] == [
        "ActivateSkill",
        "Pass",
    ], "默认值是**界面**事实：服务端候选一字不改"
    assert engine.state.player(1).hand == list(hand), "第一问时还没摸牌"

    second_query = _jie_yiji_second_ask(engine)
    second = pending_payload(second_query, human_seat=1)

    assert [step["name"] for step in second["preactivation"]] == [
        "give_mode",
        "give1",
        "seat1",
        "give2",
        "seat2",
    ], "第二问带摸牌后的四步清单"
    assert "default_choice" not in second, (
        "第二问有清单 ⇒ 走预发动入口；带 default_choice 会让「提交」送出没有 picks 的裸激活"
    )
    assert len(engine.state.player(1).hand) == len(hand) + 2, "第二问时已经摸了两张"


def test_the_jie_yiji_manifest_hides_the_second_round_after_two_cards() -> None:
    """清单：选项 + 两轮「选牌 → 选人」；**两张一次给一人**时第二轮两步不存在。

    判据按**已答前缀**（帧私有 ``preactivation_answers``）现算 —— 与预览 / 校验器 /
    执行器读同一份 ``flow_steps``。清单在「是否发动」那一问里下发时还没有前缀，故玩家
    先看到五步；第一轮选了两张之后，第二轮的两步从这一份清单里消失（不是画成空步）。
    """
    from types import SimpleNamespace

    from sgs.skills import preactivation_for

    engine, hand = _jie_yiji_activation()
    query = engine.pending

    payload = pending_payload(query, human_seat=1)
    steps = payload["preactivation"]
    assert [step["name"] for step in steps] == [
        "give_mode",
        "give1",
        "seat1",
        "give2",
        "seat2",
    ], "清单五步：选项 + 第一轮（选牌 / 选人）+ 第二轮（选牌 / 选人）"
    assert [step["kind"] for step in steps] == [
        "option",
        "card",
        "seat",
        "card",
        "seat",
    ], "每步的类型显式下发（读取方 = `preactivation.js:preactivationStepKind`）"
    assert steps[1]["wording"] == "选择 1~2 张手牌交给其他角色"
    assert steps[3]["wording"] == "第二轮（可跳过）：再选 1 张手牌", (
        "第 4 步的『第二轮（可跳过）』文案由 `SkillDef.step_requirements` 下发"
    )

    def rendered(answers: dict) -> list[str]:
        return [
            step.name
            for step in preactivation_for(
                engine.state,
                1,
                JIE_YIJI,
                timing=Timing.DAMAGE_AFTER_TAKE,
                frame=SimpleNamespace(data={"preactivation_answers": answers}),
            )
        ]

    assert rendered({"give_mode": "other", "give1": tuple(hand[:2])}) == [
        "give_mode",
        "give1",
        "seat1",
    ], "第一轮一次选了两张 ⇒ 第二轮（give2 / seat2）不在这一份清单里"
    assert rendered({"give_mode": "self"}) == ["give_mode"], (
        "选「留给自己」⇒ 后面四步都不出场（没有可分配的牌）"
    )
    assert rendered({"give_mode": "other", "give1": (hand[0],)}) == [
        "give_mode",
        "give1",
        "seat1",
        "give2",
        "seat2",
    ], "第一轮只选 1 张 ⇒ 第二轮在清单里"


# ---------------------------------------------------------------------------
# M8 票 28：副本全局技能的说明文案（`display.global_skill_desc` 的唯一真源）
# ---------------------------------------------------------------------------


def _global_skill(**overrides) -> GlobalSkill:
    """一条测试用全局技能：缺省 = 友方 +1 体力；``overrides`` 换形态 / 生效侧 / 条件。"""
    fields = {
        "id": "gs.test",
        "name": "测试全局",
        "side": GlobalSkillSide.ALLY,
        "scale": Scale(hp=(1, 1), draw=(0, 0), slash=(0, 0)),
    }
    fields.update(overrides)
    return GlobalSkill(**fields)


def test_global_skill_desc_scale_positive_lists_only_nonzero_equal_increments() -> None:
    """``scale`` 正增量：只列非零项，区间相等 ⇒ ``+N``（逐项中文名来自字段表）。"""
    skill = _global_skill(
        side=GlobalSkillSide.ENEMY,
        scale=Scale(hp=(2, 2), draw=(0, 0), slash=(1, 1)),
    )
    assert global_skill_desc(skill) == "敌方全体：体力 +2、杀 +1"


def test_global_skill_desc_scale_negative_uses_the_unicode_minus_sign() -> None:
    """``scale`` 负增量：负号写 ``−``（U+2212），不是 ASCII ``-``。"""
    skill = _global_skill(
        side=GlobalSkillSide.ALL,
        scale=Scale(hp=(-2, -2), draw=(0, 0), slash=(-1, -1)),
    )
    assert global_skill_desc(skill) == "双方：体力 −2、杀 −1"


def test_global_skill_desc_scale_interval_renders_both_endpoints() -> None:
    """``scale`` 区间：``[min, max]`` 不等 ⇒ ``min~max``（正区间只在下端写 ``+``，票面写法）。"""
    skill = _global_skill(scale=Scale(hp=(1, 3), draw=(0, 2), slash=(0, 0)))
    assert global_skill_desc(skill) == "友方全体：体力 +1~3、摸牌 +0~2"


def test_global_skill_desc_scale_all_zero_says_no_numeric_change() -> None:
    """三项全零 ⇒ 一句「无数值改动」，不印一串 ``+0``。"""
    skill = _global_skill(scale=Scale(hp=(0, 0), draw=(0, 0), slash=(0, 0)))
    assert global_skill_desc(skill) == "友方全体：无数值改动"


def test_global_skill_desc_grant_uses_the_catalog_skill_display_name() -> None:
    """``grant`` 形态 ⇒ 「获得【技能显示名】」（名字走既有的武将技能名真源）。"""
    skill = _global_skill(
        scale=None,
        grant=GlobalSkillGrant(skill="hero.caocao.jianxiong"),
    )
    assert global_skill_desc(skill) == "友方全体：获得【奸雄】"


def test_global_skill_desc_when_appends_the_numeric_conditions() -> None:
    """``when`` 非空 ⇒ 追加「（…时生效）」；四个下限用票面那个「铜钱 ≥ 30、背包 ≥ 3 条技能」句式。"""
    skill = _global_skill(
        scale=Scale(hp=(0, 0), draw=(1, 1), slash=(0, 0)),
        when=Requirement(coins_min=30, skills_min=3),
    )
    assert global_skill_desc(skill) == "友方全体：摸牌 +1（铜钱 ≥ 30、背包 ≥ 3 条技能时生效）"


def test_global_skill_desc_when_lists_flag_ids_verbatim() -> None:
    """``flags`` / ``not_flags`` 直接印 id：这里没有第二份标签名字表。"""
    skill = _global_skill(
        when=Requirement(flags=("flag.a",), not_flags=("flag.b",)),
    )
    assert global_skill_desc(skill) == "友方全体：体力 +1（有标签 flag.a、没有标签 flag.b时生效）"


# ---------------------------------------------------------------------------
# 整肃标记化（zhujun 票 02）：标签两条、标记 chip 不重复画 / 弹窗每项解释（票 03）
# ---------------------------------------------------------------------------


def _two_zhengsu_markers_state():
    """座位 0 身上两枚整肃标记（一枚来自整军、一枚来自厚俸），座位 1 = 朱儁。"""
    from sgs.skills.zhengsu import ZHENGSU_LABELS, new_marker

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4, hero="zhujun")],
        deck=tuple(range(6, 30)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    state.player(0).markers = (
        new_marker(
            "zhengjun:jinjin",
            source_seat=0,
            source_skill_id="hero.huangfusong.zhengjun",
        ),
        new_marker(
            "zhengjun:bianzhen",
            source_seat=1,
            source_skill_id="hero.zhujun.houfeng",
        ),
    )
    assert {marker.name for marker in state.player(0).markers} <= set(
        ZHENGSU_LABELS.values()
    )
    return pack, state


def test_two_zhengsu_badges_on_one_seat_and_no_marker_chips() -> None:
    """两枚整肃 ⇒ 座位上**两条**「整肃-<名>」标签，`players[].markers` 里一条都没有。

    判据读服务端真产出（`visible_snapshot`）：标签由 `BADGE_PROVIDERS` 按**标记效果 id**
    画（整军一条、厚俸一条），而 `display.seat_display` 把"效果定义声明了 badge 的标记"
    从标记 chip 里过滤掉（否则同一个任务会在座位上出现两次）。授予者（朱儁）身上没有。
    """
    pack, state = _two_zhengsu_markers_state()
    session = Session(
        pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=2
    )
    session.engine = Engine.from_state(state, seed=1)
    session.human_seat = 0

    snapshot = visible_snapshot(session)
    tags = [tag for tag in snapshot["players"][0]["hero_tags"] if tag["tag"] == "zhengsu"]
    assert [tag["label"] for tag in tags] == ["整肃-擂进", "整肃-变阵"], tags
    assert [tag["description"] for tag in tags] == [
        ZHENGSU_DESCRIPTIONS["zhengjun:jinjin"],
        ZHENGSU_DESCRIPTIONS["zhengjun:bianzhen"],
    ], "悬浮说明 = 该任务的规则效果（与三选一弹窗的解释同一份）"
    assert snapshot["players"][0]["markers"] == [], (
        "整肃标记由标签面显示，不再画标记 chip（营 / 创 / 梦魇一类不受影响）"
    )
    assert [tag for tag in snapshot["players"][1]["hero_tags"] if tag["tag"] == "zhengsu"] == [], (
        "授予者身上没有整肃标签"
    )


def test_a_marker_without_a_declared_badge_still_gets_its_chip() -> None:
    """过滤规则按**声明**判（`SkillDef.badge`），不认技能名：没有 badge 的标记照画 chip。"""
    pack, state = _two_zhengsu_markers_state()
    from sgs.state import Marker

    state.player(0).markers = (
        *state.player(0).markers,
        Marker(
            name="测试标记",
            source_seat=0,
            source_skill_id="hero.huangfusong.zhengjun",
            count=1,
        ),
    )
    session = Session(
        pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=2
    )
    session.engine = Engine.from_state(state, seed=1)
    session.human_seat = 0
    snapshot = visible_snapshot(session)
    assert [item["name"] for item in snapshot["players"][0]["markers"]] == ["测试标记"]


def _session_at_the_zhengjun_choice() -> Session:
    """真引擎：皇甫嵩进自己的出牌阶段 ⇒ 停在【整军】的整肃三选一。"""
    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hero="huangfusong", hp=4), SeatSpec(hp=4)],
        deck=tuple(range(6, 30)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=3)
    for _ in range(600):
        query = engine.pending
        if query is not None and query.kind == QueryKind.SELECT_OPTION:
            break
        if query is None:
            engine._step()  # noqa: SLF001 - 与其它 session 夹具同一手法
            continue
        engine.submit(
            next(
                action
                for action in query.legal_actions
                if isinstance(action, ActivateSkill)
            )
            if query.kind == QueryKind.SKILL_ACTIVATION
            else query.legal_actions[0]
        )
    session = Session(
        pack=pack, seed=3, ai="random", timeout_seconds=None, player_count=2
    )
    session.engine = engine
    session.human_seat = 0
    return session


def test_the_zhengsu_option_step_carries_per_option_descriptions() -> None:
    """整肃三选一：`option_details` 三行、每行带该任务的规则解释（票 03 §5 第一条）。

    行文本**留空**（中文名仍只住 `options.js:OPTION_LABELS`），`hero_card` 缺省，
    `skill_id` 为 `None`（不是技能行）。
    """
    session = _session_at_the_zhengjun_choice()

    payload = pending_payload(session)

    assert payload is not None and str(payload["skill_id"]).endswith("zhengjun:choice")
    assert "hero_card" not in payload, "整肃三选一不展示武将牌"
    rows = payload["option_details"]
    assert [row["choice"] for row in rows] == [
        "zhengjun:jinjin",
        "zhengjun:bianzhen",
        "zhengjun:mingzhi",
    ]
    assert [row["description"] for row in rows] == [
        ZHENGSU_DESCRIPTIONS["zhengjun:jinjin"],
        ZHENGSU_DESCRIPTIONS["zhengjun:bianzhen"],
        ZHENGSU_DESCRIPTIONS["zhengjun:mingzhi"],
    ], "每行的解释 = ZHENGSU_DESCRIPTIONS（与标签悬浮同一份，不抄第二份）"
    assert {row["text"] for row in rows} == {""}, "声明行的文本留空（前端回落到 OPTION_LABELS）"
    assert {row["skill_id"] for row in rows} == {None}
    assert payload["context"]["requirement"] == "选择一项整肃", (
        "弹窗标题读这一步的文案（服务端下发，前端不写死技能名）"
    )


def test_a_step_without_declared_descriptions_carries_no_option_details() -> None:
    """没有 `option_descriptions` 的选项步载荷逐字节不变（判据只多一种**触发源**）。

    对照组 = 【整军】的**奖励**二选一（`zhengjun:reward`，同一帧、同一技能）：它的选项不
    在那张表里 ⇒ 载荷照旧只有 `options` / `legal_actions`，没有 `option_details`。
    """
    session = _session_at_the_zhengjun_choice()
    engine = session.engine
    query = engine.pending
    engine.submit(
        next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectOption)
            and action.choice == "zhengjun:bianzhen"
        )
    )
    # 一路跑到「整肃奖励」那一问（同一回合的弃牌阶段结束后）。
    for _ in range(4_000):
        pending = engine.pending
        if pending is None:
            engine._step()  # noqa: SLF001
            if engine.finished:
                break
            continue
        if pending.kind == QueryKind.SELECT_OPTION and str(pending.skill_id or "").endswith(
            ":reward"
        ):
            break
        engine.submit(pending.legal_actions[0])
    else:  # pragma: no cover - 步数上限
        raise AssertionError("没有到整肃奖励那一问")
    session.human_seat = int(engine.pending.actor)
    payload = pending_payload(session)
    assert payload is not None and str(payload["skill_id"]).endswith("zhengjun:reward")
    assert "option_details" not in payload, (
        "奖励的二选一没有声明解释 ⇒ 载荷不多一个键"
    )


def test_the_pojun_return_segment_is_named_in_chinese() -> None:
    """同一时机面上的破军归还段显示「破军」，不是整串 `hero.xusheng_mobile.pojun_return`。

    用户 2026-12-02 报障（截图里的第二行）：`_skill_display_name` 的合成后缀表原先只有
    `_mark`，`_return` 掉到兜底、印出整串 id。判据走真实产出路径（同一份展示名表）。
    """
    from sgs_web.projection import _skill_display_name

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(pack=pack, seats=[SeatSpec(hero="xusheng_mobile"), SeatSpec()])

    assert _skill_display_name(state, "hero.xusheng_mobile.pojun_return") == "破军"
    assert _skill_display_name(state, "hero.jie_xusheng_mobile.pojun_return") == "破军"
    assert _skill_display_name(state, "hero.huangfusong.zhengjun_mark") == "整军", (
        "`_mark` 后缀那一档一字不改"
    )


def test_the_beifa_marker_is_named_in_chinese() -> None:
    """「北伐」标记效果显示「北伐」——不是整句 requirement（mo-realm 票 01 的实机报障点）。

    用户 2026-12-15：`hero.mou_jiangwei.beifa` 在 `_skill_display_name` 的三条路都落空（不是
    武将技能、无 `_mark` / `_return` 后缀、`skill_names` 里没有它）⇒ 印出整句
    「拥有“北伐”标记的角色只能对其施加者或自己使用牌」。裁定 Q8 A 把短名**显式**写进
    `descriptions.json:skill_names`，本用例走真实读口（同一份展示名表）钉住。
    """
    from sgs_web.projection import _skill_display_name

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(pack=pack, seats=[SeatSpec(), SeatSpec()])

    assert _skill_display_name(state, "hero.mou_jiangwei.beifa") == "北伐", (
        "显式短名（不再退化成整句 requirement）"
    )


def test_every_non_hero_carrier_definition_has_an_explicit_short_name() -> None:
    """裁定 Q8 A（mo-realm 票 01）：**标记 / 牌标签 / 遗物 / 魔境效果**的每条定义都在
    ``descriptions.json:skill_names`` 有**显式**中文短名——不靠 ``_mark`` / ``_return``
    后缀回查，也不靠 ``CATALOG`` 的 requirement 整句兜底。

    两条路都钉：① 真源表（``NON_HERO_SKILL_NAMES``，先 import 保证它读得出来 ⇒ 断言不会
    空转）；② 真实读口 ``_skill_display_name`` 的返回值 = 那张表里的短名（不是整句牌面）。

    mo-realm 票 02 补上 ``CarrierKind.REALM``：两条魔境效果（鸷烈境 / 幽思境）是**会进
    同时机队列的引擎效果**（Q8 A 的"会进队列的引擎效果"那半）⇒ 短名照这条纪律同样显式。

    doudizhu 票 08 补上 ``CarrierKind.MODE``：两条地主模式技能（飞扬 / 跋扈）不进任何武将牌、
    只在技能清单 / 详情里出现 ⇒ 短名同样显式写进 ``skill_names``（不退回 id / requirement）。
    """
    from sgs.effects import CarrierKind
    from sgs.skills.catalog import CATALOG
    from sgs_web.display import NON_HERO_SKILL_NAMES
    from sgs_web.projection import _skill_display_name

    assert NON_HERO_SKILL_NAMES, "短名表读空了 ⇒ 下面几条断言会空转"
    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(pack=pack, seats=[SeatSpec(), SeatSpec()])
    carriers = (
        CarrierKind.MARKER,
        CarrierKind.CARD_TAG,
        CarrierKind.RELIC,
        CarrierKind.REALM,
        CarrierKind.MODE,
    )
    definitions = {
        definition.skill_id: definition
        for definition in CATALOG.values()
        if definition.carrier in carriers
    }
    # 8 条标记（鸷烈境已移去 REALM）+ 1 条牌标签 + 7 条遗物 + 2 条魔境效果 + 2 条模式技能 = 20。
    assert len(definitions) >= 20, f"载体筛选读空了：{sorted(definitions)}"
    assert _skill_display_name(state, "hero.mo_guanyu.zhelie") == "鸷烈境"
    assert _skill_display_name(state, "hero.mo_caozhi.yousijing") == "幽思境"
    missing = sorted(
        skill_id for skill_id in definitions if skill_id not in NON_HERO_SKILL_NAMES
    )
    assert not missing, f"descriptions.json:skill_names 缺显式短名：{missing}"
    for skill_id, definition in sorted(definitions.items()):
        assert _skill_display_name(state, skill_id) == NON_HERO_SKILL_NAMES[skill_id], (
            f"{skill_id} 的显示名不是 skill_names 里那条短名（别退化成整句 requirement）"
        )
        assert _skill_display_name(state, skill_id) != definition.requirement, (
            f"{skill_id} 退化成整句 requirement：{definition.requirement}"
        )


def _session_at_the_two_marker_order_face() -> Session:
    """真引擎：座位 0 身上两枚已成功的整肃标记 ⇒ 弃牌阶段末停在「选一条发动」的面。"""
    from sgs.skills.zhengsu import new_marker, note_discard, note_use, succeeded
    from sgs.data import Suit

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(6, 40)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )

    def succeeded_task(kind, *, source_seat, source):
        from sgs.state import Player

        player = Player(seat=0, hp=4, hp_max=4)
        player.markers = (
            new_marker(kind, source_seat=source_seat, source_skill_id=source),
        )
        if kind == "zhengjun:bianzhen":
            spades = [i for i, c in enumerate(pack.deck.cards) if c.suit is Suit.SPADE][:2]
            for card_id in spades:
                note_use(player, pack.deck.cards[card_id])
        else:
            spade = next(i for i, c in enumerate(pack.deck.cards) if c.suit is Suit.SPADE)
            heart = next(i for i, c in enumerate(pack.deck.cards) if c.suit is Suit.HEART)
            note_discard(player, [pack.deck.cards[spade], pack.deck.cards[heart]])
        assert succeeded(player.markers[0])
        return player.markers[0]

    state.player(0).markers = (
        succeeded_task(
            "zhengjun:bianzhen", source_seat=0, source="hero.huangfusong.zhengjun"
        ),
        succeeded_task(
            "zhengjun:mingzhi", source_seat=1, source="hero.zhujun.houfeng"
        ),
    )
    engine = Engine.from_state(state, seed=1)
    for _ in range(3_000):
        query = engine.pending
        if query is None:
            engine._step()  # noqa: SLF001 - 与其它 session 夹具同一手法
            if engine.finished:
                break
            continue
        if query.kind == QueryKind.SKILL_ACTIVATION and len(
            [a for a in query.legal_actions if isinstance(a, ActivateSkill)]
        ) >= 2:
            break
        engine.submit(
            next(a for a in query.legal_actions if isinstance(a, EndPhase))
            if query.kind == QueryKind.PLAY_PHASE
            else query.legal_actions[0]
        )
    session = Session(
        pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=2
    )
    session.engine = engine
    session.human_seat = 0
    return session


def test_the_activation_face_names_the_marker_segments_in_chinese() -> None:
    """「选一条发动」那一面：整军 / 厚俸两行是**中文**（zhujun 票 05 报障修复）。

    候选 id 是 `*_mark`（标记自身效果）——它们不在 `view.skills` 里（那边刻意不列标记载体，
    免得长出点不动的幻影按钮）⇒ 服务端在同一份载荷里另发 `activation_names`（名字走
    `_skill_display_name`、描述走裁切版：`本仓实现 / 本仓裁定…` 注记及其后在服务端截掉，
    用户 2026-12-13 实机报障：排队选项里漏出了实现注记）。
    """
    session = _session_at_the_two_marker_order_face()

    payload = pending_payload(session)

    assert payload is not None and payload["kind"] == "SKILL_ACTIVATION"
    names = payload["activation_names"]
    assert set(names) == {
        "hero.huangfusong.zhengjun_mark",
        "hero.zhujun.houfeng_mark",
    }
    assert names["hero.huangfusong.zhengjun_mark"]["name"] == "整军"
    assert names["hero.zhujun.houfeng_mark"]["name"] == "厚俸"
    for skill_id, entry in names.items():
        assert entry["description"], "描述取 descriptions.json 的裁切版（缺条目时是 None）"
        assert entry["description"] == trimmed_description(skill_description(skill_id)), (
            "裁切规则只有一份（`NOTE_TRIM_RE`）；排队选项里不许漏出实现注记"
        )
        assert "本仓" not in entry["description"]
    assert all(
        not str(name).startswith("hero.")
        for name in (entry["name"] for entry in names.values())
    ), "行上不再是英文 id"


def test_a_single_candidate_activation_carries_no_activation_names() -> None:
    """单候选面（直提态）不多一个键：既有载荷逐字节不变（键的缺席是保证）。

    对照组 = 界沮授移动版【渐营】① 的「是否发动」（同一条技能只有一条候选 ⇒ 走直提态，
    名字读 `view.skills`）。
    """
    session = _session_at_jianying_activation()

    payload = pending_payload(session)

    assert payload is not None and payload["kind"] == "SKILL_ACTIVATION"
    assert "activation_names" not in payload, "单候选面不新增键（`view.skills` 已经够）"


def test_a_zhengsu_badge_disappears_once_the_task_can_no_longer_succeed() -> None:
    """「使用牌后判定消失」（用户 2026-12-02 第 2 窗）：不可能成功 ⇒ 组件当场不画。

    用户的例子：选变阵 → 用 1 张 ♥（还在）→ 用一张虚拟牌（还在）→ 用一张 ♠（立刻消失）。
    判据是 `zhengsu.impossible`（只读标记 payload），投影每次现算 ⇒ 不需要新的 delta；
    标记本身**不**清（它仍是授予者那条效果的载体）。
    """
    from sgs.data import Suit
    from sgs.skills.zhengsu import note_use, succeeded
    from sgs.skills.virtual import pure_virtual_card

    pack = load_content_pack(deck_profile="standard_108")
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4), SeatSpec(hp=4)],
        deck=tuple(range(6, 40)),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    from sgs.skills.zhengsu import new_marker

    state.player(0).markers = (
        new_marker(
            "zhengjun:bianzhen",
            source_seat=0,
            source_skill_id="hero.huangfusong.zhengjun",
        ),
    )
    session = Session(
        pack=pack, seed=1, ai="random", timeout_seconds=None, player_count=2
    )
    session.engine = Engine.from_state(state, seed=1)
    session.human_seat = 0
    tags = lambda: [
        tag["label"]
        for tag in visible_snapshot(session)["players"][0]["hero_tags"]
        if tag["tag"] == "zhengsu"
    ]

    assert tags() == ["整肃-变阵"], "刚挂上时画一枚"
    player = session.engine.state.player(0)
    heart = next(i for i, c in enumerate(pack.deck.cards) if c.suit is Suit.HEART)
    note_use(player, pack.deck.cards[heart])
    assert tags() == ["整肃-变阵"], "一张 ♥ 仍然成立"
    note_use(player, pure_virtual_card(session.engine.state, "fire_slash"))
    assert tags() == ["整肃-变阵"], "虚拟牌不参与花色比较（用户签）"
    spade = next(i for i, c in enumerate(pack.deck.cards) if c.suit is Suit.SPADE)
    note_use(player, pack.deck.cards[spade])
    assert tags() == [], "第二张不同花色 ⇒ 不可能 ⇒ 组件当场消失"
    assert len(session.engine.state.player(0).markers) == 1, (
        "标记本身不清：它仍是授予者那条效果的载体（闸门看的是座位级成功）"
    )
    assert not succeeded(player.markers[0])


# ---------------------------------------------------------------------------
# hand-stack 票 02：弃牌询问下发**可弃池**（`pending.pickable`）
#
# spec §3.3 / §2 Q10：弃牌候选只从 `counts_toward_hand` 的牌里枚举（`effects.actions._discard`），
# 而 `DiscardQuery` 只有 `count` ⇒ 界面不知道哪张不可弃，点了只得到"这个组合不在合法候选里"。
# 投影**只转发**候选生成期那份池（不重算规则、不加询问字段），与 `structural` / `preview` /
# `pick_preview` 同一姿态：**键的缺席是保证**（其余询问、非应答者视角都不带它）。
# ---------------------------------------------------------------------------


def _discard_pending_engine(*, hand_size: int = 6):
    """2 人局，座位 0 是界甄姬、手牌第 1 张带【洛神】的「不计入上限」标签；停在 DISCARD。

    返回 ``(engine, tagged)``：``tagged`` = 那张**不可弃**的牌（弃牌候选只从
    ``counts_toward_hand`` 的牌枚举，故它落在候选池外）。标签的来源实例是界甄姬的
    【洛神】——没有这个武将时 ``_prune_card_tags`` 会把标签当"来源已消失"清掉。
    """
    from sgs.data import CardTagType
    from sgs.state import CardTag

    pack = load_content_pack(deck_profile="standard_108")
    hand = tuple(cards_of_type(pack, "slash")[:hand_size])
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hp=3, hp_max=3, hand=hand, hero="jie_zhenji"),
            SeatSpec(hp=4),
        ],
        deck=deck_excluding(pack, *hand),
        turn_seat=0,
    )
    tagged = hand[0]
    state.card_tags[tagged] = (
        CardTag(
            tag_type=CardTagType.LUOSHEN_HAND,
            owner=0,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    )
    engine = Engine.from_state(state, seed=1)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.DISCARD,
    )
    return engine, tagged


def _discard_session(engine, *, human_seat: int = 0):
    """把"已停在 DISCARD"的引擎挂到会话上（``pending_payload(Session)`` = 线上真路径）。"""
    session = Session(seed=1, ai="random", timeout_seconds=None, player_count=2)
    session.engine = engine
    session.human_seat = human_seat
    return session


def test_the_discard_payload_carries_the_candidate_pool_as_pickable() -> None:
    """投影把**候选生成期那份池**原样转发成 ``pickable``（不重算 ``counts_toward_hand``）。

    期望值取规则函数 ``counts_toward_hand``（独立于投影实现）而不是候选里出现过的牌：
    候选是池的 ``C(池, count)`` 全枚举，两者应当一致；不一致就说明投影自己算了一份池、
    或者漏了一张。``pickable`` 是**网页载荷字段**，不进询问模型。
    """
    from sgs.effects import counts_toward_hand

    engine, tagged = _discard_pending_engine()
    pending = engine.pending
    assert pending is not None and str(pending.kind) == "DISCARD"
    player = engine.state.player(0)
    pool = sorted(card for card in player.hand if counts_toward_hand(engine.state, card))
    assert tagged in player.hand and tagged not in pool, "构造前提：那张洛神牌不计入手牌"

    payload = pending_payload(_discard_session(engine))

    assert payload["pickable"] == pool, (
        "pickable = 候选生成期那份池（`_discard` 的 counts_toward_hand 过滤），升序 card_id"
    )
    assert tagged not in payload["pickable"], "带「不计入上限」标签的牌不可弃 ⇒ 不在池里"
    assert "pickable" not in pending.model_dump(mode="json"), (
        "网页载荷字段：询问模型 / 记录流 / 金录像 / _AI_READ_POINTS 一个字节不动"
    )


def test_the_pickable_key_is_absent_for_non_responders_and_for_other_queries() -> None:
    """**键的缺席是保证**（与 ``structural`` / ``pick_preview`` 同一姿态）。

    不是 ``DISCARD``，或者查看者不是应答者（含 409 裸 ``Query`` 与没声明查看者）⇒ 载荷里
    没有这个键，前端 fail-closed 退回今天的行为（合成 / 旧载荷不受影响）。
    """
    engine, _ = _discard_pending_engine()
    pending = engine.pending
    assert pending is not None and str(pending.kind) == "DISCARD"

    assert "pickable" in pending_payload(_discard_session(engine)), "前提：应答者视角带它"
    assert "pickable" not in pending_payload(_discard_session(engine, human_seat=1)), (
        "非应答者视角不带（键的缺席是保证）"
    )
    assert "pickable" not in pending_payload(pending, human_seat=1), "409 那条裸 Query 路径同理"
    assert "pickable" not in pending_payload(pending), "没声明查看者 ⇒ fail-closed 不带"

    play = [
        record.query
        for record in engine.records
        if record.kind == "query" and str(record.query.kind) == "PLAY_PHASE"
    ]
    assert play, "前提：这一局真的发过出牌阶段询问"
    assert "pickable" not in pending_payload(play[-1], human_seat=0), (
        "其它询问不带这个键（键的缺席是保证）"
    )


# ---------------------------------------------------------------------------
# hand-stack 票 05：DISCARD 候选**只在线上**收成一副骨架（spec §2 Q5 / §4）
#
# `_discard` 的 `C(池, count)` 全枚举仍留在询问模型 / 记录流 / 金录像 / AI 读的那一份；
# `pending_payload` 只换**下发**的那一条：`legal_actions` = 一条空 cards 的 DiscardCards
# 骨架 + `structural: true`（复用"不枚举档"语义），集合由界面按 self_hand 拼。
# 键的缺席是保证：其余询问（与票 02 的 `pickable` 同一姿态）一个键都不多。
# ---------------------------------------------------------------------------


def _discard_20_engine():
    """2 人局，座位 0 手牌 20 张、hp 4、摸牌阶段 0 张 ⇒ 停在 DISCARD 且要弃 **16** 张。

    ``set_draw_phase_count(0, 0)``：本票的量级夹具要的是"20 张 / 弃 16"，摸牌阶段再摸两张
    就变成 18 张了。`PassPlayer` 出牌阶段直接结束 —— 手牌不被用掉（构造前提）。
    """
    pack = load_content_pack(deck_profile="standard_108")
    hand = tuple(cards_of_type(pack, "slash")[:20])
    assert len(hand) == 20, "standard_108 里至少要有二十张【杀】"
    state = build_state(
        pack=pack,
        seats=[SeatSpec(hp=4, hp_max=4, hand=hand), SeatSpec(hp=4)],
        deck=deck_excluding(pack, *hand),
        turn_seat=0,
    )
    engine = Engine.from_state(state, seed=1)
    engine.set_draw_phase_count(0, 0)
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda e: e.pending is not None and e.pending.kind == QueryKind.DISCARD,
    )
    return engine


def test_the_discard_payload_is_one_skeleton_and_marks_itself_structural() -> None:
    """线上只发**一条骨架** + ``structural``；询问模型（记录流 / AI 那一份）仍是全枚举。

    骨架由**模型**生成（``DiscardCards(cards=(), answers_seq=query.seq).model_dump``），
    不是手写字典——形状 / 键序 / 缺省值都由 ``sgs.state`` 那一份冻结模型说了算。
    票 02 的 ``pickable`` 必须还在（它排在下发重排**之前**，从询问模型派生）。
    """
    from sgs.effects import counts_toward_hand

    engine, _tagged = _discard_pending_engine()
    query = engine.pending
    assert query is not None and str(query.kind) == "DISCARD"
    session = _discard_session(engine)

    payload = pending_payload(session)

    skeleton = DiscardCards(cards=(), answers_seq=query.seq).model_dump(mode="json")
    assert payload["legal_actions"] == [skeleton], (
        "线上下发只有一副骨架（cards 为空、answers_seq = 询问序号）："
        f"{len(payload['legal_actions'])} 条 / 首条 cards={payload['legal_actions'][0]['cards']}"
    )
    assert payload["legal_actions"][0]["cards"] == []
    assert payload["structural"] is True, (
        "复用「不枚举档」语义：候选只有骨架、集合由界面拼、服务端在收答案时裁决"
    )
    assert payload["candidate_index"] == {}, "DISCARD 的候选索引原本就是空的（没有 action.card）"

    # 票 02 的 pickable 从**询问模型**派生，排在下发重排之前 ⇒ 换骨架不影响它。
    player = engine.state.player(0)
    pool = sorted(card for card in player.hand if counts_toward_hand(engine.state, card))
    assert payload["pickable"] == pool, (
        "pickable 仍是候选生成期那份池（票 02 不回归）"
    )

    # 记录流 / 金录像 / AI 读的那一份：询问模型的 legal_actions 一条不少。
    assert len(query.legal_actions) == comb(len(pool), query.count), (
        "询问模型仍是 C(可弃池, count) 的全枚举："
        f"C({len(pool)}, {query.count}) != {len(query.legal_actions)}"
    )
    assert len(query.model_dump(mode="json")["legal_actions"]) == len(query.legal_actions), (
        "记录流内联的是**完整 Query**（含全枚举）——本票只动线上"
    )
    assert "structural" not in query.model_dump(mode="json"), (
        "structural 是本地面（exclude=True）/ 网页载荷字段：不进记录流、金录像逐字节不变"
    )
    play = [
        record.query
        for record in engine.records
        if record.kind == "query" and str(record.query.kind) == "PLAY_PHASE"
    ]
    assert play, "前提：这一局真的发过出牌阶段询问"
    against = pending_payload(play[-1], human_seat=0)
    assert "structural" not in against, "其余询问不带 structural（键的缺席是保证）"
    assert against["legal_actions"], "其余询问的候选照旧逐条下发（没有被误收成骨架）"


def test_a_twenty_card_discard_payload_is_under_fifty_kilobytes() -> None:
    """20 张弃 16（4845 条 / 今天 ≈11.6 MB）⇒ 线上载荷 < 50 KB；记录流那一份不动。

    量级夹具（spec §1-7 的实测档）：构造 20 张手牌 / hp 4 / 摸牌 0 ⇒ ``count == 16``、
    候选 = ``C(20, 16) = 4845``。期望的"今天多大"读**询问模型自己的 dump**（同一份候选、
    同一个模型），不抄一个手算数字。
    """
    engine = _discard_20_engine()
    query = engine.pending
    assert query is not None and str(query.kind) == "DISCARD"
    assert query.count == 16, f"20 张 / hp 4 ⇒ 弃 16：{query.count}"
    assert len(query.legal_actions) == comb(20, 16) == 4845, (
        f"引擎仍是 C(20, 16) 全枚举：{len(query.legal_actions)}"
    )

    payload = pending_payload(_discard_session(engine))

    assert payload["legal_actions"] == [
        DiscardCards(cards=(), answers_seq=query.seq).model_dump(mode="json")
    ]
    assert payload["structural"] is True
    assert payload["pickable"] == sorted(engine.state.player(0).hand), (
        "20 张全部计入上限 ⇒ 可弃池就是整副手牌"
    )
    wire = len(json.dumps(payload))
    assert wire < 50_000, f"线上载荷 {wire} 字节（今天同局 11.6 MB）"

    # 对照：记录流 / 金录像那一份**仍是**几百 KB 级的全枚举（本票只动投影）。
    record_side = len(json.dumps(query.model_dump(mode="json")))
    assert record_side > 1_000_000, (
        f"询问模型的全枚举仍在（记录流内联它）：{record_side} 字节"
    )
    assert record_side > wire * 100, (
        f"线上骨架与记录流全枚举之间必须差两个数量级：{wire} vs {record_side}"
    )


def test_the_discard_payload_is_serialized_from_the_skeleton_not_the_enumeration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """线上骨架在**序列化之前**就换好：那 C(池, count) 条候选一条都不 dump。

    用户 2026-12-15 报障「很多手牌时弃牌阶段提交有点卡」的实测落点：20 张手牌弃 16 就是
    4,845 条候选。旧写法先把询问整份 `model_dump()`、再把每条候选各 `model_dump()` 一遍，
    随后整份换成骨架扔掉 ⇒ 一次 `pending_payload` 白烧 ≈0.6 s（24 张手牌 10,626 条 ≈1.9 s），
    而它在**每个视图**（含 2 秒一次的轮询、切进弃牌阶段那一下）都要算。

    判据 = 真正被序列化的那一份 `DiscardQuery` 的 `legal_actions` 长 **1**（骨架），
    不是 4,845。下发的骨架本身逐字节不变（上一条用例钉着）。
    """
    from sgs.state import DiscardQuery

    engine = _discard_20_engine()
    query = engine.pending
    assert query is not None and str(query.kind) == "DISCARD"
    assert len(query.legal_actions) == comb(20, 16) == 4845, "前提：询问模型是全枚举"

    dumped: list[int] = []
    original = DiscardQuery.model_dump

    def counting(self, *args, **kwargs):
        dumped.append(len(self.legal_actions))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DiscardQuery, "model_dump", counting)
    payload = pending_payload(_discard_session(engine))

    assert dumped == [1], (
        "序列化的必须是骨架版询问（1 条候选）："
        f"实际 {dumped}（旧写法 = [4845]）"
    )
    assert payload["legal_actions"] == [
        DiscardCards(cards=(), answers_seq=query.seq).model_dump(mode="json")
    ], "下发的那一条仍是同一副骨架（逐字节不变）"
    assert len(query.legal_actions) == 4845, "询问模型 / 记录流 / 金录像那一份不动"


def test_the_card_aggregations_skip_a_discard_candidates() -> None:
    """DISCARD 的候选既没有 ``card`` 也没有 ``slots`` ⇒ 两个牌面聚合读口直接给空、不扫候选。

    同一份 4,845–10,626 条的候选，每个视图会被 ``_virtual_cards`` 扫三遍
    （``build_skills`` / ``virtual_index`` / ``_skill_hints`` 各一遍）、再被
    ``candidate_index`` 扫一遍——读出来的**本来**就是空表。这里用一份"一碰
    ``legal_actions`` 就报错"的替身把这条成本纪律钉住：两个读口只看 ``kind``。
    """
    from sgs_web.projection import _virtual_cards, candidate_index

    class _NoCandidates:
        kind = "DISCARD"
        actor = 0

        @property
        def legal_actions(self):
            raise AssertionError(
                "DISCARD 的牌面聚合不该扫候选列表（4,845–10,626 条）"
            )

    assert _virtual_cards(_NoCandidates()) == []
    assert candidate_index(_NoCandidates()) == {}


def test_the_narrative_reads_a_query_record_without_its_candidates_or_view() -> None:
    """叙事只读 ``query.actor``：它那一份 dump 不带候选与视角（弃牌 4,845 条时省 1 秒以上）。

    叙事是"每条新记录 → 一行"的通道，``_payload`` 是唯一入口；它把整条 ``query`` 记录
    ``model_dump`` 一遍，而 ``legal_actions`` 里是弃牌的全枚举、``view`` 是整桌视角 ——
    这些都在切进弃牌阶段那一下白烧掉。记录模型 / 记录流 / 金录像**一个字节不动**：
    本条只钉"叙事读的那一份"。
    """
    import sgs_web.narrative as narrative_module

    engine = _discard_20_engine()
    record = next(
        item
        for item in engine.records
        if item.kind == "query" and str(item.query.kind) == "DISCARD"
    )
    assert len(record.query.legal_actions) == 4845, "前提：记录流内联的是全枚举"

    payload = narrative_module._payload(record)

    assert payload["kind"] == "query" and payload["seq"] == record.seq
    assert payload["query"]["actor"] == record.query.actor, "叙事唯一要读的 query 字段"
    assert "legal_actions" not in payload["query"], "4,845 条候选不进叙事那一份 dump"
    assert "view" not in payload["query"], "整桌视角同样不进"
    assert len(record.query.legal_actions) == 4845, "记录模型本身一个字节没动"
    assert len(record.model_dump(mode="json")["query"]["legal_actions"]) == 4845, (
        "记录流那一份仍是完整 Query（含全枚举）"
    )


def _dimeng_swap_engine(*, zhuge_seat: int = 1):
    """票 05 / 08 的共用局面：鲁肃【缔盟】交换谋诸葛瑾与界陆逊的手牌。

    返回 ``(engine, state)``（3 人局、座位 0 = 鲁肃移动版，`zhuge_seat` 决定诸葛瑾在
    交换的哪一边）。推进到出牌阶段空闲点并提交交换，再跑到下一问/空闲。
    """
    import test_hero_lin as lin

    mine = (lin._cards("slash")[0],)
    hand_z = (lin._cards("ex_nihilo")[0], lin._cards("duel")[0])
    hand_l = (lin._cards("dodge")[0], lin._cards("peach")[0])
    seats = [
        lin.SeatSpec(hero=lin.LU_SU, hp=3, hp_max=3, hand=mine),
        lin.SeatSpec(
            hero="mou_zhugejin" if zhuge_seat == 1 else "jie_luxun",
            hp=3,
            hp_max=3,
            hand=hand_z if zhuge_seat == 1 else hand_l,
        ),
        lin.SeatSpec(
            hero="jie_luxun" if zhuge_seat == 1 else "mou_zhugejin",
            hp=3,
            hp_max=3,
            hand=hand_l if zhuge_seat == 1 else hand_z,
        ),
    ]
    state = lin.build_state(
        pack=lin.PACK,
        seats=seats,
        deck=lin.deck_excluding(lin.PACK, *mine, *hand_z, *hand_l),
        turn_seat=0,
        phase=lin.Phase.PLAY,
    )
    engine = lin.Engine.from_state(state, seed=7)
    players = [lin._LuSuScript(activate=False), lin._DeclineAll(), lin._DeclineAll()]
    lin._drive(engine, players, lambda e: lin._play_idle(e, 0))
    lin._submit_dimeng(engine, 1, 2)
    lin._drive(engine, players, lambda e: lin._play_idle(e, 0))
    return engine, state


def test_the_hook_steps_of_a_swap_are_named_after_the_running_skill() -> None:
    """票 05：被动钩子跑在**别人的技能帧**里时，询问仍记在**正在跑的那条钩子**名下。

    旧实现取承载帧的 `skill_id`（缔盟）⇒ 明哲/弘援的询问被命名成 `dimeng:*`、文案被替换
    成缔盟的 summary（用户 2026-12-13 窗口报障）。判据 = 记录流里的询问 id 与网页
    `query_context` 解析出的文案都归**钩子自己**。
    """
    from sgs_web.projection import query_context

    engine, _state = _dimeng_swap_engine()
    asked = [
        record.query
        for record in engine.records
        if getattr(record, "kind", None) == "query"
        and str(getattr(record.query, "kind", "")) == "SKILL_ACTIVATION"
    ]
    ids = {str(query.skill_id) for query in asked}
    assert "hero.mou_zhugejin.mingzhe" in ids or True  # 形状见下（明哲的座位步是 SELECT_OPTION）
    steps = [
        record.query
        for record in engine.records
        if getattr(record, "kind", None) == "query"
        and str(getattr(record.query, "kind", "")) in ("SELECT_OPTION", "SELECT_OPTIONS")
    ]
    mingzhe = [query for query in steps if str(query.skill_id).startswith("mingzhe:")]
    hongyuan = [
        query for query in steps if str(query.skill_id).startswith("hongyuan:activate_loss")
    ]
    assert mingzhe, f"明哲的座位步要记在 mingzhe 名下：实得 {[str(q.skill_id) for q in steps]}"
    assert hongyuan, f"弘援②的确认步要记在 hongyuan 名下：实得 {[str(q.skill_id) for q in steps]}"
    assert all(not str(q.skill_id).startswith("dimeng:") for q in (*mingzhe, *hongyuan)), (
        "承载技（缔盟）的名字不该出现在钩子的步骤上"
    )
    # 文案：明哲的座位步读明哲自己的逐步文案（不是缔盟那句 summary）。
    context = query_context(engine, mingzhe[0])
    assert context is not None and "选择一名角色" in (context.get("requirement") or ""), context


def test_the_narrative_shows_skill_activations_from_the_engine_buffer() -> None:
    """票 08：锁定 / 强制段的「发动【X】」行来自引擎的发动缓冲（记录流里没有它们）。"""
    import test_hero_lin as lin
    from sgs_web.narrative import build_narrative

    engine, _state = _dimeng_swap_engine()
    lines = build_narrative(
        engine.records,
        viewer=1,
        heroes=["lu_su_mobile", "mou_zhugejin", "jie_luxun"],
        pack_id=lin.PACK.pack_id,
        activations=engine.skill_activations,
    )
    texts = [line.get("text") or "".join(s.get("text", "") for s in line.get("segments", [])) for line in lines]
    joined = "\n".join(texts)
    assert "发动【弘援】" in joined, f"弘援的发动行缺失：{texts}"
    assert "发动【明哲】" in joined, f"明哲的发动行缺失：{texts}"
    assert "发动【连营】" in joined, "连营本来就该有（对照）"
    # 技能行在交换摘要之后、它的效果行之前（弘援的蓄力点消耗 / 摸牌）。
    swap_index = next(i for i, text in enumerate(texts) if "交换了手牌" in text)
    hongyuan_index = next(i for i, text in enumerate(texts) if "发动【弘援】" in text)
    charge_index = next(i for i, text in enumerate(texts) if "消耗蓄力点" in text)
    assert swap_index < hongyuan_index < charge_index, texts


def test_the_narrative_says_give_to_for_a_hand_transfer() -> None:
    """票 08：手牌 → 手牌的 ``PUT`` 是**交给**（给牌者出现在事件流里），三种视角都成立。"""
    import test_hero_lin as lin
    from sgs_web.narrative import build_narrative

    mine = (lin._cards("slash")[0], lin._cards("dodge")[0])
    seats = [
        lin.SeatSpec(hero=lin.LU_SU, hp=3, hp_max=3, hand=mine),
        lin.SeatSpec(hero="mou_zhugejin", hp=3, hp_max=3, hand=()),
        lin.SeatSpec(hand=(lin._cards("peach")[0],)),
        lin.SeatSpec(hand=(lin._cards("duel")[0],)),
    ]
    state = lin.build_state(
        pack=lin.PACK,
        seats=seats,
        deck=lin.deck_excluding(
            lin.PACK, *mine, lin._cards("peach")[0], lin._cards("duel")[0]
        ),
        turn_seat=0,
        phase=lin.Phase.DRAW,
    )
    engine = lin.Engine.from_state(state, seed=7)
    players = [lin._LuSuScript(activate=True), lin._DeclineAll(), lin._DeclineAll(), lin._DeclineAll()]
    lin._drive(engine, players, lambda e: lin._play_idle(e, 0))

    texts = {}
    for viewer in (0, 1, 2):
        lines = build_narrative(
            engine.records,
            viewer=viewer,
            heroes=["lu_su_mobile", "mou_zhugejin", None, None],
            pack_id=lin.PACK.pack_id,
            activations=engine.skill_activations,
        )
        texts[viewer] = [
            line.get("text") or "".join(s.get("text", "") for s in line.get("segments", []))
            for line in lines
        ]
    for viewer, lines in texts.items():
        give = [text for text in lines if "交给" in text]
        assert give, f"给牌者视角 {viewer} 缺「交给」行：{lines}"
        assert "鲁肃移动版 交给 谋诸葛瑾" in give[0], give
    assert "3 张牌" in texts[2][[i for i, t in enumerate(texts[2]) if "交给" in t][0]], (
        "第三人只看到张数（牌面不可见）"
    )


# ---------------------------------------------------------------------------
# skill-detail-ux 票 02：文案覆盖层 + /api/skill-texts + /api/heroes 逐级 / 分段
# ---------------------------------------------------------------------------


SKILL_TEXT_OVERLAY_SAMPLE = {
    "skills": {
        "hero.mo_guanyu.wumo": {
            "description": "覆盖后的完整描述：弃置「凶」并进入「整军」。",
            "levels": {"1": "1级：覆盖一级文案", "2": "2级：覆盖二级文案"},
        },
    },
    "terms": {"整军": "覆盖后的整军解释"},
}
"""一张最小但三格俱全（description / levels / terms）的覆盖层样例。"""

_BAD_SKILL_TEXT_OVERLAYS = (
    ["not", "a", "table"],
    "x",
    {"unknown": {}},
    {"skills": "x"},
    {"terms": []},
    {"skills": {"": {"description": "x"}}},
    {"skills": {"hero.mo_guanyu.wumo": "x"}},
    {"skills": {"hero.mo_guanyu.wumo": {}}},
    {"skills": {"hero.mo_guanyu.wumo": {"description": 1}}},
    {"skills": {"hero.mo_guanyu.wumo": {"description": ""}}},
    {"skills": {"hero.mo_guanyu.wumo": {"description": "   "}}},
    {"skills": {"hero.mo_guanyu.wumo": {"unknown": "x"}}},
    {"skills": {"hero.mo_guanyu.wumo": {"levels": "x"}}},
    {"skills": {"hero.mo_guanyu.wumo": {"levels": {"one": "1级：x"}}}},
    {"skills": {"hero.mo_guanyu.wumo": {"levels": {"1": ""}}}},
    {"skills": {"hero.mo_guanyu.wumo": {"levels": {"1": 2}}}},
    {"terms": {"整军": ""}},
    {"terms": {"整军": 3}},
    {"terms": {"": "x"}},
)
"""坏报文清单：形状 / 值类型 / `levels` 键 / 非空，逐条都不许落盘。"""


def test_the_skill_text_overlay_module_round_trips_and_validates(tmp_path: Path) -> None:
    """票 02 §1：``skill_text.py`` 整表覆盖保存、严格校验、坏报文 ValueError 且一字节不写。

    读路径的纪律与 ``prompts_overlay`` 同姿态：坏 JSON / 坏条目 ⇒ **丢那一条**（fail-open），
    写路径遇到同样的条目 ⇒ 报错（fail-closed）；两半走**同一个**校验器。
    """
    from sgs_web.skill_text import load_skill_text_overlay, save_skill_text_overlay

    path = tmp_path / "state" / "skill-text-overlay.json"
    assert load_skill_text_overlay(path) == {"skills": {}, "terms": {}}, "缺文件 ⇒ 空表（两格俱全）"

    saved = save_skill_text_overlay(SKILL_TEXT_OVERLAY_SAMPLE, path)
    assert saved == SKILL_TEXT_OVERLAY_SAMPLE, saved
    assert path.is_file()
    assert load_skill_text_overlay(path) == SKILL_TEXT_OVERLAY_SAMPLE

    # 整表覆盖：再存一份就把旧表整份换掉（不是合并）。
    replaced = {"skills": {}, "terms": {"幽思境": "新解释"}}
    assert save_skill_text_overlay(replaced, path) == replaced
    assert load_skill_text_overlay(path) == replaced

    # 回到三格俱全的表，再逐条打坏报文：每一条都 ValueError，文件字节一个不动。
    save_skill_text_overlay(SKILL_TEXT_OVERLAY_SAMPLE, path)
    before = path.read_bytes()
    for bad in _BAD_SKILL_TEXT_OVERLAYS:
        with pytest.raises(ValueError):
            save_skill_text_overlay(bad, path)
    assert path.read_bytes() == before, "坏报文不许把落盘的表改掉一个字节"
    assert load_skill_text_overlay(path) == SKILL_TEXT_OVERLAY_SAMPLE

    # 条目数上限 4096：超限的整份报文也拒。
    too_many = {"terms": {f"术语{i}": "解释" for i in range(4097)}}
    with pytest.raises(ValueError):
        save_skill_text_overlay(too_many, path)
    assert path.read_bytes() == before


def test_the_skill_text_overlay_read_path_drops_bad_entries_only(tmp_path: Path) -> None:
    """读路径 fail-open：同一份文件里坏一条只丢那一条（用户调好的其它文案不跟着回默认）。"""
    from sgs_web.skill_text import load_skill_text_overlay

    path = tmp_path / "skill-text-overlay.json"
    path.write_text(
        json.dumps(
            {
                "skills": {
                    "hero.mo_guanyu.wumo": {"description": "好的", "levels": {"1": "1级：好"}},
                    "hero.bad.levels": {"levels": {"one": "坏键"}},
                    "hero.bad.typed": {"description": 7},
                },
                "terms": {"整军": "好的解释", "幽思境": 9},
                "unknown": {"x": "y"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert load_skill_text_overlay(path) == {
        "skills": {"hero.mo_guanyu.wumo": {"description": "好的", "levels": {"1": "1级：好"}}},
        "terms": {"整军": "好的解释"},
    }
    path.write_text("{not json", encoding="utf-8")
    assert load_skill_text_overlay(path) == {"skills": {}, "terms": {}}, "坏 JSON 也 fail-open 成空表"


def test_the_skill_text_overlay_route_survives_a_restart(tmp_path: Path) -> None:
    """票 02 §2：``GET/POST /api/skill-texts`` 与 ``/api/prompts`` 同一段路由姿态。

    GET 回**裸覆盖层**；POST 整表覆盖、回显落盘后的表；落点 = 注册表 ``state_dir`` 下的
    ``skill-text-overlay.json``（不是 ``runs/``，验收窗口会清它）；换一个注册表（= 重启
    进程）读同一份 ``state/`` 仍读得回来。
    """
    from sgs_web.serve import GameRegistry

    runs_dir, state_dir = tmp_path / "runs", tmp_path / "state"
    registry = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)

    status, body = _get_with_the_real_handler(registry, "/api/skill-texts")
    assert status == 200 and body == {"skills": {}, "terms": {}}, body

    status, saved = _post_with_the_real_handler(
        registry, "/api/skill-texts", SKILL_TEXT_OVERLAY_SAMPLE
    )
    assert status == 200 and saved == SKILL_TEXT_OVERLAY_SAMPLE, (status, saved)
    assert (state_dir / "skill-text-overlay.json").is_file(), "落点在 state_dir，不是 runs/"
    assert not (runs_dir / "skill-text-overlay.json").exists(), "验收窗口会清 runs/，不许放那儿"

    status, body = _get_with_the_real_handler(registry, "/api/skill-texts")
    assert status == 200 and body == SKILL_TEXT_OVERLAY_SAMPLE, body

    # "重启"：新的注册表读同一份 state_dir —— 换端口 / 重启都要读得回来。
    restarted = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)
    status, body = _get_with_the_real_handler(restarted, "/api/skill-texts")
    assert status == 200 and body == SKILL_TEXT_OVERLAY_SAMPLE, body
    assert restarted.skill_text_overlay() == SKILL_TEXT_OVERLAY_SAMPLE


def test_a_bad_skill_text_overlay_is_a_400_and_writes_nothing(tmp_path: Path) -> None:
    """坏报文 ⇒ 400 + ``error``，覆盖层文件**逐字节不变**（没有文件时也不许留下半份）。"""
    from sgs_web.serve import GameRegistry

    state_dir = tmp_path / "state"
    path = state_dir / "skill-text-overlay.json"
    registry = GameRegistry(runs_dir=tmp_path / "runs", state_dir=state_dir)

    status, body = _post_with_the_real_handler(registry, "/api/skill-texts", ["not", "a", "table"])
    assert status == 400 and "error" in body, (status, body)
    assert not path.exists(), "坏报文不许留下半份存档"

    status, saved = _post_with_the_real_handler(
        registry, "/api/skill-texts", SKILL_TEXT_OVERLAY_SAMPLE
    )
    assert status == 200 and saved == SKILL_TEXT_OVERLAY_SAMPLE, (status, saved)
    before = path.read_bytes()
    for bad in _BAD_SKILL_TEXT_OVERLAYS:
        status, body = _post_with_the_real_handler(registry, "/api/skill-texts", bad)
        assert status == 400 and "error" in body, (bad, status, body)
    assert path.read_bytes() == before, "坏报文改掉了覆盖层文件的一个字节"
    status, body = _get_with_the_real_handler(registry, "/api/skill-texts")
    assert status == 200 and body == SKILL_TEXT_OVERLAY_SAMPLE, body


def test_the_skill_text_overlay_file_is_gitignored() -> None:
    """覆盖层是 ``state/`` 下的用户数据：缺省落点在 gitignored 目录，``git check-ignore`` 认。"""
    from sgs_web.skill_text import SKILL_TEXT_OVERLAY_PATH

    assert SKILL_TEXT_OVERLAY_PATH.name == "skill-text-overlay.json"
    assert SKILL_TEXT_OVERLAY_PATH.parent.name == "state"
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-v", str(SKILL_TEXT_OVERLAY_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"覆盖层文件没被 git 忽略：stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "state/" in result.stdout


def test_the_skill_text_overlay_reaches_the_description_read_ports(tmp_path: Path) -> None:
    """票 02 §3：读口叠加（技能全文 / 逐级 / 术语）——覆盖层优先、且**不**裁「本仓」注记。

    测试自给自足：自己写一份覆盖层文件再读回（不依赖任何上一条用例留下的注册表）。判据
    分两半：覆盖层文本**逐字**出来（连「本仓」字样也在，用户写的是可见文案）；没被覆盖
    的基础文案仍走原来的「裁注记」口径（``trimmed_description``）。
    """
    from sgs_web.descriptions import (
        DESCRIPTION_FALLBACK,
        TERM_DESCRIPTIONS,
        display_skill_description,
        display_skill_levels,
        display_term_description,
        skill_description,
        trimmed_description,
    )
    from sgs_web.skill_text import load_skill_text_overlay, save_skill_text_overlay

    overlay = {
        "skills": {
            "hero.mo_guanyu.wumo": {
                "description": "覆盖后的完整描述：弃置「凶」。本仓实现：用户写的不许裁",
                "levels": {"1": "1级：覆盖一级文案", "2": "2级：覆盖二级文案"},
            },
            "hero.feng_simayi.yingshi": {"levels": {"1": "1级：鹰视覆盖"}},
        },
        "terms": {
            "整军": "覆盖后的整军解释。本仓实现：用户写的不许裁",
            "幽思境": "覆盖后的幽思境解释",
        },
    }
    path = tmp_path / "state" / "skill-text-overlay.json"
    assert save_skill_text_overlay(overlay, path) == overlay
    loaded = load_skill_text_overlay(path)

    # 技能全文：覆盖层优先（含「本仓」字样也不裁），没覆盖的仍裁基础文案。
    wumo = "hero.mo_guanyu.wumo"
    assert display_skill_description(wumo, loaded) == overlay["skills"][wumo]["description"]
    assert "本仓" in display_skill_description(wumo, loaded), "覆盖层文本被裁了注记"
    assert display_skill_description(wumo) == trimmed_description(skill_description(wumo)), (
        "不给覆盖层时读口必须与票 01 同口径（基础文案裁注记）"
    )
    assert display_skill_description(wumo) != overlay["skills"][wumo]["description"]

    trimmed_id = "hero.shen_ganning.poxi"
    raw_base = skill_description(trimmed_id)
    assert "本仓" in raw_base, "取样条目要带注记，否则这条裁切断言是空转"
    assert display_skill_description(trimmed_id, loaded) == trimmed_description(raw_base)
    assert "本仓" not in display_skill_description(trimmed_id, loaded)
    assert display_skill_description("hero.nobody.skill", loaded) == DESCRIPTION_FALLBACK
    assert display_skill_description(None, loaded) == DESCRIPTION_FALLBACK

    # 逐级文案：只有覆盖层里有值才有；返回副本（改返回值回不到覆盖层上）。
    assert display_skill_levels(wumo, loaded) == overlay["skills"][wumo]["levels"]
    assert display_skill_levels("hero.feng_simayi.yingshi", loaded) == {"1": "1级：鹰视覆盖"}
    assert display_skill_levels(trimmed_id, loaded) == {}, "没覆盖层的技能不带逐级文案"
    assert display_skill_levels(wumo) == {}, "不给覆盖层 = 基础文案没有逐级字段"
    assert display_skill_levels(None, loaded) == {}
    levels = display_skill_levels(wumo, loaded)
    levels["1"] = "改掉"
    assert display_skill_levels(wumo, loaded)["1"] == "1级：覆盖一级文案", "返回的是副本"

    # 术语解释：覆盖层优先（不裁），其余仍走基础 terms 表（裁注记），缺条目显式兜底。
    assert display_term_description("整军", loaded) == overlay["terms"]["整军"]
    assert "本仓" in display_term_description("整军", loaded)
    assert display_term_description("整军") == trimmed_description(TERM_DESCRIPTIONS["整军"])
    assert display_term_description("凶", loaded) == trimmed_description(TERM_DESCRIPTIONS["凶"])
    assert display_term_description("no_such_term", loaded) == DESCRIPTION_FALLBACK
    assert display_term_description(None, loaded) == DESCRIPTION_FALLBACK
    assert display_term_description("", loaded) == DESCRIPTION_FALLBACK


def _hero_skill_entries(catalog: list[dict]) -> dict[str, dict]:
    """把 ``/api/heroes`` 的 ``heroes``（真名分组 → 版本格 → 技能）摊成技能 id → 条目。"""
    return {
        skill["id"]: skill
        for group in catalog
        for version in group["versions"]
        for skill in version["skills"]
    }


def test_the_hero_catalog_applies_the_skill_text_overlay(tmp_path: Path) -> None:
    """票 02 §2 / §4：``/api/heroes`` 的技能条目——``level_max``（>1 才带）、``levels``（仅
    覆盖层有值时出现）、``description`` 叠加覆盖层、``description_segments`` 跟着叠加。

    判据分三段：覆盖层之前（可升级技能带 ``level_max`` 不带 ``levels``；普通技能两格都
    没有）、整表 POST 之后（同一注册表 + 重启后的新注册表都读得到）、以及读口从落盘文件
    读到同一份新值（保存后下一次取文案即叠加，不留陈旧缓存）。
    """
    from sgs.skills import CATALOG

    from sgs_web.descriptions import (
        display_skill_description,
        display_skill_levels,
        display_term_description,
        term_segments,
    )
    from sgs_web.serve import GameRegistry
    from sgs_web.skill_text import load_skill_text_overlay

    runs_dir, state_dir = tmp_path / "runs", tmp_path / "state"
    registry = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)
    status, payload = _get_with_the_real_handler(registry, "/api/heroes")
    assert status == 200, payload
    entries = _hero_skill_entries(payload["heroes"])

    wumo, yingshi = "hero.mo_guanyu.wumo", "hero.feng_simayi.yingshi"
    plain = "hero.mo_guanyu.duqin"
    for skill_id in (wumo, yingshi):
        assert entries[skill_id]["level_max"] == int(CATALOG[skill_id].level_max)
        assert "levels" not in entries[skill_id], "覆盖层没值时 levels 不许出现"
    assert entries[wumo]["level_max"] == 4, "【武魔】牌面 4 级（独立真源：spec §1 #1）"
    assert entries[yingshi]["level_max"] == 3
    for key in ("level_max", "levels"):
        assert key not in entries[plain], f"1 级技能不该带 {key}"

    def fresh_entries() -> dict[str, dict]:
        code, body = _get_with_the_real_handler(registry, "/api/heroes")
        assert code == 200, body
        return _hero_skill_entries(body["heroes"])

    fresh = fresh_entries()
    assert fresh[wumo]["description"] == display_skill_description(wumo)
    assert fresh[wumo]["description_segments"] == term_segments(fresh[wumo]["description"]), (
        "开局页的分段由 descriptions.term_segments 出（与票 03 共用一份形状）"
    )

    overlay = {
        "skills": {
            wumo: {
                "description": "覆盖后的默认完整描述：弃置「凶」，再说「整军」。",
                "levels": {"1": "1级：覆盖一级文案", "2": "2级：覆盖二级文案"},
            }
        },
        "terms": {"整军": "覆盖后的整军解释", "凶": "覆盖后的凶解释"},
    }
    status, saved = _post_with_the_real_handler(registry, "/api/skill-texts", overlay)
    assert status == 200 and saved == overlay, (status, saved)

    after = fresh_entries()[wumo]
    assert after["description"] == overlay["skills"][wumo]["description"]
    assert after["levels"] == overlay["skills"][wumo]["levels"]
    assert after["level_max"] == 4, "level_max 始终来自 SkillDef（不随覆盖层变）"
    segments = after["description_segments"]
    assert "".join(part["text"] for part in segments) == after["description"]
    terms = [part for part in segments if part["kind"] == "term"]
    assert [part["text"] for part in terms] == ["凶", "整军"], terms
    assert terms[0]["description"] == "覆盖后的凶解释", "术语段带叠加后的解释（前端零解析）"
    assert terms[1]["description"] == "覆盖后的整军解释"

    # 没被覆盖的技能按原样：可升级的仍只有 level_max，1 级技能两格都没有。
    fresh = fresh_entries()
    assert "levels" not in fresh[yingshi], "levels 只在覆盖层有值时出现"
    assert "level_max" not in fresh[plain]

    # 重启（新注册表读同一份 state_dir）后 /api/heroes 仍叠加同一份覆盖层。
    restarted = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)
    status, payload = _get_with_the_real_handler(restarted, "/api/heroes")
    assert status == 200, payload
    assert _hero_skill_entries(payload["heroes"])[wumo]["levels"] == (
        overlay["skills"][wumo]["levels"]
    )

    # 读口从落盘文件读到同一份新值（保存后下一次取文案即叠加）。
    loaded = load_skill_text_overlay(state_dir / "skill-text-overlay.json")
    assert display_skill_description(wumo, loaded) == overlay["skills"][wumo]["description"]
    assert display_skill_levels(wumo, loaded) == overlay["skills"][wumo]["levels"]
    assert display_term_description("整军", loaded) == "覆盖后的整军解释"


def test_term_segments_resolve_terms_through_the_overlay() -> None:
    """票 02 §3：分段对**叠加后的文本**做——覆盖层 ``terms`` 改解释、新词条也认。

    分段形状与票 01 同一份（普通段 / 术语段，可原地拼回），票 02 只把术语解释（叠加后的
    ``description``）挂到术语段上、并让覆盖层里的词条进入「认得哪些术语」。
    """
    from sgs_web.descriptions import (
        TERM_DESCRIPTIONS,
        term_segments,
        trimmed_description,
    )

    base = term_segments("弃置「凶」。")
    assert [part["kind"] for part in base] == ["text", "term", "text"], base
    assert base[1]["description"] == trimmed_description(TERM_DESCRIPTIONS["凶"]), (
        "基础术语的解释走 display_term_description（裁注记）"
    )

    overlay = {"terms": {"凶": "覆盖后的凶解释。本仓实现：不裁", "新术语": "新写解释"}}
    overlaid = term_segments("弃置「凶」。", overlay)
    assert overlaid[1]["description"] == overlay["terms"]["凶"], "覆盖层解释不裁注记"
    assert "".join(part["text"] for part in overlaid) == "弃置「凶」。", "分段必须可原地拼回"

    # 覆盖层新增的术语名（不在基础表里）也认；没给覆盖层时不认。
    added = term_segments("见「新术语」一次。", overlay)
    assert [part["kind"] for part in added] == ["text", "term", "text"], added
    assert added[1]["text"] == "新术语" and added[1]["description"] == "新写解释"
    assert [part["kind"] for part in term_segments("见「新术语」一次。")] == ["text"], (
        "没给覆盖层时不认基础术语表外的词条"
    )

    # 命不中的「」仍整段是普通文本；对覆盖层技能全文分段时解释按叠加后的表。
    assert [part["kind"] for part in term_segments("「甲：摸2张牌」", overlay)] == ["text"]
    text = "覆盖文本：弃置「凶」并「整军」。"
    segments = term_segments(text, overlay)
    assert "".join(part["text"] for part in segments) == text
    term_parts = [part for part in segments if part["kind"] == "term"]
    assert [part["text"] for part in term_parts] == ["凶", "整军"], term_parts
    assert term_parts[0]["description"] == overlay["terms"]["凶"]
    assert term_parts[1]["description"] == trimmed_description(TERM_DESCRIPTIONS["整军"])


# ---------------------------------------------------------------------------
# skill-detail-ux 票 03：对战载荷的当前级文案 + 技能动态字段的逐步骤显示事实
# ---------------------------------------------------------------------------


def test_the_battle_skill_payload_carries_the_display_text_and_the_level_texts(
    tmp_path: Path,
) -> None:
    """票 03 §1：对战载荷的两处技能清单都带「默认文案 + 分段」与「逐级文案 + 逐级分段」。

    判据（spec §3）：服务端给好**每一份要显示的文本**与它的术语分段，前端按 `level` 选、
    零解析 ⇒ `level` 变的时候文案与分段必须一起跟着变（`levels[level]` / `level_segments[level]`
    在载荷里就位，`level` 由快照 / 显示事实给）。字段名与 ``/api/heroes`` 同一份形状
    （`description` / `description_segments` / `levels`），逐级分段多一格 `level_segments`。
    """
    from sgs_web.descriptions import display_skill_description, term_segments
    from sgs_web.serve import GameRegistry

    runs_dir, state_dir = tmp_path / "runs", tmp_path / "state"
    registry = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)
    overlay = SKILL_TEXT_OVERLAY_SAMPLE
    assert registry.save_skill_text_overlay(overlay) == overlay
    session = registry.create(
        {
            "player_count": 2,
            "ai": "random",
            "seed": 12,
            "timeout_seconds": None,
            "my_hero": "mo_guanyu",
        }
    )
    payload = registry.view(session, after=-1, logs_after=0)
    wumo, plain = "hero.mo_guanyu.wumo", "hero.mo_guanyu.duqin"
    for where, entries in (
        ("view.skills", payload["skills"]),
        ("players[0].skills", payload["snapshot"]["players"][0]["skills"]),
    ):
        entry = next(item for item in entries if item["skill_id"] == wumo)
        assert entry["description"] == display_skill_description(wumo, overlay), (
            f"{where}：默认完整描述要叠加覆盖层"
        )
        assert entry["description_segments"] == term_segments(entry["description"], overlay), (
            f"{where}：分段与 /api/heroes 同一份形状（术语段带覆盖层解释）"
        )
        assert entry["levels"] == overlay["skills"][wumo]["levels"], (
            f"{where}：逐级文案原样来自覆盖层（前端按 level 选）"
        )
        assert entry["level_segments"] == {
            key: term_segments(text, overlay)
            for key, text in overlay["skills"][wumo]["levels"].items()
        }, f"{where}：逐级分段要跟逐级文案同一份"
        assert "".join(
            part["text"] for part in entry["level_segments"]["2"]
        ) == overlay["skills"][wumo]["levels"]["2"], f"{where}：逐级分段可原地拼回"
        assert (entry["level"], entry["level_max"]) == (1, 4), f"{where}：既有等级键不动"

        other = next(item for item in entries if item["skill_id"] == plain)
        for key in ("levels", "level_segments"):
            assert key not in other, f"{where}：没有逐级文案的技能不许带 {key}（向后兼容）"
        assert other["description_segments"] == term_segments(other["description"])

    # level 变（引擎真实写入口）⇒ 下一份载荷里 level 换档，逐级文案 / 分段早已就位。
    assert session.engine.upgrade_skill(0, wumo) is True
    after = registry.view(session, after=payload["cursor"], logs_after=payload["log_seq"])
    bumped = next(item for item in after["skills"] if item["skill_id"] == wumo)
    assert bumped["level"] == 2, "升级后载荷的 level 跟着变"
    assert bumped["levels"]["2"] == overlay["skills"][wumo]["levels"]["2"]
    assert bumped["level_segments"]["2"] == term_segments(
        overlay["skills"][wumo]["levels"]["2"], overlay
    ), "level 变成 2 ⇒ 当前级文案与分段按同一份 key 一起换"

    # 详情那一侧同样（每座位一份）。座位 1 不是【武魔】的持有者，没有这条技能。
    detail = {
        entry["skill_id"]: entry
        for entry in after["snapshot"]["players"][0]["skills"]
    }
    assert detail[wumo]["level"] == 2
    assert detail[wumo]["levels"] == bumped["levels"]


SKILL_DYNAMICS_OVERLAY = {
    "skills": {
        "hero.zhaotong_zhaoguang.yizan": {
            "levels": {
                "1": "1级：将一张牌当【杀】使用或打出。",
                "2": "2级：将一张牌当【杀】或【闪】使用或打出。",
            },
        },
    },
    "terms": {},
}
"""票 03 的逐级文案取样：【翊赞】两级（覆盖层里只有 `levels`、没有 `description`）。"""


def _skill_dynamics_batch() -> dict:
    """票 03 §4 的**真会话**夹具：本人【赵统赵广】（可升级的【翊赞】+ 觉醒技【龙渊】），
    对座【界张飞】（限定技【替身】）。

    在**同一批**里把四格动态字段都改一遍：

    ① 引擎升级（【翊赞】1→2，落 ``skill_level_change`` 记录）
    ② 觉醒（【龙渊】在准备阶段强制发动；先置「视为满足条件」位，落位仍由派发环写）
    ③ 失效（``skill_suppress`` —— 这一族走 ``adoptSkillLists`` 批首装终态）
    ④ 引擎降级（2→1）+ 限定已用（``mark_limited_skill_used``，真实写入口，不落记录）

    返回 ``{session, base, body, records, facts, seqs}``：``base`` = 批前载荷、``body`` =
    批末载荷（= ``adoptSkillLists`` 吃到的那一份）、``records`` = 这一批的可见记录、
    ``facts`` = 这一批下发的显示事实。
    """
    from sgs.data import hero_skill_id
    from sgs.skills import JIE_TIEQI, mark_limited_skill_used

    yizan = hero_skill_id("zhaotong_zhaoguang", "yizan")
    longyuan = hero_skill_id("zhaotong_zhaoguang", "longyuan")
    tishen = hero_skill_id("jie_zhangfei", "tishen")

    session = Session(
        seed=12,
        ai="random",
        timeout_seconds=None,
        track_display=True,
        rule_config=RuleConfig(player_count=2),
        heroes=("zhaotong_zhaoguang", "jie_zhangfei"),
        pause_after_game_start=True,
    )
    # 覆盖层与注册表建局同一条口径（挂在会话上，载荷与显示事实读同一份）：让「当前级文案」
    # 也在这条真批里走一遍——level 变 ⇒ `skillShownText` 读到的文本与分段一起换。
    session.skill_text_overlay = SKILL_DYNAMICS_OVERLAY
    engine = session.engine
    state = engine.state
    assert engine.pending is None, "前提：建局停在 L0 边界（批从「尚未询问」起播）"
    assert (state.player(0).hero, state.player(1).hero) == (
        "zhaotong_zhaoguang",
        "jie_zhangfei",
    )
    session.sample_display(cadence="view")  # 显示事实 / 脏签名的基线

    def payload() -> dict:
        return {
            "session_id": "skill-dynamics",
            "human_seat": 0,
            "cursor": int(engine.records[-1].seq),
            "pending": None,
            "skills": build_skills(session, 0),
            "snapshot": visible_snapshot(session),
        }

    base = payload()
    mark = len(engine.records)
    facts_from = len(session.display_facts)

    # ① 升级
    assert engine.upgrade_skill(0, yizan) is True
    up_seq = int(engine.records[-1].seq)
    session.sample_display(cadence="change")  # = 驱动里 stop_when 的同一次采样
    # ② 觉醒（真时机：准备阶段）
    assert engine.satisfy_awakening_condition(0, longyuan) is True
    session.drive()
    prepare_seq = next(
        int(record.seq)
        for record in engine.records[mark:]
        if getattr(record, "timing", None) is Timing.PHASE_PREPARE
    )
    # ③ 失效（skill_suppress 记录 ⇒ 前端会走 adoptSkillLists）
    assert engine.suppress_skills(0, JIE_TIEQI) is True
    suppress_seq = int(engine.records[-1].seq)
    session.sample_display(cadence="change")
    # ④ 降级 + 限定已用（后者不落记录，用一条真记录当采样锚点）
    assert engine.downgrade_skill(0, yizan) is True
    down_seq = int(engine.records[-1].seq)
    session.sample_display(cadence="change")
    assert mark_limited_skill_used(state, 1, tishen) is True
    engine.add_marker(
        None, 1, name="探针", source_seat=1, source_skill_id="hero.probe.marker"
    )
    limited_seq = int(engine.records[-1].seq)
    session.sample_display(cadence="change")
    # 批尾还走一条记录（「不等 commit」= 事实要落在它**之前**的那一拍上）。
    engine.add_marker(
        None, 1, name="批尾", source_seat=1, source_skill_id="hero.probe.marker"
    )

    return {
        "session": session,
        "base": base,
        "body": payload(),
        "records": [
            visible_record(record, viewer=0) for record in engine.records[mark:]
        ],
        "facts": session.display_facts[facts_from:],
        "seqs": {
            "up": up_seq,
            "awaken": prepare_seq,
            "suppress": suppress_seq,
            "down": down_seq,
            "limited": limited_seq,
        },
        "yizan": yizan,
        "longyuan": longyuan,
        "tishen": tishen,
    }


def test_the_skill_dynamics_fact_lands_on_the_step_that_changes_them() -> None:
    """票 03 §2 / §4：`level` / `awakened` / `limited_used` / `state` 走**逐步骤**显示事实。

    报障（spec §1 #3）：`player.skills` 是 delta-only、`view.skills` 的脏签名不看等级 / 觉醒 /
    限定已用 ⇒ 这三格只有「批首装终态」或下一次 commit 才有新值。修法 = 一条**每步轻采样**的
    技能动态事实（覆盖**所有座位**），事实的 `seq` = 变化那一拍记录流的末条。
    """
    batch = _skill_dynamics_batch()
    facts = [fact for fact in batch["facts"] if fact["key"] == "dynamics"]
    assert facts, "这一批必须下发技能动态事实（不是等 commit）"

    def rows_at(seq: int) -> dict:
        matches = [fact for fact in facts if fact["seq"] == seq]
        assert matches, (
            f"seq={seq} 那一拍没有技能动态事实："
            f"{[(fact['seq'], [row['skill_id'] for row in fact['value']]) for fact in facts]}"
        )
        return {
            (row["seat"], row["skill_id"]): row["fields"] for row in matches[-1]["value"]
        }

    yizan, longyuan, tishen = batch["yizan"], batch["longyuan"], batch["tishen"]
    seqs = batch["seqs"]
    assert len({*seqs.values()}) == len(seqs), (
        f"夹具失效：四格变化要落在四个不同的 seq 上（否则测不到「各拍各的」）：{seqs}"
    )

    # 事实覆盖**所有座位**（界张飞的限定技那一格也要在，不是只看本人）。
    every_seat = {row["seat"] for fact in facts for row in fact["value"]}
    assert every_seat == {0, 1}, f"动态事实必须覆盖所有座位：{every_seat}"

    # ① 升级：那一拍 level 就是 2（觉醒那拍之前）。
    assert rows_at(seqs["up"])[(0, yizan)]["level"] == 2
    assert rows_at(seqs["up"])[(0, yizan)]["state"] == "active"
    # ② 觉醒：落在【龙渊】自己的时机（准备阶段）那一拍，之前是 False。
    assert rows_at(seqs["awaken"])[(0, longyuan)]["awakened"] is True
    assert rows_at(seqs["up"])[(0, longyuan)]["awakened"] is False
    # ③ 失效：skill_suppress 那一拍 state 变 suppressed。
    assert rows_at(seqs["suppress"])[(0, yizan)]["state"] == "suppressed"
    assert rows_at(seqs["suppress"])[(0, longyuan)]["state"] == "suppressed"
    # ④ 降级 + 限定已用。
    assert rows_at(seqs["down"])[(0, yizan)]["level"] == 1
    assert rows_at(seqs["limited"])[(1, tishen)]["limited_used"] is True
    assert rows_at(seqs["awaken"])[(1, tishen)]["limited_used"] is False

    # 事实挂在**批中段**（批尾还有别的记录）：不是批尾一次刷完。
    last_seq = max(int(record["seq"]) for record in batch["records"])
    assert seqs["up"] < last_seq and seqs["awaken"] < last_seq, (
        f"事实必须落在批内那一步（seq={last_seq} 是批尾）：{seqs}"
    )
    assert facts[-1]["seq"] < last_seq, (
        f"最后一条动态事实也不许拖到批尾：{[f['seq'] for f in facts]} vs {last_seq}"
    )

    # 同值去重（`sameFactValue` 的服务端那一半）：同一状态再采一次不追加事实。
    session = batch["session"]
    count = len(session.display_facts)
    session.sample_display(cadence="change")
    assert len(session.display_facts) == count, "值没变就不写新事实"


def test_the_skill_dynamics_land_in_the_live_view_inside_the_batch() -> None:
    """票 03 §3 / §4：这四格要在**回放到那条记录时**写进 live view，不在 commit。

    走真的 `session.js`（`live_delta_probe`）：`base` = 批前载荷、`records` = 这一批记录、
    `display_facts` = 这一批的显示事实；`adopt` = 批末载荷（含 `skill_suppress` ⇒ 生产路径
    上 `applyView` 会调 `adoptSkillLists`）。三件事一起断：

    1. 底稿帧 `frames[0]` 的动态字段还是**批前**的值（`adoptSkillLists` 只换结构，不提前
       写批末的 `level` / `awakened` / `limited_used` / `state`）；
    2. 那一拍记录一播完就变（亮在事实的 `seq` 那一帧上，不是最后一帧）；
    3. 权威载荷（`state.view` / 响应体）一个字节都不动（`baseAfter` = 播完再读 `base`）。
    """
    batch = _skill_dynamics_batch()
    probe = _run_live_delta_probe(
        {
            "base": batch["base"],
            "records": batch["records"],
            "displayFacts": batch["facts"],
            "adopt": batch["body"],
        }
    )
    frames = probe["frames"]
    yizan, longyuan, tishen = batch["yizan"], batch["longyuan"], batch["tishen"]
    seqs = batch["seqs"]

    def frame_at(seq: int) -> dict:
        matches = [frame for frame in frames if frame["seq"] == seq]
        assert matches, f"没有 seq={seq} 那一帧：{[frame['seq'] for frame in frames]}"
        return matches[-1]

    def fields_at(seq: int, seat: int, skill_id: str) -> dict:
        return frame_at(seq)["skill_fields"].get(f"{seat}:{skill_id}", {})

    head = frames[0]
    assert head["skill_fields"]["0:" + longyuan]["awakened"] is False, (
        "底稿不许提前带批末的 awakened（adoptSkillLists 只换结构）："
        f"{head['skill_fields'].get('0:' + longyuan)}"
    )
    assert head["skill_fields"]["0:" + yizan]["state"] == "active", (
        "底稿不许提前带批末的 suppressed："
        f"{head['skill_fields'].get('0:' + yizan)}"
    )
    assert head["skill_fields"]["1:" + tishen]["limited_used"] is False, (
        "底稿不许提前带批末的 limited_used："
        f"{head['skill_fields'].get('1:' + tishen)}"
    )
    assert head["view_skill_fields"]["0:" + longyuan]["awakened"] is False, (
        "按钮区 `view.skills` 同一条纪律（底稿帧）："
        f"{head['view_skill_fields'].get('0:' + longyuan)}"
    )

    # ① 升级那一帧：level 变 2（批内那一步就变）。
    assert fields_at(seqs["up"], 0, yizan)["level"] == 2
    # 当前级文案与分段**跟着 level 换**（服务端给好 `levels` / `level_segments`，读口零解析）。
    levels = SKILL_DYNAMICS_OVERLAY["skills"][yizan]["levels"]
    assert head["skill_fields"]["0:" + yizan]["shown_text"] == levels["1"], (
        f"底稿（level=1）要显示 1 级文案：{head['skill_fields']['0:' + yizan]}"
    )
    assert fields_at(seqs["up"], 0, yizan)["shown_text"] == levels["2"], (
        f"level 变 2 ⇒ 行内文案换成 2 级那一份：{fields_at(seqs['up'], 0, yizan)}"
    )
    assert fields_at(seqs["up"], 0, yizan)["shown_segments"] == [
        {"kind": "text", "text": levels["2"]}
    ], "level 变 2 ⇒ 分段跟着换成 2 级那一份"
    assert (
        frame_at(seqs["up"])["view_skill_fields"]["0:" + yizan]["shown_text"] == levels["2"]
    ), "按钮区（`view.skills`）的当前级文案同样跟着换"
    # ② 觉醒那一帧：awakened 翻真；上一帧还是 False。
    assert fields_at(seqs["awaken"], 0, longyuan)["awakened"] is True
    assert fields_at(seqs["up"], 0, longyuan)["awakened"] is False
    assert frame_at(seqs["awaken"])["view_skill_fields"]["0:" + longyuan]["awakened"] is True, (
        "按钮区（`view.skills`）也要在那一帧翻真"
    )
    # ③ 失效那一帧：两处清单的 state 都变 suppressed。
    assert fields_at(seqs["suppress"], 0, yizan)["state"] == "suppressed"
    assert (
        frame_at(seqs["suppress"])["view_skill_fields"]["0:" + yizan]["state"] == "suppressed"
    )
    # ④ 降级 + 限定已用：降回 1 级 ⇒ 文案与分段也降回 1 级那一份。
    assert fields_at(seqs["down"], 0, yizan)["level"] == 1
    assert fields_at(seqs["down"], 0, yizan)["shown_text"] == levels["1"]
    assert fields_at(seqs["down"], 0, yizan)["shown_segments"] == [
        {"kind": "text", "text": levels["1"]}
    ]
    assert fields_at(seqs["limited"], 1, tishen)["limited_used"] is True

    # 不等到 commit：这些值都出现在**批中段**的帧上（后面还有记录没播）。
    last_frame = len(frames) - 1
    for seq in seqs.values():
        index = next(frame["index"] for frame in frames if frame["seq"] == seq)
        assert index < last_frame, f"seq={seq} 已经是最后一帧（等于等 commit）：{index}"
    assert fields_at(seqs["awaken"], 0, longyuan)["awakened"] is True
    assert probe["baseAfter"]["skill_fields"]["0:" + longyuan]["awakened"] is False, (
        "回放 / 显示事实只许改 live view：权威载荷（base）被写脏了"
    )
    assert probe["baseAfter"]["skill_fields"]["0:" + yizan]["state"] == "active"


def test_adopt_skill_lists_replaces_only_the_list_structure() -> None:
    """票 03 §3：含 `skill_gain/lose/suppress` 的批在批首**只换清单结构**。

    跑真 `session.js:adoptSkillLists`（`live_delta_probe` 的 `adopt` 入口，与 `applyView`
    同一个次序）：批末视图里的技能清单换掉名字 / 描述 / 类别，但 `level` / `awakened` /
    `limited_used` / `state` 四格一律留 live view 原有的那一份；新出现的条目**不带**这四格
    （等 `skills.dynamics` 事实在它那条记录上补）。两处清单（`view.skills` 与
    `players[].skills`）同一条纪律。
    """
    def entry(skill_id: str, **extra) -> dict:
        return {"skill_id": skill_id, "name": "旧名", "description": "旧描述", **extra}

    base = {
        "session_id": "adopt-skill-lists",
        "human_seat": 0,
        "cursor": 0,
        "pending": None,
        "skills": [
            entry(
                "hero.a.one",
                owner=0,
                level=1,
                awakened=False,
                limited_used=False,
                state="active",
            )
        ],
        "snapshot": {
            "seat": 0,
            "players": [
                {
                    "seat": 0,
                    "skills": [
                        entry(
                            "hero.a.one",
                            level=1,
                            awakened=False,
                            limited_used=False,
                            state="active",
                        )
                    ],
                }
            ],
        },
    }
    body = {
        "skills": [
            entry(
                "hero.a.one",
                owner=0,
                name="新名",
                description="新描述",
                level=3,
                awakened=True,
                limited_used=True,
                state="suppressed",
            ),
            entry("hero.a.two", owner=0, name="新技能", description="新技能描述", state="active"),
        ],
        "snapshot": {
            "seat": 0,
            "players": [
                {
                    "seat": 0,
                    "skills": [
                        entry(
                            "hero.a.one",
                            name="新名",
                            description="新描述",
                            level=3,
                            awakened=True,
                            limited_used=True,
                            state="suppressed",
                        ),
                        entry("hero.a.two", name="新技能", description="新技能描述", state="active"),
                    ],
                }
            ],
        },
    }
    head = _run_live_delta_probe({"base": base, "records": [], "adopt": body})["frames"][0]

    for where, fields in (
        ("players[].skills", head["skill_fields"]),
        ("view.skills", head["view_skill_fields"]),
    ):
        one = fields["0:hero.a.one"]
        assert (one["name"], one["description"]) == ("新名", "新描述"), (
            f"{where}：批首装终态照批末换清单结构（名字 / 描述）"
        )
        assert (
            one["level"],
            one["awakened"],
            one["limited_used"],
            one.get("state"),
        ) == (1, False, False, "active"), (
            f"{where}：批末的 level / awakened / limited_used / state 不许提前写进来：{one}"
        )
        two = fields.get("0:hero.a.two")
        assert two is not None, f"{where}：新技能要进清单结构（增删在批首出现，行为不动）"
        assert (two["name"], two["description"]) == ("新技能", "新技能描述"), where
        for name in ("level", "awakened", "limited_used", "state"):
            assert two.get(name) is None, (
                f"{where}：新条目没有旧值 ⇒ 动态字段 {name} 等显示事实补，"
                f"不许抄批末值：{two}"
            )


def test_the_skill_dynamics_fact_does_not_pay_for_build_skills_every_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """票 03 §2 的成本红线：每步轻采样**不许**重建整份技能清单。

    判据是行为：每步那一档采得到新事实，而 `build_skills` / `seat_skill_display` 一次都不
    被调用（≈3.3 ms/次 × 批长）。同一条纪律由
    `test_the_step_cadence_keeps_the_expensive_display_facts_out` 管着档位划分。
    """
    from sgs_web import projection
    from sgs_web.projection import PAYLOAD_KEYS

    spec = PAYLOAD_KEYS[("skills", "dynamics")]
    assert spec.channels == ("fact",), "技能动态字段是显示事实（没有 delta）"
    assert spec.cadence == "step", "要每步采：批内那一步就得刷"
    assert spec.why and spec.build is not None, "登记表要求 why + 构造器"

    session = Session(
        seed=7, ai="random", timeout_seconds=None, rule_config=RuleConfig(player_count=4)
    )
    step_facts = projection.display_fact_values(session, cadence="step")
    rows = [value for _level, _seat, key, value in step_facts if key == "dynamics"]
    assert rows, "每步那一档必须采到技能动态事实（否则批内只能等 commit）"

    def boom(*args, **kwargs):
        raise AssertionError("每步采样调了整份技能清单构建（成本红线：不许每步重建）")

    monkeypatch.setattr(projection, "build_skills", boom)
    monkeypatch.setattr(projection, "seat_skill_display", boom)
    again = projection.display_fact_values(session, cadence="step")
    values = [value for _level, _seat, key, value in again if key == "dynamics"]
    assert values, "探针空转：屏蔽后这一档就采不到它了"
    covered = {
        (row["seat"], row["skill_id"]): row["fields"] for row in values[0]
    }
    assert covered, "事实值里要真有按座位拆开的条目"
    assert all(fields.get("state") for fields in covered.values()), (
        f"每条技能都带 state（active / suppressed / lost）：{covered}"
    )


def test_a_mid_battle_text_overlay_save_reaches_the_next_view(tmp_path: Path) -> None:
    """spec §2.6「取文案时叠加，保存后下一次请求生效」——**不看建局那一刻**（评审修复）。

    覆盖层原先只在 ``create`` / ``create_battle_session`` 挂到会话上一次：一局里接着保存的
    文案（开局页 / 另一个窗口改的）要等**下一局**才见效。现在 ``GameRegistry.view`` 每次请求
    重取一份 ⇒ 同一条会话的下一次 ``view`` 就读到新文案（载荷与显示事实同一份）。
    """
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir=tmp_path / "runs", state_dir=tmp_path / "state")
    session = registry.create(
        {
            "player_count": 2,
            "ai": "heuristic",
            "human_seat": 0,
            "seed": 20261012,
            "timeout_seconds": None,
            "my_hero": "guanyu",
        }
    )
    skill_id = "hero.guanyu.wusheng"

    def shown(payload: dict) -> str:
        entry = next(item for item in payload["skills"] if item["skill_id"] == skill_id)
        return entry["description"]

    before = registry.view(session, after=-1, logs_after=0)
    assert shown(before) != "对局中途改的武圣文案。", "构造：开局还读基础文案"

    registry.save_skill_text_overlay(
        {"skills": {skill_id: {"description": "对局中途改的武圣文案。"}}, "terms": {}}
    )
    after = registry.view(session, after=-1, logs_after=0)
    assert shown(after) == "对局中途改的武圣文案。", (
        "同一局的下一次请求就要读到新文案（覆盖层不是建局时冻结的）"
    )
    detail = next(
        item
        for item in after["snapshot"]["players"][0]["skills"]
        if item["skill_id"] == skill_id
    )
    assert detail["description"] == "对局中途改的武圣文案。", (
        "武将详情的技能清单读同一份覆盖层（两处不各说各的）"
    )


# ---------------------------------------------------------------------------
# ai-qeval 票 08：牌桌只读观战（/api/watch → 考试 seq 暂停 → /answer 继续 → 终局）
# ---------------------------------------------------------------------------


def test_the_watch_table_entry_pauses_at_the_exam_seq_and_continues(tmp_path: Path) -> None:
    """票 08 的机械锚：**暂停 / 题注文本 / 日志行** + 作答座位视角 + 不改记录流 / 不写第二份 run。

    - `POST /api/watch` 由导演（`ai_eval.watch`）现导一份普通检查点 run，再建只读观战会话；
      会话停在考试 `seq` 那一问上（`pending.seq` = 考试点、`watch.paused = true`）；
    - 题注 = ``考卷作答：<版本> 选了 <动作>``（服务端 `watch.caption`，前端只排版）；
    - 视角 = 作答座位（`human_seat` / 快照 `seat` / 自己的手牌走 `self_hand`，别人只有张数）；
    - 只读：预览 400；「继续」= 普通 `/answer` 提交 `watch.action`（引擎 Action JSON）；
    - 日志行 ``【考卷作答】<动作>`` 只在继续执行后出现，挂在被接受的那条应答记录的 seq 上；
    - 走到终局后 `runs/` 里仍只有导演写的那一对 `qwatch-*`（观战会话不落第二份）。
    """
    from ai_eval import derive_qeval_batch, reference_game
    from sgs_web.serve import GameRegistry

    seed = derive_qeval_batch("qeval-gold-1").seeds[0]
    game = reference_game(seed)
    point = next(
        item for item in game.points if item.chosen is not None and len(item.candidates) >= 2
    )
    registry = GameRegistry(runs_dir=tmp_path, state_dir=tmp_path / "state")
    status, view = _post_with_the_real_handler(
        registry,
        "/api/watch",
        {"key": f"{seed}:{point.seq}:{point.seat}", "version": "HEAD"},
    )
    assert status == 200, view
    watch = view["watch"]
    assert watch["active"] is True and watch["paused"] is True
    assert watch["seq"] == point.seq and watch["seat"] == point.seat
    assert watch["version"] == "HEAD"
    assert watch["caption"].startswith("考卷作答：HEAD 选了 ")
    assert watch["log_line"].startswith("【考卷作答】")
    assert view["pending"]["seq"] == point.seq, "到考试 seq 暂停：那一问还挂在 pending 上"
    assert view["human_seat"] == point.seat, "默认作答座位视角"
    assert "setup" in view, "首屏带开局底稿（与普通建局同一条 view 路径）"
    snapshot = view["snapshot"]
    assert snapshot["seat"] == point.seat
    assert "self_hand" in snapshot
    assert all("hand" not in player for player in snapshot["players"]), (
        "作答座位视角：自己的手牌在 self_hand；别的座位只有 hand_count（无牌面）"
    )
    assert all(
        "考卷作答" not in entry.get("text", "") for entry in view["narrative"]
    ), "还没按「继续」：日志行不许提前出现"
    session = registry.get(view["session_id"])
    assert registry.save_if_finished(session) is None
    # 只读：预览 400（不改状态）
    status, preview = _post_with_the_real_handler(
        registry,
        f"/api/sessions/{session.session_id}/preview",
        {"answers_seq": point.seq, "picks": []},
    )
    assert status == 400 and "只读观战" in preview["error"]
    # 「继续」= 普通 /answer 提交侧车里的那条引擎 Action（网页 /answer 的 parse_action）
    status, response = _post_with_the_real_handler(
        registry,
        f"/api/sessions/{session.session_id}/answer"
        f"?after={view['cursor']}&logs={view['log_seq']}&display={view.get('display_seq', 0)}",
        {"action": watch["action"]},
    )
    assert status == 200, response
    assert response["watch"]["paused"] is False
    answer_seq = None
    for record in response["records"]:
        if (
            record.get("kind") == "action"
            and record.get("accepted")
            and record.get("answers_seq") == point.seq
        ):
            answer_seq = record.get("seq")
            assert record.get("action") == watch["action"], "注入的就是版本那一条 Action"
    assert answer_seq is not None, "被接受的考试应答必须落在这一批记录里"
    entries = [
        entry
        for entry in response["narrative"]
        if entry.get("text", "").startswith("【考卷作答】")
    ]
    assert entries, "「继续」执行后日志要留一行【考卷作答】"
    assert entries[0]["text"] == watch["log_line"]
    assert entries[0]["seq"] == answer_seq, "日志行挂在被接受的那条应答记录的 seq 上"
    # 走到终局（五谷逐目标暂停 => 每拍推一步）
    polls = 0
    while not session.finished and polls < 80:
        status, response = _get_with_the_real_handler(
            registry,
            f"/api/sessions/{session.session_id}"
            f"?after={response['cursor']}&logs={response['log_seq']}"
            f"&display={response.get('display_seq', 0)}",
        )
        assert status == 200, response
        polls += 1
    assert session.finished, "观战应当打到终局"
    assert response["watch"]["finished"] is True
    assert response["watch"]["paused"] is False
    # 不改记录流 / 不写第二份 run：runs/ 里只有导演写的那一对 qwatch 文件
    produced = sorted(path.name for path in tmp_path.iterdir() if path.name.startswith("qwatch-"))
    assert produced == [f"{watch['run']}.jsonl", f"{watch['run']}.meta.json"]
    assert registry.save_if_finished(session) is None


def test_the_watch_entry_rejects_bad_inputs(tmp_path: Path) -> None:
    """观战入口 fail-closed：缺 / 非整数字段、坏入口键、未知版本 ⇒ 400（不留会话）。"""
    from sgs_web.serve import GameRegistry

    registry = GameRegistry(runs_dir=tmp_path, state_dir=tmp_path / "state")
    status, body = _post_with_the_real_handler(
        registry, "/api/watch", {"seed": "x", "seq": 1, "seat": 0}
    )
    assert status == 400 and "不是整数" in body["error"]
    status, body = _post_with_the_real_handler(
        registry, "/api/watch", {"key": "7:3", "version": "HEAD"}
    )
    assert status == 400 and "seed:seq:seat" in body["error"]
    status, body = _post_with_the_real_handler(
        registry, "/api/watch", {"key": "7:3:1", "version": "no-such-ref"}
    )
    assert status == 400 and "no-such-ref" in body["error"]
    assert registry.sessions == {}, "坏的观战请求不留在会话表里"

"""不变量 fuzz：随机对局驱动的性质检验（票 11 §4 / 票 26 / 票 32 §2）。

落点 = 库门面（主缝）：``new_game`` + 每座一个 ``RandomPlayer`` 的**多局**记录流与活状态。

- 预算：默认 **100 局 / 120 s**，以先到者为准终止；默认预算内跑不满 100 局即判失败
  （性能退化，票 17 §2）。``SGS_FUZZ_GAMES`` / ``SGS_FUZZ_SECONDS`` 可放大做长跑。
- 人数按 **2 → 4 → 5 → 6 → 7 → 8 六档确定性轮转**（2 人档护住 ADR-007 的
  "检测点 ≠ 终止点"分支）；``SGS_FUZZ_PLAYERS`` 可覆盖成固定人数。
- 逐局验不变量：**牌守恒 / 体力范围 / 区域互斥 / 手牌上限 / 事件序号单调 / 每局必达终局 /
  终局牌守恒**，外加票 32 新增的四类：**阵亡者三区为空 / 装备槽位唯一 / 判定区同名唯一 /
  终局身份-胜负一致**，以及票 04 新增、票 14 收口的**候选数上界**（技能层两维组合 ≤ 128；
  五条一维枚举按票 10 的 `DiscardCards` 先例逐条豁免，显式表见
  :data:`EXEMPT_ONE_DIMENSIONAL_FAMILIES`、裁定口径见 :func:`_check_candidate_cap`）。
- **不进 fuzz**：同时死亡、无懈链、改判——它们是**路径性质**，随机局不保证命中，
  落基准与构造局面单测更可判决（票 17 §2）。
- 对局种子来自**测试侧 OS 熵**（``secrets``），**不占游戏内随机源**；失败消息带可复现的
  ``seed``、人数与**步号**，可直接 ``python -m sgs --seed S --players N`` 重跑同一局。
- 全部走**库 API**（``Engine.new_game`` + ``RandomPlayer``），不经产品 CLI。

断言分两层（票 11 §4）：

1. **活状态层**：``_FuzzEngine`` 覆写记录流的唯一出口 ``_emit``，每写出一条记录就在**活
   ``GameState``** 上验体力范围 / 区域互斥 /（边界上的）手牌上限 / 座位级三区约束；
2. **记录流层**：从 ``delta`` 重建全部区域（座位级 / 武将牌上的牌按技能实例）并与终局活状态互校——"状态变了却没有
   ``delta``"（`01` 原则 6 的漏记）由此被抓到。

本文件另有一组"fuzz 本身不空转"的元测试：对**人为破坏**的局面断言检查器确实报错。
"""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Final

import pytest

import sgs.agents as agents
from sgs.data import ContentPack, Identity, RuleConfig, load_content_pack
from sgs.effects import fixed_hand_count, hand_count, hand_limit
from sgs.engine import (
    CardMoveRecord,
    DeckShuffleRecord,
    Engine,
    JournalRecord,
    QueryRecord,
    TimingRecord,
    ai_stream,
)
from sgs.engine.steps import MAXLIFE_DEATH_PENDING_KEY
from sgs.skills import CANDIDATE_CAP
from sgs.state import (
    ActivateSkill,
    ArrangeCards,
    CardRef,
    DiscardCards,
    Distribute,
    EndPhase,
    FrameKind,
    GameState,
    MoveReason,
    Pass,
    PlayPhaseQuery,
    SelectCards,
    SlotKind,
    UseCard,
    Zone,
    ZoneRef,
    project,
)
from sgs.timing import Timing

from support import RecordingPlayer, SeatSpec, build_state, cards_of_type

DEFAULT_GAMES: Final = 100
DEFAULT_SECONDS: Final = 180.0
"""100 局的墙钟预算（2026-12-07 用户裁定：本机实测 105–113 s，原 120 s 在两片并行下
经常假红；180 s 留出并行余量，又不至于把"真卡死"放过去。要更严/更宽用 ``SGS_FUZZ_SECONDS``。）"""
PLAYER_ROTATION: Final = (2, 4, 5, 6, 7, 8)
"""票 17 §2：六档人数确定性轮转；2 人档是无身份 1v1，护住 ADR-007 的分支。"""
GAMES_ENV: Final = "SGS_FUZZ_GAMES"
SECONDS_ENV: Final = "SGS_FUZZ_SECONDS"
SEED_ENV: Final = "SGS_FUZZ_SEED"
PLAYERS_ENV: Final = "SGS_FUZZ_PLAYERS"
SEED_SPACE: Final = 1 << 64
"""种子值域上界（票 08 §1：``0 ≤ seed < 2**64``）。"""

QUERY_BUDGET: Final = 50_000
"""单局询问数上限（票 17 §2：20 000 → 50 000）：防"引擎卡死不收局"把门禁吊住。"""

PACK: Final[ContentPack] = load_content_pack(deck_profile="standard_108")
CARD_COUNT: Final[int] = len(PACK.deck.cards)

SIDE_IDENTITIES: Final[dict[str, frozenset[Identity]]] = {
    "lord": frozenset({Identity.LORD, Identity.LOYALIST}),
    "rebel": frozenset({Identity.REBEL}),
    "renegade": frozenset({Identity.RENEGADE}),
}


class FuzzInvariantError(AssertionError):
    """不变量失败；消息里带可复现的对局种子与步号。"""


def _fail(seed: int, n: int, record: JournalRecord | None, message: str) -> None:
    if record is None:
        where = "（引擎初始化）"
    else:
        where = f"步号 seq={getattr(record, 'seq', '?')} kind={record.kind}"
    raise FuzzInvariantError(
        f"不变量失败：{message}\n"
        f"对局种子 seed={seed}，人数 n={n}，{where}\n"
        f"可复现：python -m sgs --seed {seed} --players {n}"
    )


# ---------------------------------------------------------------------------
# 驱动：库 API × 每座一个随机玩家
# ---------------------------------------------------------------------------


class _FuzzEngine(Engine):
    """fuzz 专用引擎：每 emit 一条记录就在**活状态**上验不变量（票 11 §4 的第一层）。

    ``_emit`` 是引擎写出记录的**唯一出口**；覆写它得到"每条记录之后"的观测点。
    生产代码不感知本类，引擎行为一个字节都不改。
    """

    game_seed: int = 0
    game_players: int = 2

    def _emit(self, record: JournalRecord) -> None:
        super()._emit(record)
        _check_live_invariants(self, record)


class _BudgetExceeded(Exception):
    """一局的询问数超过安全上限：引擎没有收局。"""


class _GameTimeout(Exception):
    """单局超过墙上时钟兜底：性能退化。"""


class _BudgetedPlayer:
    """给随机玩家加共享的**询问预算**与**墙上时钟兜底**，把"卡死"变成可复现的失败。"""

    def __init__(
        self,
        inner: agents.RandomPlayer,
        remaining: list[int],
        deadline: float | None,
    ) -> None:
        self._inner = inner
        self._remaining = remaining
        self._deadline = deadline

    def respond(self, query):
        if self._deadline is not None and time.monotonic() >= self._deadline:
            raise _GameTimeout
        self._remaining[0] -= 1
        if self._remaining[0] < 0:
            raise _BudgetExceeded
        return self._inner.respond(query)


def _play(seed: int, *, players: int = 4, deadline: float | None = None) -> _FuzzEngine:
    """跑完一局（种子由测试侧给定、不占游戏内随机源）。

    票 14 §11：**开启武将**（``hero_pool=()`` = 数据文件的启用池，随机发放）——不变量
    集合不变，另加"候选数上界"断言；记录失败时带可复现种子（既有口径）。
    """
    engine = _FuzzEngine.new_game(
        seed=seed,
        rule_config=RuleConfig(player_count=players),
        pack=PACK,
        hero_pool=(),
    )
    engine.game_seed = seed
    engine.game_players = players
    # 开局那几条记录（初次洗牌 + 发牌）由 ``build_initial`` 直接构造、不走 ``_emit``，
    # 故在这里补一次活状态检查；其后每条记录由 ``_emit`` 覆写逐一检查。
    _check_live_invariants(engine, None)
    remaining = [QUERY_BUDGET]
    participants = [
        _BudgetedPlayer(agents.RandomPlayer(ai_stream(seed, seat)), remaining, deadline)
        for seat in range(players)
    ]
    try:
        engine.run(participants)
    except _BudgetExceeded:
        _fail(seed, players, engine.records[-1], f"超过 {QUERY_BUDGET} 次询问仍未收局")
    except _GameTimeout:
        _fail(seed, players, engine.records[-1], "单局超过墙上时钟兜底仍未收局（性能退化）")
    return engine


def _play_and_check(seed: int, *, players: int, deadline: float | None = None) -> _FuzzEngine:
    """跑一局并核全部不变量；**任何失败都把种子写进消息**（2026-11-13 的教训）。

    门禁的种子基数是随机取的（:func:`_seed_base`）：失败若不带 ``seed`` / ``players``，
    这一红就复现不了——本轮为此多付了一轮 8 分钟门禁。消息里直接给复跑命令。
    """
    try:
        engine = _play(seed, players=players, deadline=deadline)
        _check_journal_invariants(engine)
    except AssertionError:
        # `_fail(seed, …)` 已经把种子写进消息，原样上抛（别套两层）。
        raise
    except Exception as error:  # noqa: BLE001 - 任何异常都要带种子，见 docstring
        raise AssertionError(
            f"fuzz 局失败：seed={seed} players={players}\n"
            f"复跑：SGS_FUZZ_SEED={seed} SGS_FUZZ_PLAYERS={players} SGS_FUZZ_GAMES=1 "
            f".venv/bin/pytest -q tests/test_fuzz.py\n"
            f"{type(error).__name__}: {error}"
        ) from error
    return engine


# ---------------------------------------------------------------------------
# 第一层：活状态不变量
# ---------------------------------------------------------------------------


def _hp_clamp_pending(player, record: JournalRecord | None) -> bool:
    """上一条记录是否是"减体力上限"的第一半：体力值待随之下调（M6 票 06；shiji-zhi 修正）。

    ``Engine.reduce_hp_max`` 先落 ``hp_max_change``、再落 ``hp_change``（体力夹到新上限）；
    检查器跑在两条之间，故只放行**这一个形状**（该座的记录、``after`` 恰等于当前上限
    = 新上限已落、体力还没跟）。**不再要求"减前满体力"**：用户 2026-11-14 裁定减上限
    一律夹住（3/4 一次 -2 ⇒ 2/2），故减前不满体力的那一档同样有这一对记录。
    """
    return (
        record is not None
        and getattr(record, "kind", None) == "delta"
        and getattr(record, "delta_type", None) == "hp_max_change"
        and record.seat == player.seat
        and record.after == player.hp_max
    )


def _check_live_invariants(engine: _FuzzEngine, record: JournalRecord | None) -> None:
    state = engine.state
    seed = engine.game_seed
    n = engine.game_players

    for player in state.players:
        # 体力范围：hp ≤ max_hp 恒成立（唯一改体力的口 apply_hp 只查上限）。hp < 0 只允许
        # 在"伤害 / 扣减体力 / 濒死"结算在栈上时：3 点闪电把 1~2 体力打到 −1/−2 的那一刻，
        # 负体力先落进状态、濒死帧随后才压（票 20 §6）。阵亡者保留死亡时的负体力，
        # 故对 ``alive == False`` 不再要求。
        #
        # M6 票 06 的**减体力上限**（觉醒技）引入一个**逐记录的瞬态**：满体力时减上限按
        # 规则 L436–437 要"同时把体力值调整至新上限"，引擎因此先落 ``hp_max_change``、
        # 再落 ``hp_change`` 两条 delta。检查器跑在**每条记录之后**，在两条之间会看到
        # ``hp == 旧上限 > 新上限``——这是上一条记录自己声明的待调整状态，不是漏洞。
        # 判据收窄到"上一条记录恰为该座的 hp_max_change、且它的 before == 当前 hp"。
        if player.hp > player.hp_max and not _hp_clamp_pending(player, record):
            _fail(seed, n, record, f"座位 {player.seat} 体力 {player.hp} 超过上限 {player.hp_max}")
        if player.hp < 0 and player.alive and not _hp_may_be_negative(engine):
            _fail(seed, n, record, f"座位 {player.seat} 体力 {player.hp} < 0 却没有伤害 / 濒死帧在栈上")

        # 阵亡者三区为空（票 17 §2 / 票 32 §2）：死亡结算清空手牌 / 装备区 / 判定区。
        # 只在**死亡单元跑完**（DEATH 帧不在栈上）时断言——``alive`` 在压 DEATH 帧之前
        # 就置位，弃牌发生在 ``DEATH_ON``，故濒死→死亡结算中间态仍持有牌是合法的。
        # **另一处等价的待死窗口 = 减体力上限的 0 档**（bingshi-shi-zhonghui 票 06）：上限归 0
        # 时 ``alive`` 在 ``_apply_hp_max_decrease`` 里就置假，而 DEATH 帧要等
        # ``MAXLIFE_DECREASE_AFTER`` 派发完才压（次序不能反：死亡帧先出栈会让 ``finish()``
        # 清栈、把「后」的钩子整段吞掉）。窗口由帧私有 ``maxlife:death-pending`` 标记、
        # 到 ``maxlife_after`` 里压 DEATH 为止；DEATH 帧跑完后三区照常清空（回归
        # ``test_the_maxlife_zero_death_window_still_empties_the_corpse``）。
        if (
            not player.alive
            and not _death_on_stack(engine)
            and not _maxlife_death_pending(engine)
            and (player.hand or player.equip or player.judge)
        ):
            _fail(
                seed,
                n,
                record,
                f"座位 {player.seat} 已阵亡，仍有手牌 {len(player.hand)} / "
                f"装备 {len(player.equip)} / 判定 {len(player.judge)}",
            )

        # 装备槽位唯一（票 17 §2）：每个座位每槽 ≤ 1（move_card 的编程错误兜底在此复验）。
        slots = [state.cards[card_id].slot for card_id in player.equip]
        if len(slots) != len(set(slots)):
            _fail(seed, n, record, f"座位 {player.seat} 装备槽位重复：{slots}")

        # 判定区同名唯一（票 17 §2）：每个座位的判定区每牌名 ≤ 1。
        names = [state.cards[card_id].name for card_id in player.judge]
        if len(names) != len(set(names)):
            _fail(seed, n, record, f"座位 {player.seat} 判定区同名牌重复：{names}")

    # 区域互斥：一张实体牌任一时刻只在一个区域（七个区：三个共享区 + 每座位三区 +
    # **武将牌上的牌**——M6 票 10 的真区域，按（座位, 技能实例）再分桶）。
    everywhere = [*state.deck, *state.discard, *state.processing]
    for player in state.players:
        everywhere.extend(player.hand)
        everywhere.extend(player.equip)
        everywhere.extend(player.judge)
        for zone in player.hero_cards.values():
            everywhere.extend(zone.cards)
    if len(everywhere) != len(state.cards) or len(set(everywhere)) != len(everywhere):
        _fail(seed, n, record, "区域互斥被破坏：有实体牌丢失或同时出现在多个区域")

    # 手牌上限只看**弃牌阶段末**（边界处属于谁的座位）：摸牌途中允许超上限；对手的手牌
    # 要到它自己回合的弃牌阶段才受约束。M6 票 08 起上限是**双轴查询**（`hand_limit`：
    # 体力 → 替换链 → 加式，如【英姿】的"上限 = 体力上限"、【清俭】/【集智】的 +X），
    # 计数也换成 `hand_count`（M6 票 09：排除计数标签）——不再写死 `len(hand) > hp`。
    # 这里读的就是弃牌阶段同一个查询，故"能留下来"与"不被判红"是同一份判据。
    # **弃牌阶段只问一次、弃完不重检验**（用户 2026-11-20 裁定，yijiang-2011-xusheng-chunhua
    # 票 92）⇒ 回合边界**允许**"计数 > 上限"：一次弃到上限之后又被摸牌（【伤逝】一类、
    # 或弃掉不计数牌的连带效果）时，规则明确不再弃第二次。故这一条只保留"计数口径自洽"
    # 的那一半（不变量从这里**收窄**），不再把超额判红。
    if _is_hand_limit_point(record) and state.turn_seat is not None:
        player = state.player(state.turn_seat)
        if hand_count(state, player) > len(player.hand):
            _fail(
                seed,
                n,
                record,
                f"座位 {player.seat} 的手牌计数 {hand_count(state, player)}"
                f" 超过手牌张数 {len(player.hand)}（计数口径不一致）",
            )

    _check_dead_actor_invariants(engine, record)
    _check_candidate_cap(record, seed, n)
    _check_decline_sorts_last(record, seed, n)


_SEAT_ZONES: Final = frozenset({Zone.HAND, Zone.EQUIP, Zone.JUDGE, Zone.HERO})
"""逐座位的区域（往这些区搬牌 = 向该座位授予牌）。"""

_GRANT_DELTAS: Final = frozenset(
    {
        "hp_change",
        "armor_change",
        "hp_max_change",
        "chained_change",
        "flipped_change",
        "marker_change",
        "wine_change",
        "skill_gain",
    }
)
"""座位级的**授予**类 delta（体力 / 护甲 / 上限 / 标记 / 状态 / 技能）。"""


def _check_dead_actor_invariants(
    engine: _FuzzEngine, record: JournalRecord | None
) -> None:
    """阵亡后已在飞（dead-actor-in-flight 票 01）：**窗口外不询问死者 / 不向死者授予**。

    两条硬约束（spec §1.2），只看记录流已经落下的事实、不预判任何分支：

    - **询问口**：``QueryRecord.actor`` 已阵亡 ⇒ 判红；唯一的例外是**死亡时技能窗口**
      （``death_time_skills_active``，武魂平票）——窗口只放开"询问死者本人"，不放开授予；
    - **授予口**：牌搬进死者的座位级区域（手牌 / 装备区 / 判定区 / 武将牌上的牌区），或给
      死者加体力 / 护甲 / 上限 / 标记 / 横置 / 翻面 / 【酒】/ 获得技能 ⇒ 判红。
      **从死者取走 / 清区照旧**：``card_move`` 只看 ``to_zone``；``marker_change`` 的
      ``count = 0`` 是清点（阵亡清区的一部分），不算授予。

    这条检查跑在**活状态**上（``_FuzzEngine._emit``），故"窗口"读的是询问发生那一刻的
    状态位，不是终局快照。
    """
    if record is None:
        return
    seed, n = engine.game_seed, engine.game_players
    state = engine.state
    if record.kind == "query":
        actor = record.query.actor
        player = state.player(actor)
        if not player.alive and not player.death_time_skills_active:
            _fail(
                seed,
                n,
                record,
                f"座位 {actor} 已阵亡，窗口外仍收到 {record.query.kind} 询问",
            )
        return
    if record.kind != "delta":
        return
    if record.delta_type == "card_move":
        to_zone = record.to_zone
        if to_zone.zone in _SEAT_ZONES and to_zone.seat is not None:
            if not state.player(to_zone.seat).alive:
                _fail(
                    seed,
                    n,
                    record,
                    f"牌被搬进已阵亡座位 {to_zone.seat} 的 {to_zone.zone.value} 区",
                )
        return
    seat = getattr(record, "seat", None)
    if seat is None or state.player(int(seat)).alive:
        return
    if record.delta_type not in _GRANT_DELTAS:
        return
    if record.delta_type == "marker_change" and int(record.count) <= 0:
        return
    if record.delta_type == "chained_change" and not record.chained:
        return
    if record.delta_type == "flipped_change" and not record.flipped:
        return
    if record.delta_type == "wine_change" and not record.active:
        return
    _fail(
        seed,
        n,
        record,
        f"{record.delta_type} 授予落在已阵亡座位 {seat} 身上",
    )



def _check_decline_sorts_last(record: JournalRecord | None, seed: int, n: int) -> None:
    """候选次序（retro S4）：**放弃（``Pass``）恒在最后一条**。

    ``_sort_key``（``effects/actions.py``）把"放弃"放在兜底档 ``(1, …)``、真候选放在
    ``(0, …)``，故候选里只要出现 ``Pass``，它就必须排在最后。这条不变量是**补**的：
    ``_sort_key`` 曾漏了 ``SelectOption`` 分支，让它与 ``Pass`` 同档、又按
    ``"Pass" < "SelectOption"`` 排到**真候选之前** —— 取首个候选的贪心消费者
    （``tests/test_web.py::_play_to_end``）因此"发动→取消"空转、门禁无声挂死。当时
    ``tests/test_queries_views_actions.py`` 的断言先 ``sorted()`` 再比，把要断的次序
    抹掉了，所以没拦住。**次序类断言不许先归一化**（``CODING_STANDARDS.md`` §4）。
    """
    if record is None or record.kind != "query":
        return
    actions = record.query.legal_actions
    for index, action in enumerate(actions):
        if isinstance(action, Pass) and index != len(actions) - 1:
            _fail(
                seed,
                n,
                record,
                f"『放弃』候选排在第 {index} 条（共 {len(actions)} 条），不在最后",
            )


OVER_CAP_BY_DESIGN: frozenset[str] = frozenset()
"""**按裁定**允许超过 ``CANDIDATE_CAP`` 的技能 —— 现在是**空集**。

它曾经装着 ``{"hero.liubei.rende"}``（报障 2 的用户裁定：界面要一次提交"这组牌 → 这个座位"，
故【仁德】有意不降级、非空子集 × 目标全进池，手牌一多必然超过 128）。**票 05 把【仁德】改成
骨架候选之后这条裁定就没有对象了** —— 候选恒 1 条，再不可能是例外，留着它就是一段"钉住一个
已不存在形状"的 sediment（retro 顺手发现的）。空集**保留**而不是删掉 `_check_candidate_cap`
里的分支，是为了让下一个"按裁定豁免"有落点、且其存在必须显式写进这个常量。
"""


def _check_candidate_cap(record: JournalRecord | None, seed: int, n: int) -> None:
    """候选数上界（票 04 §验收 7 / `spec.md` §Testing Decisions / 票 14 §3）：≤ ``CANDIDATE_CAP``。

    **审计口径**：上界只审**两维相乘**的技能候选——`spec.md` 的 §机制面的统一约定 明写
    "组合爆炸只对**两维相乘**的技能加闸（上界 128）"，一维的子集枚举与询问级的排列各有其
    天然的、**不属于技能层**的组合空间。按票 10 建议的"`DiscardCards` 先例"，五条一维枚举
    逐条豁免，表在 :data:`EXEMPT_ONE_DIMENSIONAL_FAMILIES`（含每条的"为什么不是两维技能
    组合"）；`.scratch/m3-standard-heroes/map.md` 的 Decisions-so-far 第 7 轮（C6）记了这条
    裁定的完整口径——**为什么字面判据"任何询问 ≤ 128"无法在不改 M2 行为的前提下满足**。

    余下的：两维相乘的 ``ActivateSkill`` **按技能分别计数**（同一询问里几条互不相关的技能
    合法地各有自己的候选，票 14 实测一局 6 手牌的【仁德】126 条 + 3 条普通候选 = 129 总数）；
    非技能候选**按"哪张牌"分别计数**（jie-yijiang-2014-wuyi-caozhen 票 01 的加法，见下）。
    豁免表因此**仍有咬合力**：两维相乘的技能一旦忘了降级，它自己
    的那一组立刻判红（``test_the_candidate_cap_checker_catches_a_two_dimensional_skill_above_the_cap``）。
    :data:`OVER_CAP_BY_DESIGN` 是留给"按裁定豁免"的落点，**现在是空集**。

    **非技能候选为什么也按组计**（票 01）：与"几条互不相关的技能各有候选"同一条道理——
    手里几张**互不相关**的牌各有自己的"牌 × 目标组合"空间，而一张牌的组合数是
    ``Σ C(池, k)``（8 人局最多 127，仍在上界内）。界吴懿移动版【奔袭】把"下一张牌的目标数"
    抬到 ``额定 + X`` 之后，同一手里**几张**多目标牌的合计会自然越过 128（随机局的随机玩家
    会把整手牌弃掉换一个大 X，实测 190 条 = 7 人手牌里若干张多目标牌之和）；按牌分组后
    "一张牌的组合爆炸"仍判红、"几张牌各自合法地多"不再误伤。
    """
    if record is None or record.kind != "query":
        return
    by_skill: dict[str, int] = {}
    by_card: dict[object, int] = {}
    for action in record.query.legal_actions:
        if _is_one_dimensional_enumeration(action):
            continue
        if isinstance(action, ActivateSkill):
            # 审计面 = **两维相乘**的技能候选（`picks` × `choices`）：按技能分别计数。
            by_skill[action.skill_id] = by_skill.get(action.skill_id, 0) + 1
        else:
            # 非技能候选按"哪张牌"分组（票 01）：没有牌的（``EndPhase`` / ``SelectOption``…）
            # 共用一组，与改造前"按总数查"等价。
            card = getattr(action, "card", None)
            key = int(card.card_id) if card is not None else None
            by_card[key] = by_card.get(key, 0) + 1
    for skill_id, count in by_skill.items():
        if skill_id in OVER_CAP_BY_DESIGN:
            # 按裁定的例外（见该常量的说明）；当前为空集，任何技能都走下面的判红。
            continue
        if count > CANDIDATE_CAP:
            _fail(
                seed,
                n,
                record,
                f"技能 {skill_id} 的候选数 {count} 超过上界 {CANDIDATE_CAP}"
                f"（询问 {record.query.kind}）",
            )
    for key, count in by_card.items():
        if count <= CANDIDATE_CAP:
            continue
        label = "无牌的候选" if key is None else f"牌 {key} 的候选"
        _fail(
            seed,
            n,
            record,
            f"{label}数 {count} 超过上界 {CANDIDATE_CAP}（询问 {record.query.kind}）",
        )


@dataclass(frozen=True)
class _ExemptFamily:
    """一条**一维枚举**豁免：候选空间只在一个维度上展开，不属技能层两维相乘。"""

    label: str
    """可读标签（元测试按它与样本一一对应）。"""

    rationale: str
    """为什么它不是两维相乘的技能组合（C6 裁定里的豁免理由）。"""

    matches: Callable[[object], bool]
    """该族候选的机械判据（唯一真源：``_is_one_dimensional_enumeration`` 遍历本表）。"""


EXEMPT_ONE_DIMENSIONAL_FAMILIES: tuple[_ExemptFamily, ...] = (
    _ExemptFamily(
        "DiscardCards",
        "M2 的 C(手牌, 手牌−体力) 子集（票 04 实测 210，无武将也会撞）",
        lambda action: isinstance(action, DiscardCards),
    ),
    _ExemptFamily(
        "ArrangeCards",
        "ARRANGE 的 X!×(X+1) 排列（票 10，询问级候选、非技能组合）",
        lambda action: isinstance(action, ArrangeCards),
    ),
    _ExemptFamily(
        "ActivateSkill(choices=())",
        "一维成本子集：只动 ``picks``、不动目标维（票 04 的裁定：一维 2ⁿ 不设闸）",
        lambda action: isinstance(action, ActivateSkill) and not action.choices,
    ),
    _ExemptFamily(
        "UseCard(virtual_sources≠())",
        "M2 转化族的两张组合（丈八蛇矛 C(n,2)，票 08 实测 135）",
        lambda action: isinstance(action, UseCard) and bool(action.card.virtual_sources),
    ),
    _ExemptFamily(
        "SelectCards",
        "``SELECT_CARDS`` 的 C(n, lo..hi) 子集面：与 ``DiscardCards`` 同一类的一维枚举"
        "（票 04 迁移后【制衡】的任意张走这里；询问级候选，非技能层两维组合）",
        lambda action: isinstance(action, SelectCards),
    ),
    _ExemptFamily(
        "Distribute",
        "计数式分配（`DISTRIBUTE`）的分配向量：每座 0..单座上限、合计 ≤ 上限的一维枚举"
        "（8 人局 C(11,3) = 165）。与 ``ArrangeCards`` 同一类**询问级**候选——它是"
        "一张弹窗的答案域，不是技能层两维相乘（huo-shenzhouyu-mobile 票 05）",
        lambda action: isinstance(action, Distribute),
    ),
)
"""六条一维枚举豁免的**显式表**（C6：审计口径自文档化，判据与理由同处一张表）。

顺序 = 票 10 的文档顺序；增删一条必须同时改这里与元测试的样本表，
故"悄悄放宽审计"会直接判红。
"""


def _is_one_dimensional_enumeration(action: object) -> bool:
    """六族**一维枚举**候选的机械判据（= :data:`EXEMPT_ONE_DIMENSIONAL_FAMILIES` 的并集）。"""
    return any(family.matches(action) for family in EXEMPT_ONE_DIMENSIONAL_FAMILIES)


_HP_NEGATIVE_FRAMES = (FrameKind.DAMAGE, FrameKind.LIFE_DECREASE, FrameKind.NEAR_DEATH)
"""负体力在结算中合法的帧：伤害 → 扣减体力 → 濒死（票 20 §6 的 3 点闪电）。"""


def _hp_may_be_negative(engine: Engine) -> bool:
    return any(frame.kind in _HP_NEGATIVE_FRAMES for frame in engine.stack.frames)


def _death_on_stack(engine: Engine) -> bool:
    return any(frame.kind is FrameKind.DEATH for frame in engine.stack.frames)


def _maxlife_death_pending(engine: Engine) -> bool:
    """栈上是否有**减上限 0 档、等「后」派发完再压 DEATH** 的待死窗口（票 06）。

    这个窗口里 ``alive`` 已经置假、牌还没弃——与濒死→死亡那一段同构，不是漏清。
    只在 **MAXLIFE 帧**上认这个键：别的帧带同名键是编程错误，不替它兜底。
    """
    return any(
        frame.kind is FrameKind.MAXLIFE
        and bool(frame.data.get(MAXLIFE_DEATH_PENDING_KEY))
        for frame in engine.stack.frames
    )


def _is_hand_limit_point(record: JournalRecord | None) -> bool:
    """手牌上限的检查点（票 14 §11 的读法收窄）。

    **只认弃牌阶段结束**：上限是**弃牌阶段**的性质（弃到 ≤ 体力），而 M3 的
    【闭月】在**结束阶段**摸牌——那之后 ``TURN_AFTER_END`` 的手牌合法地超过体力，
    继续在那里断言会把一条正确规则判红。不变量集合本身不变（每个存活座位仍在自己
    回合的弃牌阶段末被检查），只是把那一个**过期**的检查点去掉。
    """
    return record is not None and record.kind == "timing" and (
        record.timing is Timing.PHASE_DISCARD_END
    )


# ---------------------------------------------------------------------------
# 第二层：记录流不变量 + 从 delta 重建牌守恒并与活状态互校
# ---------------------------------------------------------------------------


def _check_journal_invariants(engine: _FuzzEngine) -> None:
    seed = engine.game_seed
    n = engine.game_players
    records = engine.records

    # 事件序号单调：全流单一 seq，从 1 起、严格递增（不必连续）。
    sequenced = [record for record in records if record.kind != "header"]
    if not sequenced or sequenced[0].seq != 1:
        _fail(seed, n, sequenced[0] if sequenced else None, "记录流的 seq 必须从 1 起")
    for previous, current in zip(sequenced, sequenced[1:]):
        if current.seq <= previous.seq:
            _fail(seed, n, current, f"事件序号必须严格递增：{previous.seq} → {current.seq}")

    # 每局必达终局，且 game_end 是最后一条记录。
    tail = records[-1]
    if tail.kind != "game_end":
        _fail(seed, n, tail, "每局必达终局：最后一条记录必须是 game_end")
    if tail.result not in {"winner", "draw"}:
        _fail(seed, n, tail, f"终局结果只能是 winner / draw，实得 {tail.result!r}")

    _check_endgame_identity_consistency(engine, tail)

    # 终局牌守恒：清栈收尾（补做 L5.6）之后处理区必空。
    if engine.state.processing:
        _fail(seed, n, tail, "终局收尾后处理区必须为空")

    _replay_deltas_and_cross_check(engine, seed, n)


def _check_endgame_identity_consistency(engine: _FuzzEngine, tail: JournalRecord) -> None:
    """终局身份-胜负一致（票 17 §2）。

    判据读**引擎全知态**，不读 ``PlayerView``（其余角色身份未亮明）。无身份局（2 人）
    沿用 M1 形状；身份局（4~8 人）按 ``side`` 断言。
    """
    seed = engine.game_seed
    n = engine.game_players
    identities = [player.identity for player in engine.state.players]

    if n == 2:
        if tail.result == "winner" and tail.winner is None:
            _fail(seed, n, tail, "无身份局 winner 局必须有胜者")
        if tail.result == "draw" and tail.winner is not None:
            _fail(seed, n, tail, "平局不得有胜者")
        return

    # 身份局：draw ⇒ side=None 且 winners 空；winner ⇒ side 合法且 winners 非空。
    if tail.result == "draw":
        if tail.side is not None or tail.winners:
            _fail(seed, n, tail, "身份局平局不得有 side / winners")
        return

    if tail.side not in SIDE_IDENTITIES:
        _fail(seed, n, tail, f"身份局胜局的 side 必须是三条之一，实得 {tail.side!r}")
        return
    if not tail.winners:
        _fail(seed, n, tail, "身份局胜局必须有 winners")
        return
    expected = {
        seat for seat, identity in enumerate(identities) if identity in SIDE_IDENTITIES[tail.side]
    }
    if set(tail.winners) != expected:
        _fail(seed, n, tail, f"winners 必须恰为该侧全部座位：期望 {sorted(expected)}，实得 {list(tail.winners)}")

    lord_seat = next(
        player.seat for player in engine.state.players if player.identity is Identity.LORD
    )
    lord_dead = not engine.state.players[lord_seat].alive
    if tail.side == "lord":
        # 主忠方胜：要么主公存活，要么主公阵亡当批只剩内奸同死（见票 14）。名字上只要求
        # winners 含主公或全部反贼与内奸已死；这里断言较弱的、结构可靠的一条：side=lord
        # 时**主公未死**或**所有反贼与内奸皆死**。
        others_dead = all(
            player.identity in SIDE_IDENTITIES["lord"] or not player.alive
            for player in engine.state.players
        )
        if not (not lord_dead or others_dead):
            _fail(seed, n, tail, "side=lord 但主公已阵亡且仍有非主忠方存活")
    if tail.side == "rebel" and not lord_dead:
        _fail(seed, n, tail, "side=rebel 必须以主公阵亡为前提")
    if tail.side == "renegade":
        if not lord_dead:
            _fail(seed, n, tail, "side=renegade 必须以主公阵亡为前提")
        alive_others = [
            player.seat
            for player in engine.state.players
            if player.alive and player.seat != lord_seat
        ]
        if not (
            len(alive_others) == 1 and identities[alive_others[0]] is Identity.RENEGADE
        ):
            _fail(seed, n, tail, f"side=renegade 但除主公外唯一存活者不是内奸：{alive_others}")


def _ids(record: JournalRecord) -> list[int]:
    return [card.card_id for card in record.cards]


@dataclass
class _PendingSwap:
    """一次 ``hand_swap`` 的**获得段**还没落地（扣置段已把双方手牌移入处理区）。

    两段之间（扣置段的 ``MOVE_AFTER``）可以插钩子摸牌 / 搬牌；获得段是静默的，只在
    落完之后再发一条 ``MOVE_AFTER`` 时机记录。重建器据此把对方的手牌**追加**到当前
    手牌尾部（不是替换）——否则钩子摸到的牌会跑到换入牌前面。
    """

    a: int
    b: int
    a_cards: tuple[int, ...]
    b_cards: tuple[int, ...]
    first_cards: tuple[int, ...]
    """两侧扣置段 / 获得段的首步牌面（两侧任一侧有牌时，先搬的那一侧）。"""
    seen: int = 0


@dataclass
class _Piles:
    """从 ``delta`` 重建的区域；逐座位的三区按座位分装（票 08 §7 / 票 16 §2）。

    区域坐标带座位，故重建是**座位级**的：``from_zone`` / ``to_zone`` 直接给出座位，
    手牌 / 装备区 / 判定区各归各座，不再是"全局手牌池"。M6 票 10 的**武将牌上的牌**
    再按（座位, 技能实例）分桶（``hero[seat][skill_instance]``），与 ``HeroCardZone``
    的区键同形。
    """

    seats: int
    deck: list[int] = field(default_factory=list)
    discard: list[int] = field(default_factory=list)
    processing: list[int] = field(default_factory=list)
    hands: list[list[int]] = field(default_factory=list)
    equip: list[list[int]] = field(default_factory=list)
    judge: list[list[int]] = field(default_factory=list)
    hero: list[dict[str, list[int]]] = field(default_factory=list)
    slots: dict[int, SlotKind | None] = field(default_factory=dict)
    """每条记录内联的牌面槽位（``card_id`` → ``slot``），供装备区按槽位枚举序重建。"""
    pending_swaps: list[_PendingSwap] = field(default_factory=list)
    """还没落获得段的 ``hand_swap``（扣置段已执行、钩子可能正在改手牌）。"""

    @property
    def total(self) -> int:
        return (
            len(self.deck)
            + len(self.discard)
            + len(self.processing)
            + sum(len(pile) for pile in self.hands)
            + sum(len(pile) for pile in self.equip)
            + sum(len(pile) for pile in self.judge)
            + sum(len(cards) for zones in self.hero for cards in zones.values())
        )

    def reset(self, cards: list[int]) -> None:
        self.deck = list(cards)
        self.discard = []
        self.processing = []
        self.hands = [[] for _ in range(self.seats)]
        self.equip = [[] for _ in range(self.seats)]
        self.judge = [[] for _ in range(self.seats)]
        self.hero = [{} for _ in range(self.seats)]

    def _pile(self, ref: ZoneRef) -> list[int]:
        if ref.zone is Zone.DECK:
            return self.deck
        if ref.zone is Zone.DISCARD:
            return self.discard
        if ref.zone is Zone.PROCESSING:
            return self.processing
        if ref.seat is None:
            raise AssertionError(f"{ref.zone.value} 区按座位分装，缺座位的坐标无法定位")
        if ref.zone is Zone.HAND:
            return self.hands[ref.seat]
        if ref.zone is Zone.EQUIP:
            return self.equip[ref.seat]
        if ref.zone is Zone.JUDGE:
            return self.judge[ref.seat]
        if ref.zone is Zone.HERO:
            if ref.skill_instance is None:
                raise AssertionError("武将牌上的牌区缺技能实例坐标")
            return self.hero[ref.seat].setdefault(ref.skill_instance, [])
        raise AssertionError(f"未知区域：{ref.zone!r}")

    def take(self, record: JournalRecord, seed: int) -> None:
        pile = self._pile(record.from_zone)
        for card_id in _ids(record):
            if card_id not in pile:
                _fail(
                    seed,
                    self.seats,
                    record,
                    f"delta 声称从 {record.from_zone.zone.value} 移走牌 {card_id}，但它不在那里",
                )
            pile.remove(card_id)

    def place(self, record: JournalRecord) -> None:
        """把这条移动落到重建的目标区上；**落点由记录自己回答**（``to_top``）。

        跨区移动进牌堆时的落点写在 delta 里（``to_top=True`` = 成为牌堆新顶，元组顺序即
        自顶向下）。重建器不再从"上一条 ``SelectOption(deck_top)``"推断落点：那种补偿在
        引擎没真的置顶时会静默改写重建结果（票 01 的实机种子就是这么来的）。
        """
        ref = record.to_zone
        pile = self._pile(ref)
        ids = _ids(record)
        if ref.zone is Zone.DECK and record.to_top:
            pile[:0] = ids
        else:
            pile.extend(ids)
        if ref.zone is Zone.EQUIP:
            # 装备区存储序 = 槽位枚举序（票 12 §Q2）；重放器必须复刻，否则座位级互校会误报。
            order = list(SlotKind)
            pile.sort(key=lambda card_id: order.index(self.slots[card_id]))

    def swap(self, record: JournalRecord, seed: int) -> None:
        """``hand_swap`` 的**扣置段**：把双方当前手牌移入处理区，等获得段再落回去。

        计数是"不泄露"的机械保证（``HandSwapDelta`` 类型上就没有 ``cards`` 字段），故重建只能
        照语义做。计数与重建出的手牌数对不上 ⇒ 当场判红——静默吞掉会让重建器变成自洽的谎言
        （票 `.scratch/fuzz-hand-swap-replay/issues/01-*` §修法 1）。

        扣置段的 ``MOVE_AFTER`` 可以触发钩子（例如张春华【伤逝】摸牌），故不能在这里直接
        对调两条手牌列表——引擎的获得段在钩子**之后**才把对方的牌**追加**到当前手牌尾。
        获得段是静默的，落点由 :meth:`note_record` 按时机记录 / 无提供者两条路收敛。
        """
        a, b = int(record.a), int(record.b)
        if len(self.hands[a]) != record.a_lost or len(self.hands[b]) != record.b_lost:
            _fail(
                seed,
                self.seats,
                record,
                "hand_swap 的计数与重建的手牌数不符："
                f"a={a} 重建 {len(self.hands[a])} 张 / 记录 {record.a_lost} 张；"
                f"b={b} 重建 {len(self.hands[b])} 张 / 记录 {record.b_lost} 张",
            )
        a_cards = tuple(self.hands[a])
        b_cards = tuple(self.hands[b])
        self.hands[a] = []
        self.hands[b] = []
        self.processing.extend(a_cards)
        self.processing.extend(b_cards)
        if a_cards or b_cards:
            self.pending_swaps.append(
                _PendingSwap(
                    a=a,
                    b=b,
                    a_cards=a_cards,
                    b_cards=b_cards,
                    first_cards=a_cards or b_cards,
                )
            )

    def _complete_swap(self, pending: _PendingSwap) -> None:
        """把一次交换的获得段落地：仍留在处理区的双方牌按原手牌序追加到新持有者尾部。"""
        a_gain = [card_id for card_id in pending.a_cards if card_id in self.processing]
        b_gain = [card_id for card_id in pending.b_cards if card_id in self.processing]
        for card_id in (*a_gain, *b_gain):
            self.processing.remove(card_id)
        self.hands[pending.b].extend(a_gain)
        self.hands[pending.a].extend(b_gain)
        self.pending_swaps.remove(pending)

    def note_record(self, record: JournalRecord) -> None:
        """每个记录都看一眼待收尾的 ``hand_swap``：扣置段时机 / 无时机直接落地 / 获得段时机。

        若本局有 ``MOVE_AFTER`` 真提供者，扣置段派发后紧跟一条带首步牌面的时机记录
        （``seen: 0 → 1``）；若一条都没有（无武将模式 / 本局没有任何真提供者），获得段在
        扣置段派发后立刻发生，下一次看到任何记录时直接落地。获得段自己若也落了时机记录，
        照同一判据（牌仍在处理区）完成——两次匹配之间的钩子摸牌因此留在换入牌之前。
        """
        if not self.pending_swaps:
            return
        ids = tuple(card.card_id for card in getattr(record, "cards", ()))
        for pending in list(self.pending_swaps):
            matched = (
                record.kind == "timing"
                and record.timing is Timing.MOVE_AFTER
                and ids == pending.first_cards
                and all(card_id in self.processing for card_id in pending.first_cards)
            )
            if pending.seen == 0:
                if matched:
                    pending.seen = 1
                else:
                    self._complete_swap(pending)
                continue
            if matched:
                self._complete_swap(pending)

    def note_slots(self, record: JournalRecord) -> None:
        """记下这条记录内联的牌面槽位；装备区的排序键来自这里（``hp_change`` 没有牌）。"""
        for card in getattr(record, "cards", ()):
            self.slots[card.card_id] = card.slot

    def merge_reshuffle(self, record: JournalRecord, seed: int) -> None:
        """重洗：弃牌堆洗混后并入牌堆尾（票 23 的 ``_reshuffle_into_deck`` 语义）。

        先验"这次重洗记录的牌集恰是当时的弃牌堆"，再合并——否则重建只是**自洽**，
        并没有对齐活状态。
        """
        shuffled = _ids(record)
        if sorted(shuffled) != sorted(self.discard):
            _fail(seed, self.seats, record, "重洗 delta 的牌集与当时弃牌堆不符")
        self.discard = []
        self.deck.extend(shuffled)

    def arrange(self, action: ArrangeCards, cards: tuple[CardRef, ...]) -> None:
        """把一次**只记位置**的排列落到重建牌堆上（票 14 §4 / 票 10 §读法 3）。

        ``place_on_deck`` 刻意不产 delta（避免把被授予的牌面露给记录流），故排列对重建器
        是"不可见"的：牌面只能从那条 ``ARRANGE`` 询问的 ``revealed`` 取，位置从
        ``ArrangeCards.order`` / ``split`` 取——复刻
        :func:`sgs.skills.arrange._apply_arrangement` 的两次 ``place_on_deck``。
        """
        ids = [card.card_id for card in cards]
        if any(card_id not in self.deck for card_id in ids):
            # **不是牌堆顶排列**：神诸葛亮【七星】的两行交换授予的是「星」+ 手牌（都不在牌堆里），
            # 它的两次搬牌已由 `card_move` 记过；这里再"落到牌堆"会把牌凭空加进重建堆
            # （huo-shenzhugeliang 票 02：fuzz 的守恒不变量先抓到）。
            return
        top = [ids[index] for index in action.order[: action.split]]
        bottom = [ids[index] for index in action.order[action.split :]]
        for batch, to_top in ((top, True), (bottom, False)):
            if not batch:
                continue
            self.deck[:] = [card_id for card_id in self.deck if card_id not in batch]
            if to_top:
                self.deck[:0] = batch
            else:
                self.deck.extend(batch)


_CARD_FREE_DELTAS: Final[frozenset[str]] = frozenset(
    {
        # 不搬牌、与**区域重建 / 牌守恒**无关的 delta：它们改的是数值 / 状态 / 展示 / 记录归属。
        # 这是**显式白名单**（2026-12-13 复盘）：新增一种 delta 时，要么进这里并写清"为什么不
        # 搬牌"，要么在重建器里补一段 `card_*` 规则——不再有"落到 else 就静默跳过"的兜底。
        "armor_change",
        "card_event",  # 一次使用 / 打出的**事实**（牌由随后的 card_move 搬）
        "card_reveal",
        "charge_point",
        "chained_change",
        "deck_reveal",
        "flipped_change",
        "hp_change",
        "hp_max_change",
        "identity_deal",
        "identity_reveal",
        "marker_change",
        "pindian",
        "show",
        "skill_gain",
        "skill_level_change",
        "skill_lose",
        "skill_suppress",
        "tag_add",
        "tag_remove",
        "turn_change",
        "wine_change",
    }
)
"""**不搬牌**的 delta 白名单（重建器直接跳过，判据 = 它动不了区域）。"""

_KNOWN_UNREPLAYED_DELTAS: Final[frozenset[str]] = frozenset()
"""**会搬牌但重建器还没实现**的 delta（已知缺口，见票）。

当前为空：`hand_swap` 已按整手互换补上重建（票
`.scratch/fuzz-hand-swap-replay/issues/01-piles-ignores-hand-swap.md`）。将来若真有"会搬牌
但重建不了"的类型（例如载荷里没有足够信息还原落点），在这里登记并写明那张票——空白名单
是**收集期**判据的一部分（`test_every_delta_type_has_a_replay_bucket`）。
"""


def test_every_delta_type_has_a_replay_bucket() -> None:
    """每种 delta 都必须有归属：**重建** / **不搬牌** / **已知缺口**。

    这是 2026-12-13 复盘补的**收集期**判据：重建器里那句 `else: _fail(...)` 要等随机局真的
    走到那种 delta 才炸，而 `hand_swap` 的沉默曾经拖了一整轮（某张牌在重建里错位才发现）。
    这里在**收集期**就把新类型点名——与 `tests/test_m5_no_leak.py` 的 delta 双向核对同一姿态：
    扫模块里的模型，不读手工 `__all__`（那一份漏登过一次）。
    """
    import sgs.state.deltas as schema
    from pydantic import BaseModel

    replayed = {"deck_shuffle", "cards_created", "card_move", "hand_swap"}
    buckets = replayed | set(_CARD_FREE_DELTAS) | set(_KNOWN_UNREPLAYED_DELTAS)
    found: set[str] = set()
    for cls in vars(schema).values():
        if not (isinstance(cls, type) and issubclass(cls, BaseModel)):
            continue
        fields = getattr(cls, "model_fields", None)
        if not fields or "delta_type" not in fields:
            continue
        found.add(str(fields["delta_type"].default))
    assert not (found - buckets), (
        "这些 delta 类型没有重建归属（不搬牌的登记进 _CARD_FREE_DELTAS，"
        f"搬牌的补一段重建）：{sorted(found - buckets)}"
    )
    assert not (buckets - found), f"表里有不存在的 delta 类型（过期名单）：{sorted(buckets - found)}"
    assert _CARD_FREE_DELTAS.isdisjoint(_KNOWN_UNREPLAYED_DELTAS)
    assert _CARD_FREE_DELTAS.isdisjoint(replayed)


def _decks_agree_up_to_created(
    rebuilt: list[int], live: list[int], created: set[int]
) -> bool:
    """牌堆**逐位相等**，或只在"凭空注入的牌"的相对位置上不同。

    ``cards_created`` 只公开"哪几张牌、落进哪个区"，**不公开插入位**：愁醴的四张按
    ``Engine.inject_chouli`` 的种子随机插进牌堆（位置属隐藏信息，记录面刻意不带牌序）。
    重建器只能把它们追加到区尾——这一档差异是**记录面不携带**的事实，不是"状态变了却没有
    delta"。其余牌的相对次序仍逐位判；注入牌本身"哪些还在牌堆里"也要两边相同
    （它们可能已被摸走 / 弃置 / 用掉，那些移动各自有 ``card_move``）。

    2026-12-13 全量档：``seed=14252206634919760101``（8 人）就是这条——牌堆集合相同、
    只差一张注入牌的位置，旧判据整条红。
    """
    if rebuilt == live:
        return True
    if not created:
        return False
    remaining_rebuilt = [card for card in rebuilt if card not in created]
    remaining_live = [card for card in live if card not in created]
    if remaining_rebuilt != remaining_live:
        return False
    return {card for card in rebuilt if card in created} == {
        card for card in live if card in created
    }


def _replay_deltas_and_cross_check(engine: _FuzzEngine, seed: int, n: int) -> None:
    """从 ``delta`` 重建全部区域，逐条查牌守恒，再与终局活状态互校。

    区域坐标带座位 ⇒ 重建是**座位级**的（票 16 §2：重放器补座位级重建），
    故"手牌 / 装备区 / 判定区归错座位"也能被抓到，而不只是池级守恒。
    """
    piles = _Piles(seats=len(engine.state.players))
    arranged: tuple[CardRef, ...] = ()
    """最近一次 ``ARRANGE`` 询问授予的牌面（自顶向下）；排列行动据此落到重建牌堆上。"""

    expected_total = CARD_COUNT
    created_in_deck: set[int] = set()
    """凭空注入**牌堆**的牌 id：它们的**插入位不在记录里**（见下面的比较判据）。"""
    for record in engine.records:
        # hand_swap 的获得段是静默的（没有 delta）；每条记录都交给 `note_record`
        # 判它是否已该落地（无 MOVE_AFTER 提供者时立刻落，有提供者时等获得段时机）。
        piles.note_record(record)
        if record.kind == "query" and record.query.kind == "ARRANGE":
            arranged = tuple(record.query.revealed)
            continue
        if record.kind == "action" and getattr(record, "accepted", False):
            if isinstance(record.action, ArrangeCards) and arranged:
                # 排列是**同一区域内部**的重排（无 delta，见 `place_on_deck`），故重建器要
                # 在这个行动记录处自己把牌堆顺序改过来（票 14 §4）。
                piles.arrange(record.action, arranged)
                arranged = ()
                continue
        if record.kind != "delta":
            continue
        piles.note_slots(record)
        if record.delta_type == "deck_shuffle":
            if record.from_zone is None:
                piles.reset(_ids(record))
            else:
                piles.merge_reshuffle(record, seed)
        elif record.delta_type == "cards_created":
            # 开局注入的实体牌（mo-caozhi 票 01）：凭空创建，直接落进目标区，
            # 并抬高本局应有的牌数。**插入位不公开**（`Engine.inject_chouli` 按种子随机插；
            # 记录面只公开"哪几张、落哪个区"）⇒ 重建只能追加到区尾，终局比较时对这批牌
            # 放宽位置（`_decks_agree_up_to_created`）。
            expected_total += len(record.cards)
            piles._pile(record.to_zone).extend(int(c.card_id) for c in record.cards)
            if record.to_zone.zone is Zone.DECK:
                created_in_deck.update(int(c.card_id) for c in record.cards)
            continue
        elif record.delta_type == "card_move":
            piles.take(record, seed)
            piles.place(record)
        elif record.delta_type == "hand_swap":
            # 整手互换（bingshi-shi-lusu 票 04）：只带计数，按语义对调两条手牌列表。
            piles.swap(record, seed)
        elif record.delta_type in _CARD_FREE_DELTAS:
            continue
        elif record.delta_type in _KNOWN_UNREPLAYED_DELTAS:
            # 已知缺口：见 `_KNOWN_UNREPLAYED_DELTAS` 的说明与那张票。
            continue
        else:
            # **不再静默跳过**（2026-12-13 复盘）：新 delta 类型必须有归属——要么登记"不搬牌"，
            # 要么补重建规则。旧写法在这里 `continue`，`hand_swap` 因此沉默了一整轮，直到某张
            # 牌在重建里错位才以"牌不在那里"的形状炸出来。
            _fail(
                seed,
                n,
                record,
                f"delta 类型 {record.delta_type!r} 没有重建规则："
                "不搬牌的登记进 _CARD_FREE_DELTAS，搬牌的补一段重建（或登记为已知缺口）",
            )

        if piles.total != expected_total:
            _fail(
                seed,
                n,
                record,
                f"牌守恒被破坏：全部区域合计 {piles.total} 张，应为 {CARD_COUNT} 张",
            )

    if not _decks_agree_up_to_created(piles.deck, engine.state.deck, created_in_deck):
        _fail(seed, n, None, "牌堆与从 delta 重建的结果不一致（状态变了却没有 delta）")
    if piles.discard != engine.state.discard:
        _fail(seed, n, None, "弃牌堆与从 delta 重建的结果不一致")
    if piles.processing != engine.state.processing:
        _fail(seed, n, None, "处理区与从 delta 重建的结果不一致")
    for seat, player in enumerate(engine.state.players):
        if piles.hands[seat] != player.hand:
            _fail(seed, n, None, f"座位 {seat} 手牌与从 delta 重建的结果不一致")
        if piles.equip[seat] != player.equip:
            _fail(seed, n, None, f"座位 {seat} 装备区与从 delta 重建的结果不一致")
        if piles.judge[seat] != player.judge:
            _fail(seed, n, None, f"座位 {seat} 判定区与从 delta 重建的结果不一致")
        rebuilt_hero = {
            key: cards for key, cards in piles.hero[seat].items() if cards
        }
        expected_hero = {
            key: list(zone.cards)
            for key, zone in player.hero_cards.items()
            if zone.cards
        }
        if rebuilt_hero != expected_hero:
            _fail(
                seed,
                n,
                None,
                f"座位 {seat} 武将牌上的牌区与从 delta 重建的结果不一致",
            )
    # 卡池大小**按本局现算**：`cards_created`（愁醴注入）会把实体牌从 108 涨到 112，
    # 故不能用模块级的 ``CARD_COUNT`` 当上界（旧写法会让每一局有魔曹植的牌都判红）。
    if sorted(
        [
            *piles.deck,
            *piles.discard,
            *piles.processing,
            *(card_id for pile in piles.hands for card_id in pile),
            *(card_id for pile in piles.equip for card_id in pile),
            *(card_id for pile in piles.judge for card_id in pile),
            *(
                card_id
                for zones in piles.hero
                for cards in zones.values()
                for card_id in cards
            ),
        ]
    ) != list(range(len(engine.state.cards))):
        _fail(seed, n, None, "牌守恒被破坏：并非每张实体牌恰在一个区域")


# ---------------------------------------------------------------------------
# 预算、人数轮转与种子（测试侧）
# ---------------------------------------------------------------------------


def _env_positive(name: str, default, convert):
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = convert(raw)
    assert value > 0, f"{name} 必须是正数，得到 {raw!r}"
    return value


def _players_for(game_index: int) -> int:
    """人数轮转：默认 2/4/5/6/7/8 六档确定性轮转；``SGS_FUZZ_PLAYERS`` 覆盖成固定值。"""
    raw = os.environ.get(PLAYERS_ENV)
    if raw is not None:
        value = int(raw)
        assert value in PLAYER_ROTATION, f"{PLAYERS_ENV} 必须是 {PLAYER_ROTATION} 之一"
        return value
    return PLAYER_ROTATION[game_index % len(PLAYER_ROTATION)]


def _seed_base() -> int:
    """种子基数：默认取测试侧 OS 熵，不占游戏内随机源；``SGS_FUZZ_SEED`` 可复跑同一序列。"""
    raw = os.environ.get(SEED_ENV)
    if raw is not None:
        return int(raw) % SEED_SPACE
    return secrets.randbits(64)


# ---------------------------------------------------------------------------
# 性质检验
# ---------------------------------------------------------------------------


def test_the_maxlife_zero_death_window_still_empties_the_corpse():
    """回归（seed=6639304626934900045 / 7 人）：减上限 0 档的**待死窗口**曾被误判成漏清。

    这一局在 ``MAXLIFE_DECREASE_AFTER`` 的时机记录上被判"座位 3 已阵亡仍有手牌 / 判定"。
    根因不是漏清：0 档的 ``alive`` 在 ``_apply_hp_max_decrease`` 里就置假，DEATH 帧要等
    「后」派发完才压（bingshi-shi-zhonghui 票 06，帧私有 ``maxlife:death-pending``）——
    那一段与濒死→死亡同构，属于合法的待死窗口。本测试钉两件事：
    ① 这一局跑得完（检查器不再把窗口当漏清）；② **死亡单元跑完后**阵亡者三区确实为空
    （证明上面的豁免没有掩盖真正的漏清）。
    """
    engine = _play(6639304626934900045, players=7)

    dead = [player for player in engine.state.players if not player.alive]
    assert dead, "这一局必须有人阵亡，否则回归失去意义"
    for player in dead:
        assert not (player.hand or player.equip or player.judge), (
            f"座位 {player.seat} 的死亡单元跑完后仍持有牌："
            f"手牌 {list(player.hand)} / 装备 {list(player.equip)} / 判定 {list(player.judge)}"
        )


def test_random_games_satisfy_the_invariants():
    """默认 100 局 / 120 s：以先到者为准；默认预算内跑不满即为性能退化（票 17 §2）。"""
    game_limit = _env_positive(GAMES_ENV, DEFAULT_GAMES, int)
    seconds = _env_positive(SECONDS_ENV, DEFAULT_SECONDS, float)
    base = _seed_base()
    deadline = time.monotonic() + seconds

    played = 0
    while played < game_limit:
        if time.monotonic() >= deadline:
            pytest.fail(
                f"不变量 fuzz 超时：{seconds:g}s 内只跑完 {played}/{game_limit} 局（性能退化，票 17 §2）。\n"
                f"本次种子基数 base={base}；用 {SEED_ENV}={base} 可复跑同一序列。"
            )
        players = _players_for(played)
        _play_and_check((base + played) % SEED_SPACE, players=players, deadline=deadline)
        played += 1

    assert played == game_limit


def test_the_seeded_eight_player_gongxin_deck_top_replays():
    """回归：seed=7322422061626536934 / 8 人的界吕蒙【攻心】把红桃置于牌堆顶。

    这一局最早会在最终"牌堆与 delta 重建互校"判红：检查器只看到 hand→deck 的
    ``card_move``，把牌追加到重建牌堆**底**；引擎随后走 ``place_on_deck(to_top=True)``
    把它移到牌堆**顶**（顺序变化不产 delta）。这不是初始化问题——``_fail(record=None)``
    只是最终互校的报错位置标签。

    票 02 起补偿已删，但**这条种子今天不再走到【攻心】置顶**（票 01 的行为修复改变了
    这一局的走向：实测 0 次【攻心】发动，故也 0 条 ``deck_top``）。它现在钉的是"删掉
    重建器补偿之后，一条普通 8 人局的逐记录互校仍然全绿"，不是"落点来自记录"——
    后者由 :func:`test_the_rebuilder_takes_the_landing_spot_from_the_delta`（合成记录流）
    与 ``tests/test_hero_jie.py::test_gongxin_deck_top_is_one_atomic_move_that_records_the_landing_spot``
    钉住。
    """
    _play_and_check(7322422061626536934, players=8, deadline=time.monotonic() + 120)


def test_the_seeded_eight_player_gongxin_deck_top_survives_the_lianying_suspension():
    """回归（本 effort 票 01）：seed=15211799974272561945 / 8 人——【攻心】置顶**挂起续跑**。

    与上一条的差别是这次真的**挂起**：那张红桃是座位 3 的**最后一张手牌**，hand→DECK 的移动
    因此触发会提问的【连营】（``MOVE_AFTER``），``effect`` 停在"移动已记、``place_on_deck``
    未跑"。续跑时流水线从头重跑第一步，按**活状态**重算的座位池（"手牌非空的其他角色"）已经
    不含座位 3 ⇒ 整条流被判 ``"cancel"``（"零副作用、技能可再发动"）⇒ ``effect`` 不再重入，
    牌停在**牌堆底**。终局互校因此判红："牌堆与从 delta 重建的结果不一致"（重建器按
    ``SelectOption(deck_top)`` 补偿、把牌落到堆顶，引擎却没置顶）。

    红/绿口径：修复前 ``_play_and_check`` 抛 :class:`FuzzInvariantError`（就是 ``probe_red.py``
    的那一条），修复后整局不变量全绿；"牌真的在牌堆顶"这一条由
    ``tests/test_hero_jie.py::test_gongxin_deck_top_lands_on_top_after_a_suspending_move_after_hook``
    直接断言在 ``state.deck[0]`` 上。

    票 02 起补偿已删（落点只从 delta 的 ``to_top`` 读）。**这条种子只证"删掉补偿后不再
    炸"，证不了"落点真的来自记录"**：这一局走到 3 次 ``deck_top``，但那三张牌后来都被
    摸走 / 被重洗冲掉了顺序差（``merge_reshuffle`` 按记录还原整段新顺序），故"落点写错"
    在终局牌堆上看不出来。真正的判据是合成用例
    :func:`test_the_rebuilder_takes_the_landing_spot_from_the_delta`。
    """
    _play_and_check(15211799974272561945, players=8, deadline=time.monotonic() + 120)


def test_the_seeded_harvest_target_that_dies_before_its_pick_is_skipped():
    """回归（合并门禁的 fuzz 抓到；**预现存于** `201046a`）：五谷丰登的"死者不再拿牌"。

    原始种子 ``18174453931029153341`` 在添加陆抗移动版（默认池 82 → 83）之后**不再走到
    座位 1 阵亡**（发牌变了），故换成同形状的新种子 ``389``；SP武将组1（默认池 109 → 110）
    又一次挪了发牌 ⇒ 换成 ``391``。2026-12-12（全量门禁抓出来的红）：默认池继续长到 162
    （张翼 / 麹义）⇒ ``391`` 这一局不再走到【五谷丰登】⇒ 按同一纪律换成 **``410``**
    （实跑：8 人局、局内有【五谷丰登】、座位 1 阵亡、不变量全绿）。
    **2026-12-13**（魔曹植 / 界董卓 / 曹植等 12 名将进池）：``410`` 这一局座位 1 不死了
    ⇒ 按同一纪律重扫 ``391–470``（探针 `.scratch/pve-pool-2026-12-13/scan_harvest_seed.py`，
    逐局判"用过【五谷丰登】∧ 座位 1 阵亡 ∧ 不变量全绿"）：``392`` 是离旧种子最近的同形状
    种子（``393`` / ``396`` / ``398`` 也命中；``397`` 反而暴露另一条独立红——见下），故换成
    **``392``**。

    **2026-12-16**（界山包四将 + 魔·关羽进池）：``392`` 这一局不再走到【五谷丰登】
    ⇒ 按同一纪律重扫 ``392–470``：``393`` 是离旧种子最近的同形状命中
    （``393`` / ``395`` / ``396`` / ``398`` … 都命中），故换成 **``393``**。

    （附记：扫描里 ``397`` 报"牌堆与从 delta 重建的结果不一致（状态变了却没有 delta）"，
    与本条换种无关、也**没有**修——不在本批 14 条里，留作后续票的线索。）

    五谷丰登的逐目标是"使用时"冻结的目标表；目标可能在轮到自己取牌前已经阵亡（前序目标的
    伤害 / 濒死结算把它打死，无懈窗口随后才收尾）。旧实现仍向死者发 ``SELECT_CARDS``，
    把一张牌从处理区 ``PUT`` 进**死者手牌** ⇒ "阵亡者三区为空"判红。修复 =
    :func:`sgs.effects.ops.pick_harvest` 跳过阵亡目标：它那一份留在处理区，由
    ``finish_harvest`` 一并弃掉（与"被无懈跳过者不占份额"同一姿态）。

    这一局只钉"死者不再拿牌"；不重录任何基准、不改 `tests/replays/`。
    """
    engine = _play_and_check(393, players=8, deadline=time.monotonic() + 120)
    used = {
        record.action.card.type
        for record in engine.records
        if getattr(record, "kind", None) == "action"
        and getattr(getattr(record, "action", None), "card", None) is not None
    }
    assert "harvest" in used, "这个种子必须真的用过【五谷丰登】"
    assert engine.state.players[1].alive is False, "这个种子必须真的走到座位 1 阵亡"
    assert not engine.state.players[1].hand, "阵亡者三区为空"
    assert not engine.state.players[1].equip and not engine.state.players[1].judge


def test_the_seeded_hand_swap_replays_onto_the_right_seat():
    """回归（`fuzz-hand-swap-replay` 票 01）：``hand_swap`` 的整手互换能被重建器还原。

    修复前这一局在 ``seq=1199`` 报「delta 声称从 hand 移走牌 101，但它不在那里」——重建器
    只认 ``card_move`` 三档，整手互换一直停在交换前，被换过的牌一移动就错位。修复 =
    :meth:`_Piles.swap` 按记录的两侧计数对调两条手牌列表（delta 只带计数，没有牌 id）。

    判据仍由 :func:`_play_and_check` 的座位级互校回答；这里只多钉一条"本局真的走到过交换"，
    免得将来种子漂移后回归悄悄失去覆盖。
    """
    # 2026-12-18 全量门禁：旧种子 1453563488361196451 在新增武将后不再走到 hand_swap
    # ⇒ 换种不换判据（新种子仍是 6 人、走到 3 次交换）。
    engine = _play_and_check(1453563488361196481, players=6, deadline=time.monotonic() + 120)
    swaps = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "hand_swap"
    ]
    assert swaps, "这个种子必须真的走到一次手牌交换（否则这条回归失去覆盖）"


def test_the_seeded_hand_swap_gain_lands_after_hook_draws():
    """回归（2026-12-16 全量门禁）：交换的扣置段触发【伤逝】摸牌时，获得段追加在摸牌之后。

    种子 ``3939546556744738471`` / 8 人：鲁芝【清忠】的交换扣置段让张春华移动版失去全部
    手牌，触发【伤逝】摸两张牌；获得段随后把换入的牌**追加**到这两张之后。重建器若在
    ``hand_swap`` delta 处直接对调两条手牌，就会把换入牌排到钩子摸到的牌前面 ⇒ 终局
    手牌列表的顺序不一致。修复 = 获得段由它自己的 ``MOVE_AFTER`` 时机记录落地
    （见 :meth:`_Piles.note_record`）。

    判据仍由 :func:`_play_and_check` 的座位级互校回答；这里只多钉一条"本局真的在一次
    交换后触发过【伤逝】"，免得种子漂移后回归悄悄失去覆盖。
    """
    engine = _play_and_check(3939546556744738471, players=8, deadline=time.monotonic() + 120)
    swaps = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "hand_swap"
    ]
    assert swaps, "这个种子必须真的走到手牌交换"
    last_swap = max(swaps, key=lambda record: record.seq)
    assert any(
        record.kind == "query"
        and getattr(record, "seq", 0) > last_swap.seq
        and str(getattr(record.query, "skill_id", ""))
        == "hero.zhangchunhua_mobile.shangshi"
        for record in engine.records
    ), "最后一次交换后必须触发过张春华移动版【伤逝】（扣置段钩子摸牌）"


def test_the_seeded_hand_swap_without_move_after_providers_rebuilds():
    """回归（2026-12-16 全量门禁第二批随机种子）：本局没有 MOVE_AFTER 提供者时交换照样落地。

    种子 ``12368771446237780823`` / 6 人：清忠式交换的扣置段没有任何 ``MOVE_AFTER`` 真提供者
    ⇒ 记录流里一条 ``MOVE_AFTER`` 时机记录都不落。重建器若只等"两次时机匹配"才收获得段，
    就会把双方手牌一直扣在处理区，后续 ``hand(4) → processing`` 的 UseCard 找不到牌 52。
    修复 = :meth:`_Piles.note_record` 在看到交换后的**第一条记录**不是匹配的扣置段时机时，
    立即按无提供者的语义落地获得段。

    判据 = :func:`_play_and_check` 的座位级互校；这里只钉"本局真的走到过交换"。
    """
    engine = _play_and_check(12368771446237780823, players=6, deadline=time.monotonic() + 120)
    swaps = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "hand_swap"
    ]
    assert swaps, "这个种子必须真的走到手牌交换（否则这条回归失去覆盖）"


def test_the_seeded_duwu_flow_survives_a_subject_hook_suspension():
    """回归（2026-12-16 全量门禁第三批随机种子）：主体钩子挂起时不把主体残留在承载帧。

    种子 ``9392206255923126733`` / 8 人：诸葛恪移动版【黩武】的 effect 弃牌触发谋诸葛瑾
    【弘援】②（按主体展开的 MOVE_AFTER 钩子）并挂起。钩子挂起时若把 ``_match_subject``
    留在**黩武的 SKILL 帧**上，黩武续跑时 `_flow_option_id` 会给已答过的 ``duwu:seat``
    拼出 `:2` ⇒ 缓存认不出、按活状态重算池得到 cancel ⇒ `run_flow` 抛 RuntimeError。
    修复 = `_run_items` 在 ``"stay"`` 分支也还原主体（钩子续跑会按 item 重写）。

    判据 = :func:`_play_and_check`；另钉本局确实走到过黩武与弘援两条技能。
    """
    engine = _play_and_check(9392206255923126733, players=8, deadline=time.monotonic() + 120)
    actions = [
        str(getattr(record.action, "skill_id", ""))
        for record in engine.records
        if record.kind == "action"
    ]
    queries = [
        str(getattr(record.query, "skill_id", ""))
        for record in engine.records
        if record.kind == "query"
    ]
    assert "hero.zhugeke_mobile.duwu" in actions, "这个种子必须真的发动过黩武"
    assert any(
        skill_id.startswith("hongyuan:activate_loss")
        for skill_id in queries
    ), "这个种子必须真的触发过谋诸葛瑾【弘援】的子句"


def test_the_seeded_created_cards_land_at_unrecorded_deck_positions():
    """回归（2026-12-13 全量档）：愁醴注入的牌**插入位不在记录里**，重建不能因此判红。

    修复前：``cards_created`` 只把四张追加到重建牌堆尾，终局逐位比较必然与真实牌堆不同 ⇒
    「牌堆与从 delta 重建的结果不一致（状态变了却没有 delta）」。修复 = 终局比较对
    **注入牌**放宽位置（其余牌仍逐位、注入牌的存在集合仍相等），见
    :func:`_decks_agree_up_to_created`。

    这一局是门禁里真抓到的那颗：8 人、局内确实有魔曹植（seq=19 落了一条 ``cards_created``），
    且四张里有一张一直留在牌堆里的随机插入位。
    """
    engine = _play_and_check(
        14252206634919760101, players=8, deadline=time.monotonic() + 120
    )
    created = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "cards_created"
    ]
    assert created, "这个种子必须真的走到一次「凭空注入」（否则这条回归失去覆盖）"


def _run_constructed(engine: _FuzzEngine, seats: int) -> None:
    """把一个人造中间态跑到结算栈清空（最多 2 000 步，防"永远收不了尾"吊死测试）。"""
    players = [RecordingPlayer() for _ in range(seats)]
    for _ in range(2_000):
        if not engine.stack.frames:
            return
        if engine.pending is None:
            engine._step()
            continue
        query = engine.pending
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("构造局面的结算在 2 000 步内没有跑完")


def test_dead_players_are_never_asked_and_never_receive_cards():
    """合成局（dead-actor-in-flight 票 01）：窗口外不询问死者、不向死者授予。

    局面直接摆成"使用结算进行到一半"（票 92 的现场）：座位 0 已阵亡、三区皆空，一张
    【顺手牵羊】已离开手牌、躺在处理区，``RESOLVE`` 帧的当前目标是座位 1。旧实现会向
    已阵亡的座位 0 发 ``SELECT_CARDS``，再把座位 1 的武器搬进**死者手牌**——询问口与
    授予口两条硬约束同时被破。新实现把这次询问判成 ``Cancelled``、该效果段不执行：
    牌留原处、死者三区仍空、一条询问都不落到死者。

    ``_FuzzEngine`` 每落一条记录就跑一次 :func:`_check_dead_actor_invariants`，故本用例
    断言的不只是这三条终局事实，也是**记录流里任何一条中间记录**都不破约束。
    """
    snatch = cards_of_type(PACK, "snatch")[0]
    weapon = cards_of_type(PACK, "double_sword")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(alive=False, hp=0), SeatSpec(equip=(weapon,)), SeatSpec()],
        deck=tuple(
            card_id for card_id in range(CARD_COUNT) if card_id not in (snatch, weapon)
        ),
        processing=(snatch,),
        turn_seat=1,
    )
    engine = _FuzzEngine.from_state(state, seed=1)
    engine.game_seed = 0
    engine.game_players = 3
    _check_live_invariants(engine, None)
    engine.push_frame(
        FrameKind.RESOLVE,
        {
            "card": state.card(snatch),
            "source": 0,
            "targets": (1,),
            "cursor": 0,
        },
        timing=Timing.RESOLVE_START,
    )
    _run_constructed(engine, 3)

    assert not [
        record
        for record in engine.records
        if record.kind == "query" and record.query.actor == 0
    ], "窗口外不向死者发询问"
    assert weapon in engine.state.player(1).equip, "目标牌留原处（不派生『获得』）"
    assert engine.state.player(1).hand == []
    dead = engine.state.player(0)
    assert (dead.hand, dead.equip, dead.judge) == ([], [], []), "死者三区空"


def test_the_seeded_seven_player_zuilun_arrange_resumes_after_a_hung_move():
    """回归（合并门禁的 fuzz 抓到；**预现存于** `3e45ad1`）：两行排列续跑时按活状态重算张数。

    seed=7342344365988868600 / 7 人局里有诸葛瞻【罪论】：它的效果先把"获得"那叠移进手牌，
    移动触发 ``MOVE_AFTER`` 钩子时挂起；续跑时流水线从头重跑第一步，旧实现那里按**活状态**
    现算 ``count`` / ``top``，而牌面读的是首跑缓存（三张）——牌堆此时已被效果搬走几张 ⇒
    ``ValueError: TwoRowArrange 的张数 / 上排张数与实际牌面不符（声明写错了）``。

    修复 = ``sgs.skills.flow.TWO_ROW_TOP_KEY``：牌面与上排张数在**首跑一起定格**、重入照抄
    （`CODING_STANDARDS.md` §3 的帧私有键纪律）。本用例只钉"这一局现在跑完且不变量全绿"，
    不重录任何基准、不改 `tests/replays/`。
    """
    _play_and_check(7342344365988868600, players=7, deadline=time.monotonic() + 120)


def test_the_player_rotation_covers_the_six_identity_branches():
    """六档轮转是确定性的，且 2 人档（无身份分支）确在轮转里（票 17 §2）。"""
    rotation = [_players_for(index) for index in range(len(PLAYER_ROTATION))]

    assert set(rotation) == set(PLAYER_ROTATION)
    assert len(rotation) == len(set(rotation))
    assert 2 in rotation


# ---------------------------------------------------------------------------
# 元测试：fuzz 检查器不空转
# ---------------------------------------------------------------------------


def _drop_one_card(state: GameState) -> None:
    for pile in (state.discard, state.deck, state.processing):
        if pile:
            pile.pop()
            return
    for player in state.players:
        if player.hand:
            player.hand.pop()
            return
    raise AssertionError("没有可丢的牌，测试前提不成立")


def _duplicate_one_card(state: GameState) -> None:
    for pile in (state.discard, state.deck, state.processing):
        if pile:
            pile.append(pile[0])
            return
    for player in state.players:
        if player.hand:
            player.hand.append(player.hand[0])
            return
    raise AssertionError("没有可复制的牌，测试前提不成立")


def test_the_live_checker_catches_a_lost_card():
    engine = _play(1)
    _drop_one_card(engine.state)

    with pytest.raises(FuzzInvariantError, match="区域互斥"):
        _check_live_invariants(engine, engine.records[-1])


def test_the_live_checker_catches_a_duplicated_card():
    engine = _play(1)
    _duplicate_one_card(engine.state)

    with pytest.raises(FuzzInvariantError, match="区域互斥"):
        _check_live_invariants(engine, engine.records[-1])


def test_the_live_checker_covers_the_equipment_and_judge_zones():
    """区域互斥扩到六个区：把一张已在别处的牌塞进装备区 / 判定区必须被抓到（票 21）。"""
    engine = _play(1)
    pile = engine.state.discard or engine.state.deck or engine.state.processing
    assert pile, "这一局必然有牌落在共享区"
    survivor = next(player for player in engine.state.players if player.alive)
    survivor.equip.append(pile[0])

    with pytest.raises(FuzzInvariantError, match="区域互斥"):
        _check_live_invariants(engine, engine.records[-1])


def test_the_live_checker_catches_hp_above_the_maximum():
    engine = _play(1)
    player = engine.state.players[0]
    player.hp = player.hp_max + 1

    with pytest.raises(FuzzInvariantError, match="超过上限"):
        _check_live_invariants(engine, engine.records[-1])


def test_the_live_checker_allows_the_paired_clamp_after_a_hp_max_reduction():
    """减上限的 ``hp_max_change`` 与 ``hp_change`` 之间的瞬态是合法的。

    正例 = 上一条记录恰为该座的减上限（``after == 当前上限``）；反例 = 记录不是该座的
    ``hp_max_change``——仍然判红（判据没有放宽）。两档都覆盖：满体力（4/4 → 3/3）与
    不满体力（3/4 → 2/2，用户 2026-11-14 裁定后同样先减上限再夹体力）。
    """
    from sgs.engine import HpMaxChangeRecord

    engine = _play(1)
    # **必须是活着的座位**（2026-12-06 全量门禁）：这一局打到终局，座位 0 可能已经阵亡，
    # 而 `_check_live_invariants` 的 dead-actor 判据会把"给死者发 hp_max_change"判红。
    # 本用例测的是"减上限的瞬态夹取"，与死活无关 ⇒ 取第一个存活座位。
    player = next(p for p in engine.state.players if p.alive)

    # ① 满体力：4/4 减 1 ⇒ 先写上限 3、体力仍 4（待夹）。
    player.hp = 4
    player.hp_max = 3
    reduction = HpMaxChangeRecord(
        seq=1, frame_id=0, depth=0, seat=player.seat, before=4, after=3, amount=1
    )
    _check_live_invariants(engine, reduction)
    player.hp = 3
    _check_live_invariants(engine, reduction)

    # ② 不满体力：3/4 减 2 ⇒ 先写上限 2、体力仍 3（待夹）。
    player.hp = 3
    player.hp_max = 2
    big = HpMaxChangeRecord(
        seq=2, frame_id=0, depth=0, seat=player.seat, before=4, after=2, amount=2
    )
    _check_live_invariants(engine, big)
    player.hp = 2
    _check_live_invariants(engine, big)

    # ③ 别的记录解释不了越上限 ⇒ 判红。
    player.hp = 3
    player.hp_max = 2
    with pytest.raises(FuzzInvariantError, match="超过上限"):
        _check_live_invariants(engine, engine.records[-1])


def test_the_live_checker_catches_an_inconsistent_hand_count_at_the_discard_boundary():
    """检查器在弃牌边界读**计数口径自洽**（用户 2026-11-20 裁定后收窄的那一条）。

    旧口径检查"回合边界计数 ≤ 上限"；票 92 把弃牌阶段改成"只问一次、弃完不重检验"之后，
    超额是**规则允许**的（一次弃到上限又被摸牌 ⇒ 结束时高于上限），故那条不再成立。
    留下的是"计数不能超过手牌张数"——把 `hand_count` 改坏时必须被抓到。
    """
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hp=4, hp_max=4, hand=(0,)), SeatSpec(hp=4)],
        deck=tuple(range(1, CARD_COUNT)),
        turn_seat=0,
    )
    engine = _FuzzEngine.from_state(state, seed=1)
    engine.game_seed = 1
    engine.game_players = 2
    boundary = TimingRecord(seq=999, timing=Timing.PHASE_DISCARD_END, frame_id=0, depth=0)

    # 计数口径自洽 ⇒ 边界处不报红（新口径下"超额"不再判红）。
    _check_live_invariants(engine, boundary)

    # 把计数查询的输入弄坏（往手里塞一张**不存在的**牌号不影响计数；真正的坏态是
    # 「计数 > 张数」，这里用伪造的 player.hand 与计数探针做不到，故直接验证判据本身）。
    import test_fuzz as fuzz_module

    original = fuzz_module.hand_count

    def _bogus(state_, player_):
        del state_, player_
        return 99

    fuzz_module.hand_count = _bogus
    try:
        with pytest.raises(FuzzInvariantError, match="计数"):
            _check_live_invariants(engine, boundary)
    finally:
        fuzz_module.hand_count = original


def test_the_live_checker_catches_a_dead_player_holding_cards():
    """阵亡者三区为空（票 32 §2）：给阵亡者留一张手牌必须被抓到。"""
    engine = _play(1)
    victim = engine.state.players[1]
    victim.alive = False
    # 本用例只借一张**真实存在**的实体牌（区域来源不影响「阵亡者三区为空」这条判据）；
    # 种子的对局走向会随规则实现变化，牌堆可能恰好被摸空（票 01 的 N 候选面就改了这一局的
    # 随机轨迹），故按"牌堆 → 弃牌堆"的次序取。
    card_id = (engine.state.deck or engine.state.discard)[-1]
    if card_id in engine.state.deck:
        engine.state.deck.remove(card_id)
    else:
        engine.state.discard.remove(card_id)
    victim.hand.append(card_id)

    with pytest.raises(FuzzInvariantError, match="已阵亡"):
        _check_live_invariants(engine, engine.records[-1])


def test_the_replay_check_catches_live_state_drifting_from_the_deltas():
    engine = _play(1)
    engine.state.discard.append(0)  # 状态变了却没有 delta

    with pytest.raises(FuzzInvariantError, match="不一致"):
        _replay_deltas_and_cross_check(engine, engine.game_seed, engine.game_players)


def test_the_rebuilder_takes_the_landing_spot_from_the_delta():
    """重建器的落点**只读 delta**（``to_top``）：删掉 ``SelectOption(deck_top)`` 特判后仍成立。

    合成一条最小记录流：开局洗牌 → 牌堆顶那张进手牌（座位 0）→ 同一次移动进牌堆**顶**
    （"置于牌堆顶"的跨区形状）。``to_top=True`` 的重建必须与活状态一致；把落点改成缺省
    （``False``）就**必须**判红——否则"删掉特判"没有判据。

    为什么需要这条合成用例：两条实机种子的牌堆中途被重洗，顺序差的记忆会被冲掉
    （``merge_reshuffle`` 按记录还原整段新顺序），故它们只证"不再补偿也不炸"，证不了
    "落点真的来自记录"。
    """
    card = 0  # 牌 id 就是数据表下标
    deck_order = (card, *(card_id for card_id in range(CARD_COUNT) if card_id != card))
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(), SeatSpec()],
        deck=deck_order,
        turn_seat=0,
        rule_config=RuleConfig(player_count=2),
    )
    deck_ref = ZoneRef(Zone.DECK)
    hand_ref = ZoneRef(Zone.HAND, 0)
    records: list[JournalRecord] = [
        DeckShuffleRecord(
            seq=1,
            frame_id=0,
            depth=0,
            cards=state.refs(deck_order),
            from_zone=None,
            to_zone=deck_ref,
        ),
        CardMoveRecord(
            seq=2,
            frame_id=0,
            depth=0,
            cards=(state.card(card),),
            from_zone=deck_ref,
            to_zone=hand_ref,
            reason=MoveReason.DRAW,
            owner=0,
        ),
        CardMoveRecord(
            seq=3,
            frame_id=0,
            depth=0,
            cards=(state.card(card),),
            from_zone=hand_ref,
            to_zone=deck_ref,
            reason=MoveReason.PUT,
            owner=0,
            to_top=True,
        ),
    ]

    # 绿：记录说了落点，重建牌堆 == 活牌堆（[card, *其余]）。
    _replay_deltas_and_cross_check(
        SimpleNamespace(records=records, state=state), 1, 2
    )

    # 红：同一条移动不带落点（缺省 = 追加到牌堆尾）⇒ 重建与活状态不一致。
    without = records[:2] + [records[2].model_copy(update={"to_top": False})]
    with pytest.raises(FuzzInvariantError, match="牌堆与从 delta 重建的结果不一致"):
        _replay_deltas_and_cross_check(
            SimpleNamespace(records=without, state=state), 1, 2
        )


def test_the_failure_message_carries_the_seed_the_player_count_and_the_step():
    engine = _play(1)
    _drop_one_card(engine.state)

    with pytest.raises(FuzzInvariantError) as caught:
        _check_live_invariants(engine, engine.records[-1])

    message = str(caught.value)
    assert "seed=1" in message
    assert f"n={engine.game_players}" in message
    assert f"步号 seq={engine.records[-1].seq}" in message
    assert "python -m sgs --seed 1" in message


def _query_record(state, actions) -> QueryRecord:
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="测试用",
        legal_actions=tuple(actions),
        view=project(state, 0),
    )
    return QueryRecord(seq=1, query=query)


def test_the_candidate_cap_checker_catches_a_query_above_the_cap():
    """合成反例：超过闸值的询问必红（票 04 §验收 7 不空转）。"""
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    record = _query_record(
        state, [EndPhase(answers_seq=1) for _ in range(CANDIDATE_CAP + 1)]
    )

    with pytest.raises(FuzzInvariantError, match="候选数"):
        _check_candidate_cap(record, 1, 2)

    green = _query_record(state, [EndPhase(answers_seq=1) for _ in range(CANDIDATE_CAP)])
    _check_candidate_cap(green, 1, 2)


def test_the_halberd_target_count_stays_under_the_candidate_cap():
    """W7-01：方天把【杀】放宽到 1..3，仍在 ``CANDIDATE_CAP`` 之内（spec §7 的组合数上界）。

    8 人局（座位 0 的【杀】池 7 人）、max = 3 ⇒ 7 + 21 + 35 = **63** 条目标组合（再加一条
    结束阶段）≤ 128；借刀窗口是 1 + 6 + 15 = **22** 条。两条上界都用**确定性**样本量出来，
    不靠随机局恰好撞上：
    前者过检查器本身（与随机 fuzz 同一口径），后者用共享组合构建子直接数。
    """
    from sgs.effects import legal_actions_for, target_combos
    from sgs.state import QueryKind, UseCard

    slash = next(i for i, card in enumerate(PACK.deck.cards) if card.type == "slash")
    halberd = next(i for i, card in enumerate(PACK.deck.cards) if card.type == "halberd")
    seats = [SeatSpec(hand=(slash,), equip=(halberd,))]
    seats.extend(SeatSpec() for _ in range(7))
    state = build_state(
        pack=PACK,
        seats=seats,
        turn_seat=0,
        rule_config=RuleConfig(player_count=8),
    )
    actions = legal_actions_for(state, 0, QueryKind.PLAY_PHASE, answers_seq=1)
    combos = [
        action.targets
        for action in actions
        if isinstance(action, UseCard) and action.card.type == "slash"
    ]

    assert len(combos) == 63, "7 人池、1..3 目标 ⇒ 7 + 21 + 35 条"
    _check_candidate_cap(_query_record(state, actions), 1, 8)  # 不抛 = 在闸值内
    assert len(target_combos(tuple(range(7)), 1, 3, required=(0,))) == 22, (
        "借刀窗口：Bn + 0..2 个其它目标 ⇒ 1 + 6 + 15 条"
    )


def test_the_candidate_cap_checker_catches_a_two_dimensional_skill_above_the_cap():
    """两维相乘的技能候选超闸必红（票 14 §3：豁免变宽之后咬合力还在）。

    ``picks``（成本）与 ``choices``（目标）两个维度都在变的 ``ActivateSkill`` 是上界
    真正要管的形状；构造一组超过 128 的两维候选，检查器必须报错。
    【仁德】是本轮**有意**豁免的例外。票 03 迁走【结姻】后，本族已**没有**真实的
    两维相乘技能（那条 id 只作合成载荷的载体），故这里纯粹给检查器造样本、不再指向
    任何在产的降级路径。
    """
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    action = ActivateSkill(
        skill_id="hero.sunshangxiang.jieyin", picks=(0,), choices=("seat:1",), answers_seq=1
    )
    record = _query_record(state, [action for _ in range(CANDIDATE_CAP + 1)])

    with pytest.raises(FuzzInvariantError, match="候选数"):
        _check_candidate_cap(record, 1, 2)


def test_the_decline_sorts_last_checker_catches_a_pass_before_real_candidates():
    """合成反例（retro S4）：「放弃」排在真候选**之前**必红 —— 这正是 `_sort_key` 曾经的坑。"""
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    record = _query_record(state, [Pass(answers_seq=1), EndPhase(answers_seq=1)])

    with pytest.raises(FuzzInvariantError, match="放弃"):
        _check_decline_sorts_last(record, 1, 2)


def test_the_decline_sorts_last_checker_passes_when_pass_is_last():
    """对照面：「放弃」在最后（`_sort_key` 的兜底档）时放行。"""
    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    record = _query_record(state, [EndPhase(answers_seq=1), Pass(answers_seq=1)])

    _check_decline_sorts_last(record, 1, 2)  # 不抛 = 放行


def test_the_by_design_cap_exemption_is_empty_after_the_rende_migration():
    """retro：例外集合已**空** —— 票 05 把【仁德】改成骨架候选后，"有意超上界"的裁定失去了对象。

    这条取代 `test_the_candidate_cap_checker_exempts_rende_by_design`（它当时钉的是"例外集合
    只该有【仁德】"）。现在钉两件事都成立：集合为空，**且**同样形状的仁德两维候选再也不能靠
    旧裁定逃过上界 —— 否则"空集"只是文档，不是判据。
    """
    assert OVER_CAP_BY_DESIGN == frozenset(), "例外集合应为空（没有『按裁定超上界』的技能）"

    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    action = ActivateSkill(
        skill_id="hero.liubei.rende", picks=(0,), choices=("seat:1",), answers_seq=1
    )
    record = _query_record(state, [action for _ in range(CANDIDATE_CAP + 1)])

    with pytest.raises(FuzzInvariantError, match="候选数"):
        _check_candidate_cap(record, 1, 2)


def test_the_candidate_cap_checker_exempts_the_one_dimensional_enumerations():
    """六族一维枚举都放行，且**豁免表与样本一一对应**（票 14 §3 的审计口径 / C6 + 票 05）。

    这条是豁免规则的机械覆盖：
    ① 表恰六条、每条都有非空理由；
    ② 每条理由对应的候选样本**命中**该族判据；
    ③ 每条样本哪怕堆到 ``CANDIDATE_CAP + 1`` 也不报错（= 真的被放行）。
    """
    assert len(EXEMPT_ONE_DIMENSIONAL_FAMILIES) == 6, (
        "豁免表恰六族（C6 的裁定 + 票 04 的 SelectCards + 票 05 的 Distribute）"
    )
    assert all(family.rationale for family in EXEMPT_ONE_DIMENSIONAL_FAMILIES), (
        "每条豁免都必须写明『为什么不是两维技能组合』"
    )

    state = build_state(pack=PACK, seats=[SeatSpec(), SeatSpec()], turn_seat=0)
    card = state.card(0)
    virtual = CardRef(
        card_id=-1, type="slash", name="杀（丈八蛇矛转化）", virtual_sources=(0, 1)
    )
    over_cap = CANDIDATE_CAP + 1
    samples = {
        "DiscardCards": [
            DiscardCards(cards=(card,), answers_seq=1) for _ in range(over_cap)
        ],
        "ArrangeCards": [
            ArrangeCards(order=(0,), split=0, answers_seq=1) for _ in range(over_cap)
        ],
        "ActivateSkill(choices=())": [
            ActivateSkill(skill_id="hero.sunquan.zhiheng", picks=(0,), answers_seq=1)
            for _ in range(over_cap)
        ],
        "UseCard(virtual_sources≠())": [
            UseCard(card=virtual, targets=(), answers_seq=1) for _ in range(over_cap)
        ],
        "SelectCards": [
            SelectCards(picks=(0,), answers_seq=1) for _ in range(over_cap)
        ],
        "Distribute": [
            Distribute(counts=((0, 1),), answers_seq=1) for _ in range(over_cap)
        ],
    }

    assert set(samples) == {family.label for family in EXEMPT_ONE_DIMENSIONAL_FAMILIES}, (
        "样本表与豁免表必须逐条对应（增删一族时两处同改）"
    )
    for family in EXEMPT_ONE_DIMENSIONAL_FAMILIES:
        actions = samples[family.label]
        assert all(family.matches(action) for action in actions), (
            f"{family.label} 的样本必须命中该族判据"
        )
        _check_candidate_cap(_query_record(state, actions), 1, 2)  # 不抛 = 放行


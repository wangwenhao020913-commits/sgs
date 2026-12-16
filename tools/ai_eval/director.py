"""导演（ai-qeval 票 05 / spec §2.5 / §2.8）：重放到决定点、注入一个引擎 Action、继续到终局。

两条入口共用同一条重放路，**不改引擎**（只用 `Engine.new_game` / `engine.run` /
`engine.state` 与参与者包装）：

- :func:`reference_game` —— 产品发牌 + 参照策略（`HeuristicPlayer` + `ai_stream(seed, seat)`）
  打完整一局，收下每个询问的决定点（`seq` / 座位 / 询问类型 / 全部合法候选 / 参照策略选中
  的候选）与终局 `winners`。金标选点（票 05）与考战（票 08）都从这张表里取点。
- :func:`directed_game` —— 从同一颗种子重放；到 `seq` 那一问，把该座位的应答换成导演给的
  引擎 `Action`（canonical JSON，`answers_seq` 对齐、复合动作原样；必须在
  `query.legal_actions` 里找得到，找不到 ⇒ fail-closed）；其余座位继续参照策略；打到终局。

**续播（金标 R=16 的「共同续播种子」；spec §2.5）**：引擎没有状态克隆、也不能中途换种子，
故「续播」= 分叉那一刻重采样**还没摸到的未来**：

1. 还没摸到的牌堆顺序用续播种子洗一遍（:data:`CONTINUATION_DECK_STREAM` 子流）；
2. 三个座位的平分抽签流换成 ``ai_stream(continuation_seed, seat)``。

同一次询问的 R 条分支共用**同一组**续播种子（共同随机数）：同一颗续播种子下，不同候选看的是
同一个未来，候选之间的差因此配对可比。``continuation_seed=None`` ⇒ 不重采样（照参照对局
自己的未来走——复现参照那一手用）。引擎自己的其余子流（中局重洗 / 隐藏槽乱序 / 随机技能）
仍按原种子走：它们是同一局里的确定性事实，不随续播种子变。

**信息边界**：参照策略只读 `query.view`；导演只多读 `engine.state.deck`（要重采样它）与
`engine.pending_outcome`（终局标签）。注入面就是引擎 `Action` 的 JSON，不是第二套语言。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sgs.agents import HeuristicPlayer
from sgs.data import ContentPack, load_content_pack
from sgs.engine import Engine, RandomSource, ai_stream
from sgs.state import Query, QueryKind

from .doudizhu import DECK_PROFILE, PLAYERS, doudizhu_deal, doudizhu_spec
from .errors import AiEvalSpecError

__all__ = [
    "CONTINUATION_DECK_STREAM",
    "Point",
    "DirectedResult",
    "ReferenceGame",
    "canonical_action",
    "directed_game",
    "point_query",
    "reference_game",
    "resample_deck",
]

CONTINUATION_DECK_STREAM = "qeval_gold_deck"
"""续播重采样「还没摸到的牌堆顺序」的专用子流名（与洗牌 / 选牌 / 抽签子流分开）。"""

_PACK: ContentPack | None = None
"""进程内只加载一次内容包（``ProcessPoolExecutor`` 用 fork，worker 继承父进程这一份）。"""


def _pack() -> ContentPack:
    global _PACK
    if _PACK is None:
        _PACK = load_content_pack(deck_profile=DECK_PROFILE)
    return _PACK


def canonical_action(action: Any) -> str:
    """引擎 ``Action`` 的**字符串面**（canonical JSON：sort_keys + 紧凑分隔符 + 非 ASCII 原样）。

    与记录流 / `sgs_batch.canonical_json` 同一口径：同一动作在任何进程里都是同一串，
    金标样本与注入参数只带这串，不带模型对象（跨进程可 pickle）。
    """
    return json.dumps(
        action.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def resample_deck(deck: Sequence[int], continuation_seed: int) -> tuple[int, ...]:
    """续播种子下的「还没摸到的牌堆顺序」（同种子同顺序；不改入参）。"""
    shuffled = list(deck)
    RandomSource(continuation_seed).substream(CONTINUATION_DECK_STREAM).shuffle(shuffled)
    return tuple(shuffled)


@dataclass(frozen=True)
class Point:
    """参考对局里的一个决定点（一次询问）。"""

    seed: int
    seq: int
    seat: int
    kind: str
    """询问类型（``QueryKind`` 的名字）。"""
    role: str
    """角色：``landlord``（地主）/ ``farmer``（农民）。"""
    side: str
    """该座位所在的一侧（``ally`` / ``enemy``，取 ``PveConfig.identities`` 原值）。"""
    candidates: tuple[str, ...]
    """`query.legal_actions` **原序**的每个合法候选（canonical JSON）。"""
    chosen: int | None
    """参照策略那一问所选在 `candidates` 里的下标（0 基）；它答的是自拼的复合动作
    （`legal_actions` 之外，引擎的复合例外接受）时为 ``None``。"""
    chosen_action: str
    """参照策略那一问的应答（canonical JSON；与 `candidates[chosen]` 同串，或是一条复合动作）。"""


@dataclass(frozen=True)
class ReferenceGame:
    """一颗种子的参照对局（产品发牌 + 参照策略，打完）。"""

    seed: int
    sides: tuple[str, ...]
    landlord_seat: int
    winners: tuple[int, ...]
    points: tuple[Point, ...]


@dataclass(frozen=True)
class DirectedResult:
    """一次导演重放的终局事实。"""

    seed: int
    finished: bool
    winners: tuple[int, ...]
    side: str | None
    """胜方一侧（``outcome.side``；未终局为 ``None``）。"""
    injected: bool
    """注入那一问真的走到了并被答了。"""
    answered: int
    """本局一共应答了多少次询问（诊断用）。"""


def _new_engine(seed: int) -> Engine:
    """产品发牌建局（与 `sgs_batch.run_one` 同一条 `Engine.new_game` 入参）。"""
    spec = doudizhu_spec(seed)
    return Engine.new_game(
        seed=spec.seed,
        rule_config=spec.rule_config,
        pack=_pack(),
        heroes=spec.heroes,
        hero_pool=spec.hero_pool,
        journal=False,
    )


def _role_of(seat: int, landlord_seat: int) -> str:
    return "landlord" if seat == landlord_seat else "farmer"


def _check_seat(seat: Any) -> int:
    if isinstance(seat, bool) or not isinstance(seat, int) or not 0 <= seat < PLAYERS:
        raise AiEvalSpecError(f"座位越界：seat={seat!r}（斗地主 {PLAYERS} 个座位）")
    return seat


class _Reference:
    """参照策略参与者：答完**回传原动作**，旁路记一个决定点。"""

    def __init__(
        self,
        seed: int,
        seat: int,
        deal,
        sink: list[Point],
        observer: Callable[[Query, Any, Point], None] | None = None,
    ) -> None:
        self._seat = seat
        self._landlord = deal.landlord_seat
        self._side = deal.sides[seat]
        self._inner = HeuristicPlayer(ai_stream(seed, seat))
        self._sink = sink
        self._observer = observer
        self._seed = seed

    def respond(self, query: Query) -> Any:
        action = self._inner.respond(query)
        candidates = tuple(canonical_action(item) for item in query.legal_actions)
        chosen_text = canonical_action(action)
        # 参照策略有时自拼一条复合动作（引擎的复合例外接受，不在 legal_actions 里）：
        # 那是合法的参照应答，只是不在「全候选」里 ⇒ chosen 记 None，原样留 answer。
        chosen = candidates.index(chosen_text) if chosen_text in candidates else None
        point = Point(
            seed=self._seed,
            seq=int(query.seq),
            seat=self._seat,
            kind=QueryKind(query.kind).name,
            role=_role_of(self._seat, self._landlord),
            side=self._side,
            candidates=candidates,
            chosen=chosen,
            chosen_action=chosen_text,
        )
        self._sink.append(point)
        if self._observer is not None:
            self._observer(query, action, point)
        return action


def reference_game(
    seed: int,
    *,
    observer: Callable[[Query, Any, Point], None] | None = None,
) -> ReferenceGame:
    """`seed` 的参照对局（产品发牌 + 参照策略打完）。

    返回的 ``points`` 按 ``seq`` 升序 = 这一局所有的询问（含只有一条合法候选的强制应答）。
    ``observer(query, action, point)`` 可选：每个决定点**原样观测**这一次询问（只读；考卷的
    作答 / Q 读数走这条旁路，不改参照局的决策与记录流）。
    """
    deal = doudizhu_deal(seed)
    engine = _new_engine(seed)
    points: list[Point] = []
    players = [_Reference(seed, seat, deal, points, observer) for seat in range(PLAYERS)]
    engine.run(players)
    outcome = engine.pending_outcome
    if not engine.finished or outcome is None:
        raise AiEvalSpecError(f"seed={seed} 的参照对局没有打完（finished={engine.finished}）")
    return ReferenceGame(
        seed=seed,
        sides=deal.sides,
        landlord_seat=deal.landlord_seat,
        winners=tuple(int(seat) for seat in outcome.winners),
        points=tuple(points),
    )


class _Stop(Exception):
    """重放到目标询问时用的内部让出信号（不逃出本模块）。"""


def point_query(seed: int, *, seq: int, seat: int) -> Query:
    """重放到 `seq` 那一问并停下，返回那一刻的 ``Query``（读 Q / 复核候选用）。

    不注入、不答这一问：只把引擎停在它上面（`engine.pending`）。目标没走到 ⇒ fail-closed。
    """
    _check_seat(seat)
    engine = _new_engine(seed)

    class _StopAt:
        def __init__(self, inner_seat: int) -> None:
            self._seat = inner_seat
            self._inner = HeuristicPlayer(ai_stream(seed, inner_seat))

        def respond(self, query: Query) -> Any:
            if int(query.seq) == int(seq):
                if self._seat != seat:
                    raise AiEvalSpecError(
                        f"seed={seed} seq={seq} 的询问属于座位 {self._seat}，不是 {seat}"
                    )
                raise _Stop
            return self._inner.respond(query)

    try:
        engine.run([_StopAt(inner_seat) for inner_seat in range(PLAYERS)])
    except _Stop:
        pass
    pending = engine.pending
    if pending is None or int(pending.seq) != int(seq):
        raise AiEvalSpecError(f"seed={seed} 的重放没有走到 seq={seq}（注入点不在这一局里）")
    if int(pending.actor) != seat:
        raise AiEvalSpecError(
            f"seed={seed} seq={seq} 的询问是座位 {pending.actor} 答的，不是 {seat}"
        )
    return pending


def _answer_text(answer: Any) -> str:
    return answer if isinstance(answer, str) else canonical_action(answer)


class _DirectedPlayer:
    """导演包装的参与者：前缀走参照流；目标那一问注入动作（并可选重采样未来）；之后续播。"""

    def __init__(
        self,
        *,
        seed: int,
        seat: int,
        engine: Engine,
        target_seq: int,
        target_seat: int,
        answer: str,
        continuation_seed: int | None,
        state: dict[str, Any],
    ) -> None:
        self._seat = seat
        self._engine = engine
        self._target_seq = target_seq
        self._target_seat = target_seat
        self._answer = answer
        self._continuation_seed = continuation_seed
        self._state = state
        self._prefix = HeuristicPlayer(ai_stream(seed, seat))
        self._future = (
            HeuristicPlayer(ai_stream(continuation_seed, seat))
            if continuation_seed is not None
            else None
        )

    def respond(self, query: Query) -> Any:
        self._state["answered"] += 1
        if not self._state["injected"]:
            if int(query.seq) == self._target_seq:
                if self._seat != self._target_seat:
                    raise AiEvalSpecError(
                        f"目标 seq={self._target_seq} 是座位 {self._seat} 的询问，不是 {self._target_seat}"
                    )
                action = _match_candidate(query, self._answer)
                if self._continuation_seed is not None:
                    self._engine.state.deck[:] = resample_deck(
                        self._engine.state.deck, self._continuation_seed
                    )
                self._state["injected"] = True
                return action
            return self._prefix.respond(query)
        if self._future is not None:
            return self._future.respond(query)
        return self._prefix.respond(query)


def _match_candidate(query: Query, answer: str) -> Any:
    """在 ``query.legal_actions`` 里找注入答案（canonical JSON 相等）；找不到 ⇒ fail-closed。"""
    matches = [
        action
        for action in query.legal_actions
        if canonical_action(action) == answer
    ]
    if not matches:
        raise AiEvalSpecError(
            f"注入的答案不在 seq={int(query.seq)} 的合法候选里：{answer[:120]}"
        )
    return matches[0]


def directed_game(
    seed: int,
    *,
    seq: int,
    seat: int,
    answer: Any,
    continuation_seed: int | None = None,
) -> DirectedResult:
    """从 `seed` 重放、在 `seq` 那一问注入 `answer`、打到终局。

    - `answer`：引擎 `Action`，或它 :func:`canonical_action` 后的字符串（必须是那一问的合法
      候选之一；`answers_seq` 对不上 ⇒ 找不到匹配 ⇒ ``AiEvalSpecError``）；
    - `continuation_seed`：金标 R=16 的共同续播种子（见模块 docstring）；``None`` = 不重采样；
    - 目标 `seq` 不在这局里 ⇒ ``AiEvalSpecError``。
    """
    _check_seat(seat)
    answer_text = _answer_text(answer)
    engine = _new_engine(seed)
    state: dict[str, Any] = {"injected": False, "answered": 0}
    players = [
        _DirectedPlayer(
            seed=seed,
            seat=inner_seat,
            engine=engine,
            target_seq=int(seq),
            target_seat=seat,
            answer=answer_text,
            continuation_seed=continuation_seed,
            state=state,
        )
        for inner_seat in range(PLAYERS)
    ]
    engine.run(players)
    if not state["injected"]:
        raise AiEvalSpecError(f"seed={seed} 的重放没有走到 seq={seq}（注入点不在这一局里）")
    outcome = engine.pending_outcome
    if not engine.finished or outcome is None:
        raise AiEvalSpecError(f"seed={seed} seq={seq} 的导演重放没有打完")
    return DirectedResult(
        seed=seed,
        finished=True,
        winners=tuple(int(item) for item in outcome.winners),
        side=outcome.side,
        injected=True,
        answered=int(state["answered"]),
    )

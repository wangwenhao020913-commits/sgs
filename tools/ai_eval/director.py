"""导演（ai-qeval 票 05 / spec §2.5 / §2.8）：重放到决定点、注入一个引擎 Action、继续到终局。

两条入口共用同一条重放路，**不改引擎**（只用 `Engine.new_game` / `engine.run` /
`engine.state` 与参与者包装）：

- :func:`reference_game` —— 产品发牌 + 参照策略（`HeuristicPlayer` + `ai_stream(seed, seat)`）
  打完整一局，收下每个询问的决定点（`seq` / 座位 / 询问类型 / 全部合法候选 / 参照策略选中
  的候选）与终局 `winners`。金标选点（票 05）与考战（票 08）都从这张表里取点。
- :func:`directed_game` —— 从同一颗种子重放；到 `seq` 那一问，把该座位的应答换成导演给的
  引擎 `Action`（canonical JSON，`answers_seq` 对齐、复合动作原样；由
  :func:`match_injected_answer` 按引擎的接受路径核对，找不到 ⇒ fail-closed）；其余座位继续
  参照策略；打到终局。:func:`directed_engine` 是同一趟的引擎面（票 08 的检查点 run 读
  ``engine.records`` / ``engine.state``）。

**续播（金标 R=16 的「共同续播种子」；spec §2.5）**：引擎没有状态克隆、也不能中途换种子，
故「续播」= 分叉那一刻重采样**还没摸到的未来**：

1. 还没摸到的牌堆顺序用续播种子洗一遍（:data:`CONTINUATION_DECK_STREAM` 子流）——
   **保住已暴露的牌堆顶**（:func:`continuation_keep_prefix`：只有【舌剑】公开顶牌 / 询问依赖
   顶牌合法性时才保 1 张、各座位 ``SkillDef.deck_top`` 的可见张数照算；**普通局面是 0 张**，
   整副重采样）。牌堆顶是**当前状态的事实**，不是「还没摸到的未来」：有的技能现算它做候选
   合法性（【舌剑】「点数大于牌堆顶的手牌」→ 提交时引擎按新牌堆顶重验会被拒），有的顶牌
   本身就是「如手牌般使用」的候选来源（【鹰视】）；
2. 三个座位的平分抽签流换成 ``ai_stream(continuation_seed, seat)``。

同一次询问的 R 条分支共用**同一组**续播种子（共同随机数）：同一颗续播种子下，不同候选看的是
同一个未来，候选之间的差因此配对可比。``continuation_seed=None`` ⇒ 不重采样（照参照对局
自己的未来走——复现参照那一手用）。引擎自己的其余子流（中局重洗 / 隐藏槽乱序 / 随机技能）
仍按原种子走：它们是同一局里的确定性事实，不随续播种子变。

**未覆盖（已知限制，不声称解决全部隐藏信息问题）**：已知置顶 / 观看后排列（【观星】等
``SkillDef.deck_arrange``）、``RejudgeSource.DECK_TOP`` 的改判（【缓释】等）、询问
``revealed`` 授予的顶牌情报，以及任何未登记「候选合法性 / 候选来源依赖牌堆顶」的技能——
这些依赖不在 :func:`continuation_keep_prefix` 里。教师评估进入这类点时，须在**看胜负前**把
整个询问暂停并登记原因（进入已冻结的小样按数据无效处理），不单独排除被拒动作、不换 r、
不改门。读点数的是 :func:`top_dependency_declarations`（只读解析当前状态里的
``deck_arrange`` / ``RejudgeSource.DECK_TOP`` / ``rejudge_original_to_deck_top`` 声明）；
``reference_game(..., state_observer=...)`` 把它在**分叉点**的 ``state`` 一并交给旁路
（ai-v18-pilot2 票 02 的选点器要在看任何续播胜负前按状态 + 询问整询问排除）。

**信息边界**：参照策略只读 `query.view`；导演只多读 `engine.state.deck`（要重采样它）与
`engine.pending_outcome`（终局标签）。注入面就是引擎 `Action` 的 JSON，不是第二套语言。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sgs.agents import (
    HeuristicPlayer,
    is_designation_use,
    is_structural_answer,
    is_structured_activation,
    is_transform_use,
)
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
    "continuation_keep_prefix",
    "directed_engine",
    "directed_game",
    "match_injected_answer",
    "point_query",
    "reference_game",
    "resample_deck",
    "top_dependency_declarations",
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


def _deck_top_is_public(state: Any) -> bool:
    """牌堆顶此刻是否**已经对玩家公开**（不靠 ``SkillDef.deck_top`` 声明的那一路）。

    目前唯一来源 = 【舌剑】（``hero.qunying_niheng.shejian``）：**持有者自己的出牌阶段**里
    牌堆顶对所有人可见，且它的代价池现算 ``state.deck[0]``（主动发动 / 代价步 / 目标用
    舌剑方式出闪都读）；舌剑之【杀】**正在结算**时（座位标记 ``shejian_slash_card``）目标
    也能按那个点数出闪，一并算。技能失去或**失效** ⇒ ``resolve_instances`` 默认不返回失效
    实例 ⇒ 不算公开。

    将来再有「牌堆顶公开 / 候选合法性依赖顶牌」的技能 ⇒ 在这里登记（与技能侧的规则同改）。
    """
    from sgs.effects import is_own_play_phase
    from sgs.skills import resolve_instances
    from sgs.skills.active import SHEJIAN

    for instance in resolve_instances(state):
        if str(instance.skill_id) != SHEJIAN:
            continue
        owner = int(instance.owner)
        if is_own_play_phase(state, owner):
            return True
        if getattr(state.player(owner), "shejian_slash_card", None) is not None:
            return True
    return False


def _query_reads_deck_top(query: Any) -> bool:
    """这一问的候选 / 清单里有没有**按牌堆顶算出来的**那份（当前 = 【舌剑】的预发动清单）。"""
    if query is None:
        return False
    from sgs.skills.active import SHEJIAN

    if str(getattr(query, "skill_id", None) or "") == SHEJIAN:
        return True
    for name in ("preactivations", "activation_preactivations", "transform_preactivations"):
        manifest = getattr(query, name, None)
        if isinstance(manifest, dict) and SHEJIAN in manifest:
            return True
    return False


def continuation_keep_prefix(state: Any, query: Any = None) -> int:
    """**续播重采样要保住的牌堆顶张数**（按**分叉前的状态 + 询问**算；与选哪个动作无关）。

    | 场景 | keep |
    |---|---:|
    | 空牌堆 | 0 |
    | 普通局面（没有任何人知道牌堆顶） | **0**（整副重采样——不能把下一张摸到的牌钉死） |
    | 牌堆顶已公开 / 当前询问的合法性依赖它（【舌剑】） | ≥ 1 |
    | ``SkillDef.deck_top`` 可见张数（【鹰视】等） | 实际可见张数 |
    | 多条同时成立 | 取最大值，夹在牌堆张数以内 |

    - 【舌剑】= 持有者自己的出牌阶段（牌堆顶对所有人可见 + 代价池现算 ``state.deck[0]``）或
      舌剑之【杀】正在结算（目标按同一规则出闪）；失去 / **失效**的技能不算（
      :func:`_deck_top_is_public`）；询问自带舌剑预发动清单 / 代价类询问也算
      （:func:`_query_reads_deck_top`）；
    - **可见顶牌**（``deck_top_cards``，如【鹰视】1 级 1 张、3 级 2 张）是「如手牌般使用 / 打出」
      的候选来源（``deck_top_playable_cards``），洗了会换掉当前询问候选里的牌。

    纯读（不搬牌、不消耗随机数）。``query`` 是分叉那一问（可缺省）。
    """
    if not state.deck:
        return 0
    from sgs.effects import deck_top_cards

    keep = 0
    for seat in range(len(state.players)):
        keep = max(keep, len(deck_top_cards(state, seat)))
    if keep == 0 and (_deck_top_is_public(state) or _query_reads_deck_top(query)):
        keep = 1
    return min(keep, len(state.deck))


def top_dependency_declarations(state: Any) -> dict[str, tuple[str, ...]]:
    """当前状态里**活跃技能实例**上的顶牌依赖声明（只读；不看询问、不改状态）。

    给教师选点器（`ai-v18-pilot2` 票 02 / spec §4.3.5）在校验冻结小样时用：它按**当前状态**
    解析 ``resolve_instances``，把三类声明的技能 id 归到三格（每格按 id 升序的元组）：

    - ``deck_arrange``：``SkillDef.deck_arrange is not None``（观星 / 巡询 / 星魂 / 七星 /
      醉论等已知置顶技能）；
    - ``rejudge_deck_top``：``RejudgeSource.DECK_TOP in SkillDef.rejudge_sources``（缓释）；
    - ``rejudge_original_deck_top``：``SkillDef.rejudge_original_to_deck_top`` 不是缺省
      ``DISCARD``，或该技能声明了 ``DECK_TOP`` 来源（缓释同时吃这一格——缺省值与"没声明"
      同值，只能按来源声明认领）。

    这里只交出**事实**（有哪些声明、属于哪个技能）；"哪些已登记 / 新声明该排除"的判据在
    ``sgs_train.ddz_fit.pilot2_top_dependency_reason``（冻结在选点规则里）。``SkillDef.deck_top``
    （【鹰视】）与【舌剑】公开顶牌**不在**这三类里：它们由 :func:`continuation_keep_prefix`
    保住，不属于"未覆盖"依赖。
    """
    from sgs.skills import resolve_instances
    from sgs.skills.catalog import RejudgeOriginal
    from sgs.state.protocol import RejudgeSource

    found: dict[str, set[str]] = {
        "deck_arrange": set(),
        "rejudge_deck_top": set(),
        "rejudge_original_deck_top": set(),
    }
    for instance in resolve_instances(state):
        definition = instance.definition
        skill_id = str(definition.skill_id)
        if getattr(definition, "deck_arrange", None) is not None:
            found["deck_arrange"].add(skill_id)
        if RejudgeSource.DECK_TOP in tuple(
            getattr(definition, "rejudge_sources", ()) or ()
        ):
            found["rejudge_deck_top"].add(skill_id)
            found["rejudge_original_deck_top"].add(skill_id)
        if (
            getattr(definition, "rejudge_original_to_deck_top", RejudgeOriginal.DISCARD)
            is not RejudgeOriginal.DISCARD
        ):
            found["rejudge_original_deck_top"].add(skill_id)
    return {key: tuple(sorted(value)) for key, value in found.items()}


def resample_deck(
    deck: Sequence[int], continuation_seed: int, *, keep: int = 0
) -> tuple[int, ...]:
    """续播种子下的「还没摸到的牌堆顺序」（同种子同顺序；不改入参）。

    ``keep`` = **保住的前缀张数**（见 :func:`continuation_keep_prefix`）：只洗 ``deck[keep:]``，
    顶牌原样留在原位。缺省 0 = 洗整副。
    """
    if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
        raise AiEvalSpecError(f"keep 必须是非负整数，得到 {keep!r}")
    if keep > len(deck):
        raise AiEvalSpecError(f"keep={keep} 超过牌堆张数 {len(deck)}")
    shuffled = list(deck[keep:])
    RandomSource(continuation_seed).substream(CONTINUATION_DECK_STREAM).shuffle(shuffled)
    return (*deck[:keep], *shuffled)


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


def _new_engine(seed: int, *, journal: bool = False) -> Engine:
    """产品发牌建局（与 `sgs_batch.run_one` 同一条 `Engine.new_game` 入参）。

    ``journal=False``（缺省）只判终局、不保留记录流（金标 / 考卷的旁路只读询问）；
    票 08 的检查点 run 要落记录流，传 ``journal=True``（与 ``engine.records`` 同一份）。
    """
    spec = doudizhu_spec(seed)
    return Engine.new_game(
        seed=spec.seed,
        rule_config=spec.rule_config,
        pack=_pack(),
        heroes=spec.heroes,
        hero_pool=spec.hero_pool,
        journal=journal,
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
        state_observer: Callable[[Query, Any, Point, Any], None] | None = None,
        state: Any = None,
    ) -> None:
        self._seat = seat
        self._landlord = deal.landlord_seat
        self._side = deal.sides[seat]
        self._inner = HeuristicPlayer(ai_stream(seed, seat))
        self._sink = sink
        self._observer = observer
        self._state_observer = state_observer
        self._state = state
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
        if self._state_observer is not None:
            # 分叉点的 `state`：**只读**（选点器据此维护 prior_arranged / 读声明，不改局面）。
            self._state_observer(query, action, point, self._state)
        return action


def reference_game(
    seed: int,
    *,
    observer: Callable[[Query, Any, Point], None] | None = None,
    state_observer: Callable[[Query, Any, Point, Any], None] | None = None,
) -> ReferenceGame:
    """`seed` 的参照对局（产品发牌 + 参照策略打完）。

    返回的 ``points`` 按 ``seq`` 升序 = 这一局所有的询问（含只有一条合法候选的强制应答）。
    ``observer(query, action, point)`` 可选：每个决定点**原样观测**这一次询问（只读；考卷的
    作答 / Q 读数走这条旁路，不改参照局的决策与记录流）。

    ``state_observer(query, action, point, state)`` 可选（`ai-v18-pilot2` 票 02）：同一次
    观测，另把**分叉点的引擎状态**交出去。它只给"看着状态 + 询问决定要不要整询问排除"的
    离线校验用（:func:`top_dependency_declarations`），同样**只读**、不改参照局。
    """
    deal = doudizhu_deal(seed)
    engine = _new_engine(seed)
    points: list[Point] = []
    players = [
        _Reference(
            seed,
            seat,
            deal,
            points,
            observer,
            state_observer=state_observer,
            state=engine.state,
        )
        for seat in range(PLAYERS)
    ]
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
        answer: Any,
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
                action = match_injected_answer(query, self._answer)
                if self._continuation_seed is not None:
                    # 保住已经暴露的牌堆顶（当前询问的候选合法性 / 候选来源可能现算它：
                    # 【舌剑】的代价门槛、【鹰视】的可当手牌顶牌）——只洗「还没摸到的未来」；
                    # 普通局面（没人知道顶牌）keep = 0 ⇒ 整副重采样（2026-12-19 验收 P1）
                    self._engine.state.deck[:] = resample_deck(
                        self._engine.state.deck,
                        self._continuation_seed,
                        keep=continuation_keep_prefix(self._engine.state, query),
                    )
                self._state["injected"] = True
                return action
            return self._prefix.respond(query)
        if self._future is not None:
            return self._future.respond(query)
        return self._prefix.respond(query)


def match_injected_answer(query: Query, answer: Any) -> Any:
    """把注入答案落到本次询问的一条**引擎可接受**的动作上；找不到 ⇒ ``AiEvalSpecError``。

    - 字符串 = :func:`canonical_action` 的字符串面：按 ``legal_actions`` 原序找同串的一条
      （金标 / 考卷的候选面就是这一面）；找不到再试 ``transform_actions``（强制转化窗口
      ``legal_actions`` 为空，票 12 口径）；
    - 引擎 ``Action`` 对象（票 08 的版本答案）：引擎的四条接受路径都认——``legal_actions`` /
      ``transform_actions`` / 复合预发动（``is_structured_activation``）/ 借刀附带指定
      （``is_designation_use``）/ 不枚举档（``is_structural_answer``）。**复合动作原样**
      交回，不拆解、不重拼；合法性仍由引擎的 ``submit`` 裁决。
    """
    if isinstance(answer, str):
        for action in tuple(query.legal_actions) + tuple(
            getattr(query, "transform_actions", ()) or ()
        ):
            if canonical_action(action) == answer:
                return action
        raise AiEvalSpecError(
            f"注入的答案不在 seq={int(query.seq)} 的合法候选里：{answer[:120]}"
        )
    if answer in tuple(query.legal_actions):
        return answer
    if answer in tuple(getattr(query, "transform_actions", ()) or ()):
        return answer
    if (
        is_structured_activation(query, answer)
        or is_transform_use(query, answer)
        or is_designation_use(query, answer)
        or is_structural_answer(query, answer)
    ):
        return answer
    raise AiEvalSpecError(
        f"注入的答案不在 seq={int(query.seq)} 的合法候选里：{canonical_action(answer)[:120]}"
    )


def _run_directed(
    seed: int,
    *,
    seq: int,
    seat: int,
    answer: Any,
    continuation_seed: int | None = None,
    journal: bool = False,
) -> tuple[Engine, dict[str, Any]]:
    """导演重放的共用实现：返回跑完的 ``Engine``（记录流 / 终局状态可读）与应答计数。"""
    _check_seat(seat)
    engine = _new_engine(seed, journal=journal)
    state: dict[str, Any] = {"injected": False, "answered": 0}
    players = [
        _DirectedPlayer(
            seed=seed,
            seat=inner_seat,
            engine=engine,
            target_seq=int(seq),
            target_seat=seat,
            answer=answer,
            continuation_seed=continuation_seed,
            state=state,
        )
        for inner_seat in range(PLAYERS)
    ]
    engine.run(players)
    if not state["injected"]:
        raise AiEvalSpecError(f"seed={seed} 的重放没有走到 seq={seq}（注入点不在这一局里）")
    if not engine.finished or engine.pending_outcome is None:
        raise AiEvalSpecError(f"seed={seed} seq={seq} 的导演重放没有打完")
    return engine, state


def directed_engine(
    seed: int,
    *,
    seq: int,
    seat: int,
    answer: Any,
    continuation_seed: int | None = None,
) -> Engine:
    """与 :func:`directed_game` 同一条路，但返回跑完的 ``Engine``（票 08 的检查点 run 用）。

    调用方读 ``engine.records``（记录流，**保留**：``journal=True``）与 ``engine.state``
    （逐座位武将）；**不改引擎**。
    """
    engine, _state = _run_directed(
        seed,
        seq=seq,
        seat=seat,
        answer=answer,
        continuation_seed=continuation_seed,
        journal=True,
    )
    return engine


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
      候选之一，或其复合 / 转化 / 附带指定 / 结构化解法；见 :func:`match_injected_answer`；
      `answers_seq` 对不上 ⇒ 找不到匹配 ⇒ ``AiEvalSpecError``）；
    - `continuation_seed`：金标 R=16 的共同续播种子（见模块 docstring）；``None`` = 不重采样；
    - 目标 `seq` 不在这局里 ⇒ ``AiEvalSpecError``。
    """
    engine, state = _run_directed(
        seed, seq=seq, seat=seat, answer=answer, continuation_seed=continuation_seed
    )
    outcome = engine.pending_outcome
    assert outcome is not None  # _run_directed 已判
    return DirectedResult(
        seed=seed,
        finished=True,
        winners=tuple(int(item) for item in outcome.winners),
        side=outcome.side,
        injected=True,
        answered=int(state["answered"]),
    )

"""参与者、代答与学习会话（ai-neural-pilot 票 01 / spec §4.3）。

只有**一个学习座位**，且只接管它自己的 ``PLAY_PHASE``。其余一切询问——出闪、决斗跟杀、
濒死救援、弃牌、技能响应、飞扬（``SKILL_ACTIVATION``）、农民阵亡奖励
（``SELECT_OPTION``）以及**非学习座位的全部询问**——一律由冻结 ``ai-v16`` 代答并记数。

学习策略（票 02 接网络）是一个可注入的 :class:`LearningPolicy`；本票提供确定性的
:class:`PlaceholderPolicy`。策略只能从**完整候选**里选一条真实可提交的动作；失败 / 非法 /
映射不上都抛 :class:`PolicyActionError`，**绝不静默改用 v16**（报告里的
``fallback_to_v16`` 恒为 0）。

v16 只经 :func:`ai_eval.versions.load_version` 的冻结副本加载，不读主树
``src/sgs/agents/heuristic.py``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ai_eval.versions import LoadedVersion, load_version
from sgs.data import ContentPack
from sgs.engine import Engine, Outcome, ai_stream
from sgs.state import ActivateSkill, Action, EndPhase, Query

from .queries import (
    SAME_FACE_POLICY_STRICT,
    CandidatePool,
    build_candidate_pool,
    ensure_no_play_phase_preactivations,
    validate_same_face_policy,
)
from .whiteboard import whiteboard_engine

__all__ = [
    "LearningPolicy",
    "LearningReport",
    "LearningSession",
    "PlaceholderPolicy",
    "PolicyActionError",
    "outcome_label",
    "run_v16_whiteboard_game",
]


class PolicyActionError(Exception):
    """学习策略没有从完整候选里交出可提交动作（不退回 v16）。"""


class LearningPolicy(Protocol):
    """票 02 网络策略要实现的唯一接口：输入本问完整候选，返回候选之一。"""

    def choose(self, query: Query, candidates: CandidatePool) -> Action:
        ...


class PlaceholderPolicy:
    """本票的确定性占位策略：能结束出牌就结束，否则取完整候选第一条。

    它**不是** v16，也不读取任何老师分数 / 推荐名次。
    """

    def choose(self, query: Query, candidates: CandidatePool) -> Action:
        if not candidates.actions:
            raise PolicyActionError(f"完整候选为空（seed={candidates.seed} seq={query.seq}）")
        for action in candidates.actions:
            if isinstance(action, EndPhase):
                return action
        return candidates.actions[0]


@dataclass
class LearningReport:
    """一局学习会话的计数账本（代答 / 学习动作分开；技能骨架与预发动有人看）。"""

    seed: int
    learning_seat: int
    teacher_ref: str
    teacher_commit: str
    same_face_policy: str = SAME_FACE_POLICY_STRICT
    queries_by_kind: dict[str, int] = field(default_factory=dict)
    delegated_by_kind: dict[str, int] = field(default_factory=dict)
    learning_queries: int = 0
    learning_actions: int = 0
    same_face_merged: int = 0
    max_legal_actions: int = 0
    max_union_actions: int = 0
    max_candidates: int = 0
    single_candidate_learning_queries: int = 0
    preactivation_queries: int = 0
    activate_skill_candidates: int = 0
    fallback_to_v16: int = 0
    policy_errors: int = 0


def _validate_seed(seed: int) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise ValueError(f"种子必须是 [0, 2**64) 的整数：{seed!r}")


class LearningSession:
    """一局白板斗地主：一个学习座位 + 两席（与学习座位的非出牌询问）冻结 v16。"""

    def __init__(
        self,
        *,
        seed: int,
        learning_seat: int,
        policy: LearningPolicy,
        teacher_ref: str = "ai-v16",
        pack: ContentPack | None = None,
        repo_root: Path | None = None,
        versions_dir: Path | None = None,
        engine: Engine | None = None,
        same_face_policy: str = SAME_FACE_POLICY_STRICT,
    ) -> None:
        _validate_seed(seed)
        if (
            isinstance(learning_seat, bool)
            or not isinstance(learning_seat, int)
            or not 0 <= learning_seat < 3
        ):
            raise ValueError(f"学习座位必须是 0 / 1 / 2：{learning_seat!r}")
        if not callable(getattr(policy, "choose", None)):
            raise TypeError("学习策略必须实现 choose(query, candidates)")
        self.seed = seed
        self.learning_seat = learning_seat
        self.policy = policy
        self.same_face_policy = validate_same_face_policy(same_face_policy)
        self.engine = (
            engine if engine is not None else whiteboard_engine(seed, pack=pack)
        )
        if engine is not None and (
            len(self.engine.state.players) != 3
            or self.engine.state.rule_config.pve is None
            or self.engine.state.rule_config.pve.variant != "doudizhu"
        ):
            raise ValueError("注入的引擎不是 3 人斗地主白板局")
        self.teacher_ref = teacher_ref
        self.teacher_version: LoadedVersion = load_version(
            teacher_ref,
            repo_root=repo_root,
            versions_dir=versions_dir,
        )
        self._teachers = tuple(
            self.teacher_version.player_class(ai_stream(seed, seat))
            for seat in range(len(self.engine.state.players))
        )
        self.report = LearningReport(
            seed=seed,
            learning_seat=learning_seat,
            teacher_ref=teacher_ref,
            teacher_commit=self.teacher_version.commit,
            same_face_policy=self.same_face_policy,
        )

    # -- 账本 ---------------------------------------------------------------

    def _record_query(self, query: Query) -> None:
        kind = str(query.kind)
        self.report.queries_by_kind[kind] = (
            self.report.queries_by_kind.get(kind, 0) + 1
        )
        if kind != "PLAY_PHASE":
            return
        union = (
            tuple(query.legal_actions)
            + tuple(getattr(query, "transform_actions", ()) or ())
            + tuple(getattr(query, "designation_actions", ()) or ())
        )
        self.report.max_legal_actions = max(
            self.report.max_legal_actions, len(query.legal_actions)
        )
        self.report.max_union_actions = max(
            self.report.max_union_actions, len(union)
        )
        if getattr(query, "preactivations", None):
            self.report.preactivation_queries += 1
        self.report.activate_skill_candidates += sum(
            1 for action in union if isinstance(action, ActivateSkill)
        )

    def _delegate(self, query: Query) -> None:
        action = self._teachers[query.actor].respond(query)
        self.engine.submit(action)
        kind = str(query.kind)
        self.report.delegated_by_kind[kind] = (
            self.report.delegated_by_kind.get(kind, 0) + 1
        )

    def _learn(self, query: Query) -> None:
        self.report.learning_queries += 1
        pool = build_candidate_pool(
            query,
            seed=self.seed,
            learning_seat=self.learning_seat,
            engine=self.engine,
            same_face_policy=self.same_face_policy,
        )
        self.report.same_face_merged += pool.merged_same_face
        self.report.max_candidates = max(self.report.max_candidates, len(pool))
        if len(pool) == 1:
            self.report.single_candidate_learning_queries += 1
        try:
            action = self.policy.choose(query, pool)
        except Exception as error:  # noqa: BLE001 - 策略失败就是本窗口的错误
            self.report.policy_errors += 1
            raise PolicyActionError(
                f"学习策略失败（seed={self.seed} seq={query.seq} "
                f"seat={self.learning_seat}）：{type(error).__name__}: {error}"
            ) from error
        if action is None or action not in pool.actions:
            self.report.policy_errors += 1
            raise PolicyActionError(
                f"学习策略交出的动作不在完整候选里（seed={self.seed} seq={query.seq} "
                f"seat={self.learning_seat}）：{action!r}"
            )
        try:
            self.engine.submit(action)
        except Exception as error:  # noqa: BLE001 - 引擎拒绝必须停下来，不能代答
            self.report.policy_errors += 1
            raise PolicyActionError(
                f"学习动作被引擎拒绝（seed={self.seed} seq={query.seq} "
                f"seat={self.learning_seat}）：{type(error).__name__}: {error}"
            ) from error
        self.report.learning_actions += 1

    # -- 驱动 ---------------------------------------------------------------

    def run(self) -> LearningReport:
        """跑到终局；只对学习座位的 ``PLAY_PHASE`` 调用学习策略。

        ``Engine.run`` 只用于推进步骤（``stop_when`` 在下一问 / 终局前截停），真正提交由
        本方法按“学习 vs 代答”分工完成：没有一条静默退回 v16 的分支。
        """
        engine = self.engine

        class _NeverRespond:
            def respond(self, query):  # pragma: no cover - stop_when 先截停
                raise AssertionError(f"引擎不应直接询问占位参与者：{query!r}")

        unused = tuple(
            _NeverRespond() for _ in range(len(engine.state.players))
        )
        while not engine.finished:
            if engine.pending is None:
                engine.run(
                    unused,
                    stop_when=lambda: engine.pending is not None or engine.finished,
                )
                continue
            query = engine.pending
            self._record_query(query)
            if query.kind == "PLAY_PHASE":
                # P2-1：学习 / 代答分流前统一检查——非学习席出现预发动清单也必须停报。
                ensure_no_play_phase_preactivations(query, seed=self.seed)
            if query.actor == self.learning_seat and query.kind == "PLAY_PHASE":
                self._learn(query)
            else:
                self._delegate(query)
        return self.report


def outcome_label(outcome: Outcome | None, seat: int) -> str:
    """读取真实终局 ``outcome.result`` 区分胜 / 负 / 平局（``None`` = 未终局）。"""
    if outcome is None:
        return "unfinished"
    if outcome.result == "draw":
        return "draw"
    if outcome.result == "winner":
        return "win" if int(seat) in {int(item) for item in outcome.winners} else "loss"
    raise ValueError(f"未知的终局 result：{outcome.result!r}")


def run_v16_whiteboard_game(
    seed: int,
    *,
    teacher_ref: str = "ai-v16",
    pack: ContentPack | None = None,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
) -> Engine:
    """全桌冻结 v16 的白板烟雾局（学习座位也在本函数外由调用方观察）。"""
    engine = whiteboard_engine(seed, pack=pack)
    version = load_version(
        teacher_ref,
        repo_root=repo_root,
        versions_dir=versions_dir,
    )
    players = [
        version.player_class(ai_stream(seed, seat))
        for seat in range(len(engine.state.players))
    ]
    engine.run(players)
    return engine

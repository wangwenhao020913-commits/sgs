"""牌桌只读观战会话（ai-qeval 票 08 / spec §2.8）：按检查点 run 重放到考试点并停住。

**不改引擎 / 不改记录流**：一局还是那一条 ``Engine.run``；只是把三个座位的参与者换成
参照策略（`HeuristicPlayer` + `ai_stream(seed, seat)`；与导演 `ai_eval.director` 同口径），
并让**作答座位**在考试 ``seq`` 那一问抛 :class:`~sgs_web.session.Halt` 让出驱动——引擎
因此停在 ``engine.pending`` 上，下一次视图就是「到考试 seq 暂停」的那一刻。

**继续** = 普通的 ``POST /api/sessions/<id>/answer``：动作取侧车 ``watch.action``（引擎
``Action`` 的 JSON，网页走 `sgs.state.parse_action`），提交后同一批参与者继续参照策略
打到终局；终局后**不再落盘**（检查点 run 已由导演 `ai_eval.watch` 写好，不写第二份）。

**视图口径**：查看者 = 作答座位（``human_seat``）⇒ ``visible_record`` /
``visible_snapshot`` / ``build_skills`` / 叙事都按**作答座位视角**过滤（看得到它当时的
手牌 / 装备 / 判定区 / 公开面）；上帝视角不进牌桌。
"""

from __future__ import annotations

from typing import Any

from sgs.data import load_content_pack, validate_rule_config
from sgs.state import AskPolicy, Query

from .session import Halt, Session, parse_ask_policy

__all__ = ["WATCH_SCHEMA", "WatchSession"]

WATCH_SCHEMA = "sgs.qeval.watch.v1"
"""侧车 ``watch`` 块的 schema（与 `ai_eval.watch.WATCH_SCHEMA` 同一串）。"""


class _WatchExamPlayer:
    """作答座位的参照参与者：照常打，只在考试 ``seq`` 那一问让出**一次**。

    ``raise Halt`` 与 :class:`sgs_web.session._HaltPlayer` 同一机制（`Session.drive` 接住、
    引擎保留 ``pending``），区别只是它**知道该在哪一问停**——其余询问照常回答。
    """

    def __init__(self, inner: Any, *, pause_seq: int) -> None:
        self._inner = inner
        self._pause_seq = int(pause_seq)
        self._paused = False

    def respond(self, query: Query) -> Any:
        if not self._paused and int(query.seq) == self._pause_seq:
            self._paused = True
            raise Halt(query)
        return self._inner.respond(query)


class WatchSession(Session):
    """只读观战会话：重放到考试点停住；继续 = 提交侧车里的那条引擎 ``Action``。"""

    def __init__(self, *, meta: dict[str, Any], session_id: str, run_name: str) -> None:
        watch = meta.get("watch")
        if not isinstance(watch, dict) or watch.get("schema") != WATCH_SCHEMA:
            raise ValueError("这份录像不是考卷观战 run（侧车缺 watch 块 / schema 不对）")
        self.watch: dict[str, Any] = dict(watch)
        """侧车 ``watch`` 块（题注 / 动作 / Q / 最优 / 悔值 / 次优）；也标记「本会话不落盘」。"""
        self.run_name = str(run_name)
        """对应的检查点 run 名（牌桌观战入口按它来，不写第二份）。"""
        seat = int(watch["seat"])
        super().__init__(
            seed=int(meta["seed"]),
            rule_config=validate_rule_config(meta["rule_config"]),
            pack=load_content_pack(meta["pack_id"], deck_profile=meta["deck_profile"]),
            human_seat=seat,
            timeout_seconds=None,
            ask_policy=parse_ask_policy(meta.get("ask_policy"), default=AskPolicy()),
            session_id=session_id,
            # 建局停在 L0 边界（与网页建局同一条）；下面换参与者后再推到考试点。
            pause_after_game_start=True,
            track_display=True,
        )
        # 三个座位都走参照策略（= 导演那份 run 的参与者）；作答座位在考试 seq 让出一次。
        players = list(self.participants)
        players[seat] = _WatchExamPlayer(
            self._make_ai(seat), pause_seq=int(watch["seq"])
        )
        self.participants = tuple(players)
        # 重放到考试点：五谷逐目标让出（drive 返回 True）也继续推，直到停在考试那一问。
        while not self.engine.finished and self.engine.pending is None:
            self.drive()
        pending = self.engine.pending
        if pending is None or int(pending.seq) != int(watch["seq"]):
            raise ValueError(f"观战会话没有停在考试 seq={watch['seq']} 上（重放分叉了？）")
        if int(pending.actor) != seat:
            raise ValueError(
                f"观战会话停在座位 {pending.actor} 的询问上，不是作答座位 {seat}"
            )

    def watch_payload(self) -> dict[str, Any]:
        """视图载荷里的 ``watch`` 块（只读观战：暂停 / 题注 / 继续用的动作 / 是否终局）。"""
        pending = self.pending
        watch = self.watch
        return {
            "active": True,
            "paused": pending is not None and int(pending.seq) == int(watch["seq"]),
            "finished": bool(self.finished),
            "run": self.run_name,
            "seed": int(watch["seed"]),
            "seq": int(watch["seq"]),
            "seat": int(watch["seat"]),
            "version": watch.get("version"),
            "kind": watch.get("kind"),
            "role": watch.get("role"),
            "action": watch.get("action"),
            "caption": watch.get("caption"),
            "detail": watch.get("detail"),
            "log_line": watch.get("log_line"),
            "q": watch.get("q"),
            "best_q": watch.get("best_q"),
            "regret": watch.get("regret"),
            "runner_up": watch.get("runner_up"),
        }

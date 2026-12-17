"""牌桌只读观战（ai-qeval 票 08 / spec §2.8）：**考试点 → 普通 run**。

导演（tool 侧）只做三件事，**不改引擎 / 不改记录流**：

1. **版本作答**（:func:`plan_watch`）：按 ``qeval`` 的参照口径（`HeuristicPlayer` +
   `ai_stream(seed, seat)`）把参照对局从头问到 ``seq``，把该版本在**每一个**询问上叫一次
   （与其在考卷里旁路作答同一口径：平分抽签的随机流逐点消耗，答案与 sealed 反应点一致），
   收下 ``seq`` 那一问的版本答案；再用 ``q-eval-vN`` 读 Q / 最优 Q / 悔值 / 次优，并生成
   题注（`:func:`plan_watch`` 的返回值）。
2. **检查点 run**（:func:`watch_run`）：从同一颗种子重放到 ``seq``、把该版本的引擎 `Action`
   交给引擎（`answers_seq` 对齐；复合 / 转化 / 附带指定 / 结构化按引擎的接受路径原样交回，
   见 `ai_eval.director.match_injected_answer`），其余座位继续参照策略打到终局；把引擎的
   记录流原样落成一对普通 run（``.jsonl`` + ``.meta.json``），侧车多一格 ``watch``（题注 /
   动作 / Q / 次优）——牌桌只读观战与回放页都消费同一份。
3. **喂给牌桌**：`sgs_web.watch.WatchSession` 按同一份 meta 重放到同一个考试点、停在那一问
   上等「继续」（票 08 的牌桌接入层，不在本模块）。

**复用**：同 ``(seed, seq, seat, version)`` 已落盘且版本身份（commit / heuristic sha /
weights sha）一致 ⇒ 直接复用那份 run（不重跑参照局）；版本变了（如 ``HEAD`` 前进）⇒ 换一个
带后缀的新名字，绝不覆盖旧 run。

**名字**：``qwatch-<seed>-<seq>-<seat>-<version>``（版本里的非常规字符换成 ``-``）；牌桌观战
入口按同一规则找 / 写这一份。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sgs.data import hero_skill_names, load_content_pack, load_hero_tables
from sgs.engine import Engine, ai_stream, dump_journal
from sgs.state import parse_action

from .director import canonical_action, directed_engine, match_injected_answer, reference_game
from .doudizhu import PLAYERS, DECK_PROFILE, doudizhu_deal
from .errors import AiEvalSpecError
from .qmodels import Q_EVAL_V1
from .qreadout import q_value
from .versions import DEFAULT_VERSIONS_DIR, LoadedVersion, load_version, repository_root

__all__ = [
    "WATCH_PREFIX",
    "WATCH_SCHEMA",
    "WatchPlan",
    "WatchRun",
    "WATCH_TOP_N",
    "action_text",
    "ensure_watch_run",
    "parse_watch_key",
    "plan_watch",
    "watch_name",
    "watch_run",
]

WATCH_SCHEMA = "sgs.qeval.watch.v1"
"""侧车元数据 ``watch`` 块的 schema。"""

WATCH_PREFIX = "qwatch"
"""检查点 run 的文件名前缀（与普通录像同目录、可回放 / 可看）。"""

WATCH_TOP_N = 20
"""反应点默认 top-N / 版本（spec §8.4；报告端与票 06 的 ``SEALED_TOP_N`` 同值）。"""

_SUIT_SYMBOLS = {"spade": "♠", "heart": "♥", "club": "♣", "diamond": "♦"}
"""牌面短标签用的花色符号（与 `qreport._SUIT_SYMBOLS` 同一口径）。"""


def _check_seat(seat: Any) -> int:
    if isinstance(seat, bool) or not isinstance(seat, int) or not 0 <= seat < PLAYERS:
        raise AiEvalSpecError(f"座位越界：seat={seat!r}（斗地主 {PLAYERS} 个座位）")
    return seat


def parse_watch_key(text: str) -> tuple[int, int, int]:
    """``"<seed>:<seq>:<seat>"`` → 三个整数（报告 / URL 的入口键）；形状不对 ⇒ fail-closed。"""
    parts = str(text).split(":")
    if len(parts) != 3:
        raise AiEvalSpecError(f"观战入口键必须是 seed:seq:seat，得到 {text!r}")
    try:
        seed, seq, seat = (int(part) for part in parts)
    except ValueError as error:
        raise AiEvalSpecError(f"观战入口键不是三个整数：{text!r}") from error
    if seq < 0:
        raise AiEvalSpecError(f"seq 不能为负：{text!r}")
    return seed, seq, _check_seat(seat)


def _safe_version(version: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(version)).strip("-.")
    return safe or "version"


def watch_name(seed: int, seq: int, seat: int, version: str) -> str:
    """检查点 run 的基名（不含冲突后缀）：``qwatch-<seed>-<seq>-<seat>-<version>``。"""
    return f"{WATCH_PREFIX}-{int(seed)}-{int(seq)}-{int(seat)}-{_safe_version(version)}"


def _card_text(card: Any) -> str:
    if not isinstance(card, dict):
        return "？"
    name = str(card.get("name") or card.get("type") or "？")
    suit = _SUIT_SYMBOLS.get(str(card.get("suit") or ""), "")
    rank = card.get("rank")
    return f"{name}{suit}{'' if rank is None else rank}"


def _skill_names(pack_id: str) -> dict[str, str]:
    """``pack_id`` → 技能 id → 中文名（与叙事同一张名字表：武将技能 + 装备技能）。"""
    names: dict[str, str] = {}
    for table in load_hero_tables(pack_id):
        for hero in table.heroes:
            names.update(hero_skill_names(hero))
    for card_type in load_content_pack(pack_id).card_types:
        names[f"equip.{card_type.id}"] = card_type.name
    return names


def _slot_card_text(slots: Any, index: Any) -> str | None:
    """选择面第 ``index`` 个槽位的牌面短标签；取不到（旧载荷 / 越界）⇒ ``None``（不猜）。"""
    if not isinstance(slots, (list, tuple)):
        return None
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(slots):
        return None
    slot = slots[index]
    card = getattr(slot, "card", None)
    if card is None and isinstance(slot, dict):
        card = slot.get("card")
    if card is None:
        return None
    if hasattr(card, "model_dump"):
        card = card.model_dump(mode="json")
    return _card_text(card) if isinstance(card, dict) else None


def _slot_card_texts(slots: Any, indices: Any) -> list[str] | None:
    """一串面内位置 → 一串牌面短标签；有一个取不到就整串回 ``None``（回落成张数）。"""
    names: list[str] = []
    for index in indices or ():
        text = _slot_card_text(slots, index)
        if text is None:
            return None
        names.append(text)
    return names


def action_text(
    action: Any,
    *,
    skill_names: dict[str, str] | None = None,
    slots: Any = (),
) -> str:
    """一个引擎 `Action` 的人话（题注 / 日志行里 ``<动作>`` 那一格；与前端 `actionLabel` 同向）。

    只读 Action 的字段（不查表推规则）：牌名 / 花色点数 / 目标 / 技能名（名字表来自数据层）。
    ``slots``（这一问的选择面）只用来把 ``SelectCards.picks`` / ``ArrangeCards.order`` 的
    **面内位置**换回牌名（位置 → 实体的映射在引擎里；取不到回落到张数，不猜）。
    复合动作（预发动 / 转化）的 ``skill_id`` / ``picks`` / ``choices`` 原样保留，不拆解。
    """
    if not isinstance(action, dict):
        return "应答"
    skills = skill_names or {}
    kind = str(action.get("kind") or "")
    if kind in ("UseCard", "PlayCard"):
        text = f"{'使用' if kind == 'UseCard' else '打出'}【{_card_text(action.get('card'))}】"
        targets = action.get("targets") or []
        if kind == "UseCard" and targets:
            text += " → 座位 " + "、".join(str(target) for target in targets)
        return text
    if kind == "SubstituteJudgeCard":
        return f"改判【{_card_text(action.get('card'))}】"
    if kind == "Reforge":
        return f"重铸【{_card_text(action.get('card'))}】"
    if kind == "ActivateSkill":
        skill_id = str(action.get("skill_id") or "")
        name = skills.get(skill_id.split(":", 1)[0]) or skill_id.rsplit(".", 1)[-1] or "技能"
        return f"发动【{name}】"
    if kind == "SelectCards":
        picks = action.get("picks") or []
        names = _slot_card_texts(slots, picks)
        if names:
            return f"选牌【{'、'.join(names)}】"
        return f"选牌（{len(picks)} 张）" if picks else "选牌"
    if kind == "SelectOptions":
        choices = action.get("choices") or []
        return f"做出选择（{len(choices)} 项）" if choices else "做出选择"
    if kind == "SelectOption":
        choice = str(action.get("choice") or "")
        match = re.fullmatch(r"seat:(\d+)", choice)
        if match:
            return f"选择座位 {match.group(1)}"
        return f"做出选择：{choice or '？'}"
    if kind == "ArrangeCards":
        order = action.get("order") or []
        names = _slot_card_texts(slots, order)
        if names:
            return f"排列手牌【{'、'.join(names)}】"
        return f"排列手牌（{len(order)} 张）"
    if kind == "DiscardCards":
        cards = action.get("cards") or []
        names = [_card_text(card) for card in cards if isinstance(card, dict)]
        if names:
            return f"弃牌【{'、'.join(names)}】"
        return f"弃牌（{len(cards)} 张）" if cards else "弃牌"
    if kind == "EndPhase":
        return "结束出牌阶段"
    if kind == "Pass":
        return "放弃"
    return kind or "应答"


def _candidate_actions(query: Any) -> tuple[Any, ...]:
    """这一问的候选池：``legal_actions``；强制转化窗口（票 12）为空时回落 ``transform_actions``。"""
    legal = tuple(query.legal_actions)
    if legal:
        return legal
    return tuple(getattr(query, "transform_actions", ()) or ())


@dataclass(frozen=True)
class WatchPlan:
    """一个考试点的版本作答 + 题注（`:func:`plan_watch`` 的返回值）。"""

    seed: int
    seq: int
    seat: int
    version: str
    version_commit: str
    heuristic_sha256: str
    weights_sha256: str | None
    weights_frozen: bool
    kind: str
    role: str
    side: str
    action: dict[str, Any]
    action_text: str
    caption: str
    detail: str
    log_line: str
    q: float
    best_q: float
    regret: float
    runner_up: dict[str, Any] | None

    def to_meta(self) -> dict[str, Any]:
        """侧车元数据的 ``watch`` 块（全量 JSON 可查：动作 / Q / 最优 / 悔值 / 次优 / 题注）。"""
        return {
            "schema": WATCH_SCHEMA,
            "seed": self.seed,
            "seq": self.seq,
            "seat": self.seat,
            "answers_seq": self.seq,
            "version": self.version,
            "version_commit": self.version_commit,
            "heuristic_sha256": self.heuristic_sha256,
            "weights_sha256": self.weights_sha256,
            "weights_frozen": self.weights_frozen,
            "kind": self.kind,
            "role": self.role,
            "side": self.side,
            "q_model": Q_EVAL_V1.name,
            "action": self.action,
            "action_text": self.action_text,
            "q": self.q,
            "best_q": self.best_q,
            "regret": self.regret,
            "runner_up": self.runner_up,
            "caption": self.caption,
            "detail": self.detail,
            "log_line": self.log_line,
        }


@dataclass(frozen=True)
class WatchRun:
    """一份检查点 run（普通 run 的一对文件 + 侧车 ``watch`` 块）。"""

    name: str
    journal_path: Path
    meta_path: Path
    meta: dict[str, Any]
    plan: WatchPlan | None
    reused: bool


def _loaded_identity(loaded: LoadedVersion) -> dict[str, Any]:
    return {
        "version": loaded.ref,
        "version_commit": loaded.commit,
        "heuristic_sha256": loaded.heuristic_sha256,
        "weights_sha256": loaded.weights_sha256,
        "weights_frozen": loaded.weights_frozen,
    }


def _meta_matches(
    meta: Any,
    *,
    loaded: LoadedVersion,
    seed: int,
    seq: int,
    seat: int,
) -> bool:
    """现有侧车是不是同一次考试点 / 同一版本身份的检查点（可复用）。"""
    if not isinstance(meta, dict):
        return False
    watch = meta.get("watch")
    if not isinstance(watch, dict) or watch.get("schema") != WATCH_SCHEMA:
        return False
    return (
        watch.get("seed") == int(seed)
        and watch.get("seq") == int(seq)
        and watch.get("seat") == int(seat)
        and watch.get("version") == loaded.ref
        and watch.get("version_commit") == loaded.commit
        and watch.get("heuristic_sha256") == loaded.heuristic_sha256
        and watch.get("weights_sha256") == loaded.weights_sha256
    )


def _find_run(
    out_dir: Path,
    *,
    base: str,
    loaded: LoadedVersion,
    seed: int,
    seq: int,
    seat: int,
) -> tuple[str, dict[str, Any] | None, Path | None]:
    """找可复用的那一份；没有 ⇒ 找第一个空名字。返回 ``(name, meta, journal_path)``。"""
    for suffix in range(0, 500):
        name = base if suffix == 0 else f"{base}-{suffix + 1}"
        journal = out_dir / f"{name}.jsonl"
        meta_path = out_dir / f"{name}.meta.json"
        if not journal.exists() and not meta_path.exists():
            return name, None, None
        if not (journal.is_file() and meta_path.is_file()):
            continue  # 半份 / 别的同名文件：不认、换下一个名字（不删别人的东西）
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if _meta_matches(meta, loaded=loaded, seed=seed, seq=seq, seat=seat):
            return name, meta, journal
    raise AiEvalSpecError(
        f"找不到可用的检查点 run 名字（{base} 及其后缀都被占着）；先清一下 {out_dir}"
    )


def _build_meta(
    engine: Engine,
    *,
    rule_config: Any,
    pack: Any,
    human_seat: int,
    when: datetime,
) -> dict[str, Any]:
    """一份普通 run 的侧车元数据（复用 `sgs_web.replay.build_meta` 的唯一构造口）。

    引擎的 ``ask_policy`` 是缺省 OFF（`_new_engine` 没显式打开），与 `replay_journal` 还原
    时同一条口径——侧车写成 ``{"auto_skip": False}``，回放 / 观战会话才逐条等于这份记录流。
    """
    from sgs.state import AskPolicy
    from sgs_web.replay import build_meta

    class _SessionLike:
        """`build_meta` 只读这几个字段（不跑引擎、不建会话）。"""

        def __init__(self) -> None:
            self.pack = pack
            self.rule_config = rule_config
            self.human_seat = human_seat
            self.ai = "heuristic"
            self.timeout_seconds = None
            self.timeouts = 0
            self.ask_policy = AskPolicy()
            self.session_log: tuple[Any, ...] = ()

        def records(self) -> tuple[Any, ...]:
            return engine.records

        @property
        def hero_assignments(self) -> tuple[str | None, ...]:
            return tuple(player.hero for player in engine.state.players)

        @property
        def hero_pool(self) -> None:
            return None

    return build_meta(_SessionLike(), when)  # type: ignore[arg-type]


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _write_run(
    out_dir: Path,
    name: str,
    records: tuple[Any, ...],
    meta: dict[str, Any],
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    journal_path = out_dir / f"{name}.jsonl"
    meta_path = out_dir / f"{name}.meta.json"
    _write_atomic(journal_path, dump_journal(records).encode("utf-8"))
    _write_atomic(
        meta_path,
        (json.dumps(meta, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"),
    )
    return journal_path, meta_path


def plan_watch(
    seed: int,
    *,
    seq: int,
    seat: int,
    version: str,
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
) -> WatchPlan:
    """**版本作答**：照参照对局重放到 ``seq``，收下该版本的答案与 Q 读数 / 题注。

    版本在每个询问上各叫一次（≤ ``seq``）——与 `qsealed` 的旁路作答同一条随机流口径：
    同一颗种子的版本答案与 sealed 反应点里记下的那份一致（``HEAD`` 未前进时）。版本答案
    必须能经引擎的接受路径注入（`match_injected_answer`），否则 fail-closed。
    """
    seed = int(seed)
    seq = int(seq)
    seat = _check_seat(seat)
    if seq < 0:
        raise AiEvalSpecError(f"seq 不能为负：{seq}")
    if not isinstance(version, str) or not version.strip():
        raise AiEvalSpecError(f"版本 ref 必须是非空字符串：{version!r}")
    root = Path(repo_root).resolve() if repo_root is not None else repository_root()
    target = (
        Path(versions_dir) if versions_dir is not None else root / DEFAULT_VERSIONS_DIR
    ).resolve()
    loaded = load_version(version, repo_root=root, versions_dir=target)
    players = [loaded.player_class(ai_stream(seed, s)) for s in range(PLAYERS)]
    captured: dict[str, Any] = {}

    def observer(query: Any, _action: Any, point: Any) -> None:
        if int(point.seq) == seq:
            captured["query"] = query
            captured["point"] = point
            captured["answer"] = players[point.seat].respond(query)
        elif int(point.seq) < seq:
            players[point.seat].respond(query)

    reference_game(seed, observer=observer)
    if "answer" not in captured:
        raise AiEvalSpecError(f"seed={seed} 上没有 seq={seq} 的考试点（注入点不在这一局里）")
    point = captured["point"]
    if int(point.seat) != seat:
        raise AiEvalSpecError(
            f"seed={seed} seq={seq} 的询问是座位 {point.seat} 答的，不是 {seat}"
        )
    query = captured["query"]
    answer = match_injected_answer(query, captured["answer"])
    candidates = _candidate_actions(query)
    if not candidates:
        raise AiEvalSpecError(f"seed={seed} seq={seq} 的询问没有候选（考不了）")
    texts = tuple(canonical_action(item) for item in candidates)
    qs = [float(q_value(query, item, model=Q_EVAL_V1)) for item in candidates]
    best_q = max(qs)
    chosen_text = canonical_action(answer)
    selected_q = qs[texts.index(chosen_text)] if chosen_text in texts else float(
        q_value(query, answer, model=Q_EVAL_V1)
    )
    regret = float(best_q) - selected_q
    # 牌名 / 技能名的数据源 = 本仓的内容包（与落盘记录里的 header 同一个 pack）。
    pack = load_content_pack(deck_profile=DECK_PROFILE)
    skills = _skill_names(pack.pack_id)
    slots = tuple(getattr(query, "slots", ()) or ())
    text = action_text(answer.model_dump(mode="json"), skill_names=skills, slots=slots)
    others = [
        (item, q)
        for item, q, candidate_text in zip(candidates, qs, texts)
        if candidate_text != chosen_text
    ]
    runner_up = None
    if others:
        other_action, other_q = max(others, key=lambda pair: pair[1])
        runner_up = {
            "action": other_action.model_dump(mode="json"),
            "text": action_text(
                other_action.model_dump(mode="json"), skill_names=skills, slots=slots
            ),
            "q": float(other_q),
        }
    detail_parts = [
        f"座位 {seat}",
        f"Q {selected_q:.4f}",
        f"最优 {best_q:.4f}",
        f"悔值 {regret:.4f}",
    ]
    if runner_up is not None:
        detail_parts.append(f"次优 Q {runner_up['q']:.4f}")
    identity = _loaded_identity(loaded)
    return WatchPlan(
        seed=seed,
        seq=seq,
        seat=seat,
        version=loaded.ref,
        version_commit=str(identity["version_commit"]),
        heuristic_sha256=str(identity["heuristic_sha256"]),
        weights_sha256=identity["weights_sha256"],
        weights_frozen=bool(identity["weights_frozen"]),
        kind=str(point.kind),
        role=str(point.role),
        side=str(point.side),
        action=answer.model_dump(mode="json"),
        action_text=text,
        caption=f"考卷作答：{loaded.ref} 选了 {text}",
        detail=" · ".join(detail_parts),
        log_line=f"【考卷作答】{text}",
        q=float(selected_q),
        best_q=float(best_q),
        regret=float(regret),
        runner_up=runner_up,
    )


def _resolve_root(
    repo_root: Path | None, versions_dir: Path | None
) -> tuple[Path, Path]:
    root = Path(repo_root).resolve() if repo_root is not None else repository_root()
    target = (
        Path(versions_dir) if versions_dir is not None else root / DEFAULT_VERSIONS_DIR
    ).resolve()
    return root, target


def watch_run(
    seed: int,
    *,
    seq: int,
    seat: int,
    version: str = "HEAD",
    out_dir: Path | str = Path("runs"),
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    when: datetime | None = None,
) -> WatchRun:
    """导演一次检查点 run：**版本答案注入 + 其余参照 + 打到终局**，落成普通 run。

    - ``out_dir``：录录像目录（默认 ``runs/``，与网页 ``--runs-dir`` 同一层）；
    - 同 ``(seed, seq, seat, version)`` 已有且版本身份一致的旧 run ⇒ **复用**（``reused=True``，
      ``plan=None``）；否则换一个带后缀的新名字，绝不覆盖；
    - 记录流 = 引擎 ``dump_journal(engine.records)``（不改引擎 / 不改记录流）；
    - 侧车 = 普通 run 元数据 + ``watch`` 块（题注 / 动作 / Q / 最优 / 悔值 / 次优）。
    """
    seed = int(seed)
    seq = int(seq)
    seat = _check_seat(seat)
    if seq < 0:
        raise AiEvalSpecError(f"seq 不能为负：{seq}")
    out = Path(out_dir)
    root, target_dir = _resolve_root(repo_root, versions_dir)
    loaded = load_version(version, repo_root=root, versions_dir=target_dir)
    base = watch_name(seed, seq, seat, loaded.ref)
    out.mkdir(parents=True, exist_ok=True)
    name, existing_meta, existing_journal = _find_run(
        out, base=base, loaded=loaded, seed=seed, seq=seq, seat=seat
    )
    if existing_meta is not None and existing_journal is not None:
        return WatchRun(
            name=name,
            journal_path=existing_journal,
            meta_path=out / f"{name}.meta.json",
            meta=existing_meta,
            plan=None,
            reused=True,
        )
    plan = plan_watch(
        seed, seq=seq, seat=seat, version=version, repo_root=root, versions_dir=target_dir
    )
    engine = directed_engine(seed, seq=seq, seat=seat, answer=parse_action(plan.action))
    rule_config = doudizhu_deal(seed).rule_config
    pack = load_content_pack(deck_profile=DECK_PROFILE)
    meta = _build_meta(
        engine,
        rule_config=rule_config,
        pack=pack,
        human_seat=seat,
        when=when or datetime.now(),
    )
    meta["watch"] = plan.to_meta()
    journal_path, meta_path = _write_run(out, name, engine.records, meta)
    return WatchRun(
        name=name,
        journal_path=journal_path,
        meta_path=meta_path,
        meta=meta,
        plan=plan,
        reused=False,
    )


def ensure_watch_run(
    seed: int,
    *,
    seq: int,
    seat: int,
    version: str = "HEAD",
    out_dir: Path | str = Path("runs"),
    repo_root: Path | None = None,
    versions_dir: Path | None = None,
    when: datetime | None = None,
) -> WatchRun:
    """`watch_run` 的别名（网页接入层按名字调用：有就跑 / 没有就现导一份）。"""
    return watch_run(
        seed,
        seq=seq,
        seat=seat,
        version=version,
        out_dir=out_dir,
        repo_root=repo_root,
        versions_dir=versions_dir,
        when=when,
    )

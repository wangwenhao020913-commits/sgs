"""剧本模式的**接入层**：存档文件 I/O + 端点 + 战斗会话 + 进程内锁（M7 票 19）。

依据 **[票 04 §2、§3、§4、§6、§7、§8]** 与票 19 的验收。规则层一行不写在这里：
``RunState`` 状态机 / 棋盘 / 编译 / 结算 / 存档三段门全在 :mod:`sgs.script`（票 16–18），
本模块只做「读文件 → 调纯函数 → 写文件 / 起会话」，HTTP 路由在 :mod:`sgs_web.serve`。

**存档文件**（``runs/`` 下，与录像的 ``*.meta.json`` 不相交）：

- ``script-save.json``：主档；``.bak``：上一份；``.tmp``：写入中间名；
- 落盘纪律（票 04 §2）：先写 ``.tmp`` → ``os.replace(main, main.bak)`` → ``os.replace(tmp, main)``
  ——**两次 rename**。进程在两次 rename 之间被杀时主档缺失而 ``.bak`` 在，读档把这一格判成
  **可恢复的中断**（``broken`` + 「从我上一份恢复」），不判无存档。
- ``saved_at`` 由这里注入（``src/sgs/**`` 全域禁时钟）；``revision`` 的算术在
  :func:`sgs.script.stage_save`（内容没变 ⇒ 跳过写、不 +1）。

**三个进程级前提**（写进实现期文档归票 30）：

1. **同一 ``runs/`` 只许一个 ``serve.py``**——跨进程不做锁，只靠 ``revision`` 409 兜底；
   本仓既有隐含前提（``serve._SAVED`` 也是进程级）。
2. **一把进程内锁**串行化「读档 → 改 → 写」与「推进 / 作废会话」：``ThreadingHTTPServer``
   下两条请求可能交错，而存档是整份读写的。
3. **会话 id 不入档**：``s1/s2`` 是每个 ``GameRegistry`` 各自编号、进程重启从 ``s1`` 重来，
   故档内的身份是 ``run_id``（+ ``revision``）；会话 id 只是内存句柄。同一 run 同时**最多
   一个**战斗会话：新开 / 继续 / 再次进入战斗前，先按 ``run_id`` 作废旧会话（票 04 §4）。
"""

from __future__ import annotations

import os
import threading
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, NoReturn

from sgs.data import (
    RARITY_PRICES,
    RARITY_WEIGHTS,
    RELIC_PRICE,
    SKILL_VALUE_PRESET_SLOTS,
    EnemyDraw,
    Event,
    Identity,
    Mode,
    QuestionSource,
    Requirement,
    Room,
    RoomKind,
    RuleConfig,
    Script,
    ScriptLibrary,
    SkillValuePresets,
    SkillValueTable,
    room_clear_flags,
    diff_skill_values,
    hero_by_id,
    hero_skill_name,
    load_builtin_script_library,
    load_script_library,
    load_skill_value_presets,
    load_skill_values,
    merge_skill_values,
    save_skill_value_preset,
    script_digest,
    skill_value,
)
from sgs.engine import new_seed, solve_pve_outcome
from sgs.script import (
    SCRIPT_MODE_VERSION,
    Backpack,
    BattleSpec,
    ConvertSpec,
    EventSpec,
    NodeStatus,
    PickSpec,
    RunState,
    SaveStatus,
    SaveView,
    ScriptError,
    ScriptSave,
    SettleOrder,
    ShopSpec,
    Troop,
    UnknownSpec,
    available_next,
    current_node,
    dump_save,
    enter_node,
    inspect_save,
    layer_of,
    pending_node_of,
    progress_key,
    buy_shop_item,
    requirement_unmet_reason,
    settle_node,
    skill_price,
    stage_save,
)

from .descriptions import display_skill_description
from .display import (
    catalog_skill_name,
    global_skill_desc,
    non_hero_skill_name,
    script_skill_names,
)
from .session import Session
from .skill_catalog import skill_catalog

__all__ = [
    "SCRIPT_LIBRARY_FILENAME",
    "SCRIPT_SAVE_FILENAME",
    "SKILL_VALUE_PRESETS_FILENAME",
    "SaveConflict",
    "ScriptHttpError",
    "ScriptRuns",
    "script_not_found",
]

SCRIPT_SAVE_FILENAME: Final = "script-save.json"
"""剧本存档的主档名（票 04 §2）；``.bak`` / ``.tmp`` 由它派生。"""

SCRIPT_LIBRARY_FILENAME: Final = "script-library.json"
"""用户剧本库的文件名（票 03 §7 / 票 24）。文件不在 ⇒ 用内置库（本票只读它）。"""

SKILL_VALUE_PRESETS_FILENAME: Final = "skill-value-presets.json"
"""价值表本地预设的文件名（票 15 交出来的名字；锁表口径由本模块执行）。"""


# ---------------------------------------------------------------------------
# 错误：HTTP 层的三种语义（400 / 404 / 409）在这里生成，路由只负责发出去
# ---------------------------------------------------------------------------


class ScriptHttpError(Exception):
    """带状态码与**返回体**的接入层错误（路由捕获后原样下发）。

    三种用法对应票 04 §7 的 400 / 404 / 409：结构非法与规则拒绝是 400、寻址不到是 404、
    存档不可用或 ``revision`` 不匹配是 409（409 的体里带当前 ``revision`` 与摘要）。
    """

    def __init__(self, status: int, payload: dict[str, Any], message: str = "") -> None:
        self.status = status
        self.payload = payload
        super().__init__(message or str(payload.get("error", "")))


def script_not_found(message: str) -> ScriptHttpError:
    """404：没有存档 / 没有这一轮 / 没有这个会话。"""
    return ScriptHttpError(404, {"error": message}, message)


class SaveConflict(Exception):
    """409：``expected_revision`` 对不上 / 存档现在读不动（体里带当前 ``revision`` 与摘要）。"""

    def __init__(self, payload: dict[str, Any], message: str = "") -> None:
        self.payload = payload
        super().__init__(message or str(payload.get("error") or "存档状态已变化"))


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _now() -> str:
    """注入存档的 ``saved_at``（**时钟只住这一层**：``src/sgs/**`` 禁时钟）。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _dump_requirement(requirement: Requirement) -> dict[str, Any]:
    """``Requirement`` 的 JSON：``flags`` / ``not_flags`` + **设了的**四个下限。

    直接走模型的序列化（M8 票 14）：字段名与磁盘 / 编辑器 API 同名，没设的阈值由
    ``Requirement._drop_unset_thresholds`` 丢掉——于是这里不会漂成第二份字段表。
    """
    return requirement.model_dump(mode="json")


def _value_slot(value: object) -> int:
    """价值表槽号：0..4 的整数（含 bool / 字符串一律拒，HTTP 层映射 400）。"""
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value < SKILL_VALUE_PRESET_SLOTS
    ):
        raise ValueError(
            f"价值表槽位必须是 0..{SKILL_VALUE_PRESET_SLOTS - 1} 的整数：{value!r}"
        )
    return value


# ---------------------------------------------------------------------------
# 目录行（票 22）：整备面 / 三选一 / 商店显示一件东西要的三个数
# ---------------------------------------------------------------------------


def _skill_label(skill_id: str) -> str:
    """技能 / 遗物 id → 中文显示名（武将表反查；查不到就**原样印 id**，不编名字）。

    合成键（``yiji:give:0:0``）只看冒号前那一段——与 ``sgs_web.projection`` 的
    ``_skill_display_name`` 同一个读法。不在武将表里的 id（遗物 ``relic.*``、NPC ``npc.*``、
    将来任何新来源）走同一条 :func:`sgs_web.display.catalog_skill_name` 兜底（M7 票 34）：
    名字只有 ``CATALOG`` 那处定义一个来源，前端不抄第二份映射、这里也不按前缀特判。
    """
    head = skill_id.split(":", 1)[0]
    pieces = head.split(".")
    if len(pieces) >= 3 and pieces[0] == "hero":
        hero = hero_by_id(pieces[1])
        if hero is not None:
            return hero_skill_name(hero, head)
    # M8 票 07 / 13：非武将技能（6 条遗物）先取**显示短名**；`CATALOG` 的
    # `requirement` 那句仍留在 `desc` 里（展示全文 ≠ 显示名）。
    return non_hero_skill_name(head) or catalog_skill_name(head) or skill_id


def _skill_owner(skill_id: str) -> str:
    """技能 id → 拥有者（武将中文名）；遗物 / NPC / 合成键 ⇒ 空串（**不编拥有者**）。

    与 :func:`_skill_label` 同一个读法（只看冒号前那一段、按 ``hero.<id>.<skill>`` 反查武将表）。
    整备面与三选一的卡面按价值表的同一套 UI 画（名字 / 拥有者 / 售价），拥有者的唯一来源是
    武将表——前端不抄第二份映射。
    """
    head = skill_id.split(":", 1)[0]
    pieces = head.split(".")
    if len(pieces) >= 3 and pieces[0] == "hero":
        hero = hero_by_id(pieces[1])
        if hero is not None:
            return hero.name
    return ""


def _catalog_item(table: SkillValueTable, item_id: str) -> dict[str, Any] | None:
    """一件东西的目录行：``{name, owner, kind, rarity, price, desc}``；表外（不许卖也不许抽）⇒ ``None``。

    **价只读表**：技能价由 :func:`sgs.script.skill_price` 从**稀有度**现算（票 02 §4
    「一张表两用」），遗物固定 :data:`sgs.data.RELIC_PRICE`。前端不按稀有度自己乘价
    ——``RARITY_PRICES`` 在本仓只有一份真源（票 22 的备注）。

    ``owner`` 是技能拥有者（武将中文名；遗物 / 表外 ⇒ 空串）：整备面 / 三选一的卡面与
    技能价值表格子画同一套 UI（名字 + 灰字拥有者 + 售价），三处读同一个目录行。

    ``desc`` 是**给人看的**展示文案（ui-one-screen 票 01）：全文取自
    ``descriptions.json``，按注记裁切的那一步只住在
    :func:`sgs_web.descriptions.display_skill_description`——技能与遗物走同一个口，
    不按 ``relic.`` / 合成键前缀特判；查不到条目时是显式「暂无描述」。
    """
    if item_id in table.skills:
        value = skill_value(table, item_id)
        return {
            "name": _skill_label(item_id),
            "owner": _skill_owner(item_id),
            "kind": "skill",
            "rarity": value.rarity.value,
            "price": skill_price(table, item_id),
            "desc": display_skill_description(item_id),
        }
    if item_id in table.relics:
        return {
            "name": _skill_label(item_id),
            "owner": "",
            "kind": "relic",
            "rarity": None,
            "price": RELIC_PRICE,
            "desc": display_skill_description(item_id),
        }
    return None


def _spec_item_ids(spec: Any) -> list[str]:
    """``pending.spec`` 里会显示成"一件东西"的 id（战斗候选 / Boss 遗物 / 商店库存 / 三选一）。"""
    if isinstance(spec, BattleSpec):
        ids = [skill for round_ in spec.rewards for skill in round_]
        if spec.boss_relic is not None:
            ids.append(spec.boss_relic)
        return ids
    if isinstance(spec, ShopSpec):
        return [*spec.stock.skills, *spec.stock.relics]
    if isinstance(spec, PickSpec):
        return list(spec.candidates)
    if isinstance(spec, UnknownSpec):
        return _spec_item_ids(spec.revealed.spec)
    return []


def _effect_item_ids(events: Sequence[Mapping[str, Any]]) -> list[str]:
    """事件选项的 ``grant_skill`` / ``grant_relic`` 后果（事件页要显示"给什么"）。"""
    ids: list[str] = []
    for event in events:
        for option in event.get("options") or ():
            for effect in option.get("effects") or ():
                kind = effect.get("kind")
                item = effect.get("skill") if kind == "grant_skill" else effect.get("relic")
                if kind in ("grant_skill", "grant_relic") and item:
                    ids.append(str(item))
    return ids


def _room_event_ids(library: ScriptLibrary, room: Room) -> list[str]:
    """房间**自己**的事件 id：``event`` 单条 + ``event_pool`` 整池（票 19 的两种写法）。

    整池保持作者的顺序；去重交给调用方的 ``dict.fromkeys``（两种写法同时出现 = 手改的坏档，
    也不该把同一条列两遍）。
    """
    ids: list[str] = [] if room.event is None else [room.event]
    if room.event_pool is not None:
        pool = next(
            (item for item in library.event_pools if item.id == room.event_pool), None
        )
        ids.extend(() if pool is None else pool.events)
    return ids


def _pending_face_event_id(
    library: ScriptLibrary, run: RunState, room_id: str
) -> str | None:
    """这一拍**事件面**要显示的那条事件 id；``room_id`` 不是待结算节点的房间 ⇒ ``None``。

    事件面（``scriptFaceRenderEvent``）读**待结算节点在棋盘上的那个房间**的 ``events``（前端
    ``scriptLoadoutInnerRoom``：问号房揭晓时是 ``room.revealed``，其余就是它自己）——这里与
    它同一份判据，避免"服务端往别的房间并一条、前端在另一个房间找"。

    - ``EventSpec``（事件房 / 问号池事件源）自己带 ``event_id``；
    - ``ConvertSpec``（转化台开着时的回看面）读开台前记下的那条（票 27）；
    - ``PickSpec``（三选一挂起时）读打开它的那条（票 30）：挂起期间事件面仍应找得到它；
    - 战斗 / 商店 / 问号揭晓不画事件面 ⇒ ``None``（揭晓的内层事件房由它自己的 ``event`` /
      ``event_pool`` 列出来）。
    """
    pending = run.pending
    if pending is None:
        return None
    spec = pending.spec
    if isinstance(spec, EventSpec):
        event_id = spec.event_id
    elif isinstance(spec, ConvertSpec):
        event_id = spec.event_id
    elif isinstance(spec, PickSpec):
        event_id = spec.event_id
    else:
        return None
    if event_id is None:
        return None
    script = next((item for item in library.scripts if item.id == run.script_id), None)
    if script is None:  # 存档语义门已经拒绝断链；这里不让载荷变成 500
        return None
    node = pending_node_of(layer_of(script, run.layer_index), pending)
    return event_id if node.room == room_id else None


def _resource_payload(run: RunState) -> dict[str, Any]:
    """跨战斗资源的**只读投影**（M8 票 13）：士气 / 士气上限 / 兵 / 已见事件计数。

    摘要（开局页 / 409 体）与棋盘 ``run`` 块共用这一份：两处各写一遍会让"士气显示在哪"变成
    第二份算术。``troop`` 原样 dump ``RunState.troop``（``None`` = 这一轮没有兵）；
    ``seen_event_count`` 只给**数量**——已揭晓过哪些事件是问号池的去重账本，不是界面事实
    （不把未揭晓的抽签结果 / 已见清单漏给前端）。
    """
    return {
        "morale": run.morale,
        "morale_cap": run.morale_cap,
        "troop": None if run.troop is None else run.troop.model_dump(mode="json"),
        "seen_event_count": len(run.seen_events),
    }


def _relic_names(run: RunState) -> list[str]:
    """遗物栏的两栏名字之一：**显示名**列表（顺序 = ``run.relics``）。

    真源是 :func:`sgs_web.display.non_hero_skill_name`（票 07 的六条遗物短名）；表外的合成
    遗物（测试进料里的 ``equip.*``）退回 :func:`_skill_label` 的同一条兜底，不编名字。
    """
    return [non_hero_skill_name(relic) or _skill_label(relic) for relic in run.relics]


def _tag_rows(run: RunState, library: ScriptLibrary) -> list[dict[str, str]]:
    """标签栏的**只读投影**（M8 票 34 / ADR-037）：当前持有、**且有规则**的标签。

    一行 = ``{id, name, text}``：``id`` 是库实体 ``TagRule.id``（展示与前端 key），``name`` /
    ``text`` 是作者内容（``text`` 就是悬停说明）。顺序 = ``library.tag_rules`` 的规则顺序，
    与 ``RunState.tag_events`` 的回执顺序同源。

    与 :func:`_relic_names` 同姿态：未获得的标签**一条都不下发**（不把整张规则表漏给前端）；
    没有规则的 flag 只是普通条件标签，不进这一栏。
    """
    held = set(run.flags)
    return [
        {"id": rule.id, "name": rule.name, "text": rule.text}
        for rule in library.tag_rules
        if rule.tag in held
    ]


def _global_skills(script: Script, library: ScriptLibrary) -> list[dict[str, str]]:
    """遗物栏的另一栏：**剧本级**全局技能的行（顺序 = ``Script.global_skills``；票 28）。

    一行 = ``{id, name, desc}``：名字是作者内容（``GlobalSkill.name``），说明由
    :func:`sgs_web.display.global_skill_desc` 从库实体算出来（服务端唯一真源，前端只印）。
    引用断链（语义坏库）时名字原样印 id、说明留空，不让棋盘整个画不出来。
    """
    names = script_skill_names(library.global_skills)
    definitions = {str(item.id): item for item in library.global_skills}
    rows: list[dict[str, str]] = []
    for reference in script.global_skills:
        definition = definitions.get(reference.skill)
        rows.append(
            {
                "id": reference.skill,
                "name": names.get(reference.skill, reference.skill),
                "desc": "" if definition is None else global_skill_desc(definition),
            }
        )
    return rows


def _global_skill_names(script: Script, library: ScriptLibrary) -> list[str]:
    """遗物栏的另一栏：**剧本级**全局技能的名字（顺序 = ``Script.global_skills``）。

    名字是作者内容（``GlobalSkill.name``），经 :func:`sgs_web.display.script_skill_names`
    与遗物短名并成同一张表；引用断链（语义坏库）时原样印 id，不让棋盘整个画不出来。
    从 :func:`_global_skills` 取名字 ⇒ 两份载荷**同源同序**（票 28 的判据）。
    """
    return [row["name"] for row in _global_skills(script, library)]


def _int_field(body: Mapping[str, Any], name: str) -> int:
    value = body.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数：{value!r}")
    return value


def _expected_revision(body: Mapping[str, Any]) -> int:
    """写端点的 ``expected_revision``（必填：缺它 = 结构非法，400 而不是 409）。"""
    if "expected_revision" not in body:
        raise ValueError("写端点必须带 expected_revision（票 04 §7）")
    return _int_field(body, "expected_revision")


def _optional_revision(body: Mapping[str, Any]) -> int | None:
    if "expected_revision" not in body or body["expected_revision"] is None:
        return None
    return _int_field(body, "expected_revision")


def _id_list(body: Mapping[str, Any], name: str) -> tuple[str | None, ...]:
    raw = body.get(name, ())
    if raw is None:
        return ()
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        raise ValueError(f"{name} 必须是数组：{raw!r}")
    out: list[str | None] = []
    for item in raw:
        if item is not None and (not isinstance(item, str) or not item):
            raise ValueError(f"{name} 的元素必须是非空技能 id 或 null：{item!r}")
        out.append(item)
    return tuple(out)


def _purchases(body: Mapping[str, Any]) -> tuple[str, ...]:
    """商店购买清单：技能 / 遗物 id 的数组（``null`` 不是一件商品）。"""
    items = _id_list(body, "purchases")
    if any(item is None for item in items):
        raise ValueError(f"purchases 的元素必须是非空技能 id：{body.get('purchases')!r}")
    return tuple(item for item in items if item is not None)


def _int_list(body: Mapping[str, Any], name: str) -> tuple[int, ...] | None:
    raw = body.get(name)
    if raw is None:
        return None
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        raise ValueError(f"{name} 必须是数组：{raw!r}")
    out: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError(f"{name} 的元素必须是整数：{item!r}")
        out.append(item)
    return tuple(out)


def _unique_or_refuse(ids: Sequence[str | None], *, label: str) -> None:
    seen = {item for item in ids if item is not None}
    if len(seen) != sum(1 for item in ids if item is not None):
        raise ValueError(f"{label}里有重复的技能 id：同一技能不可重复持有（票 02 §3）")


# ---------------------------------------------------------------------------
# 剧本模式接入层
# ---------------------------------------------------------------------------


class ScriptRuns:
    """``runs/`` 这一份剧本存档的全部读写与端点语义。

    ``sessions`` 是 :class:`sgs_web.serve.GameRegistry`（鸭子类型：``sessions`` 表 +
    ``create_battle_session``）——战斗会话与录像的落盘规则复用既有那一条路，不另建注册表。
    """

    def __init__(self, *, runs_dir: Path, sessions: Any) -> None:
        self.runs_dir = Path(runs_dir)
        self._sessions = sessions
        # 一把锁串行化「读档 → 改 → 写」与「推进 / 作废会话」（票 04 §4：跨进程不做锁）。
        self._lock = threading.RLock()
        # run_id → session_id：**内存句柄**，绝不进档（票 04 §4）。
        self._battles: dict[str, str] = {}

    # -- 路径 ---------------------------------------------------------------

    @property
    def save_path(self) -> Path:
        return self.runs_dir / SCRIPT_SAVE_FILENAME

    @property
    def backup_path(self) -> Path:
        return self.save_path.with_name(f"{self.save_path.name}.bak")

    @property
    def tmp_path(self) -> Path:
        return self.save_path.with_name(f"{self.save_path.name}.tmp")

    @property
    def library_path(self) -> Path:
        return self.runs_dir / SCRIPT_LIBRARY_FILENAME

    @property
    def presets_path(self) -> Path:
        return self.runs_dir / SKILL_VALUE_PRESETS_FILENAME

    # -- 文件读写（两次 rename） --------------------------------------------

    @staticmethod
    def _read_bytes(path: Path) -> bytes | None:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def save_exists(self) -> bool:
        """锁表的唯一判据：**只看文件存在**（含只剩 ``.bak`` 的恢复态、含坏档，票 04 §6）。"""
        return self.save_path.exists() or self.backup_path.exists()

    def save_view(self) -> SaveView:
        """三态判定（纯函数 :func:`sgs.script.inspect_save` 读两坨字节）。"""
        return inspect_save(
            main=self._read_bytes(self.save_path),
            backup=self._read_bytes(self.backup_path),
            file=str(self.save_path),
            backup_file=str(self.backup_path),
        )

    def _write_save(self, save: ScriptSave) -> None:
        """整份落盘：``.tmp`` → 轮换 ``.bak`` → 主档（**两次 rename**，票 04 §2）。"""
        self.save_path.parent.mkdir(parents=True, exist_ok=True)
        self.tmp_path.write_text(dump_save(save), encoding="utf-8")
        if self.save_path.exists():
            os.replace(self.save_path, self.backup_path)
        os.replace(self.tmp_path, self.save_path)

    def _restore_bytes(self, data: bytes) -> None:
        """把一坨**原字节**写回主档（「从我上一份恢复」：不改 ``revision``、不轮换备份）。"""
        self.save_path.parent.mkdir(parents=True, exist_ok=True)
        self.tmp_path.write_bytes(data)
        os.replace(self.tmp_path, self.save_path)

    def _delete_files(self) -> None:
        """删档三路共用的落点：主档 + ``.bak``（``.tmp`` 顺手清掉，它从来不是存档）。"""
        for path in (self.save_path, self.backup_path, self.tmp_path):
            path.unlink(missing_ok=True)

    # -- 摘要 / 三态返回体 ---------------------------------------------------

    @staticmethod
    def _summary(save: ScriptSave) -> dict[str, Any]:
        """开局页摘要行的那几个数（票 04 §6；展示归票 20，数据在这里）。"""
        run = save.run
        script = next(
            (item for item in save.script_snapshot.scripts if item.id == run.script_id),
            None,
        )
        return {
            "script_id": run.script_id,
            "script_name": script.name if script is not None else run.script_id,
            "layer_index": run.layer_index,
            "layer_count": len(script.layers) if script is not None else 0,
            "settled_nodes": len(run.node_status),
            "coins": run.coins,
            # M8 票 13：跨战斗资源在开局页摘要里也读得到（与棋盘 ``run`` 块同一份投影）。
            **_resource_payload(run),
        }

    def save_payload(self) -> dict[str, Any]:
        """``GET /api/script-save``：三态 + 摘要 + ``.bak`` 可恢复性 + 锁表。"""
        return self._view_payload(self.save_view())

    def _view_payload(self, view: SaveView) -> dict[str, Any]:
        save = view.save
        return {
            "status": view.status.value,
            "run_id": None if save is None else save.run.run_id,
            "revision": None if save is None else save.run.revision,
            "saved_at": view.saved_at,
            "summary": None if save is None else self._summary(save),
            "bak_available": view.bak_available,
            "bak_saved_at": view.bak_saved_at,
            "reason": view.reason,
            "value_table_locked": self.save_exists(),
        }

    def _conflict_payload(self, *, reason: str = "") -> dict[str, Any]:
        """409 的体：当前 ``revision`` + 摘要（票 04 §4），坏档时再用 ``reason`` 说原因。"""
        payload = self.save_payload()
        if reason:
            payload["error"] = reason
        else:
            payload["error"] = "revision 已过期：请按当前 revision 重取棋盘"
        return payload

    def _refuse_unusable(self, view: SaveView) -> NoReturn:
        raise SaveConflict(
            {**self._view_payload(view), "error": f"存档不可用：{view.reason}"}
        )

    def _require_save(self) -> tuple[SaveView, ScriptSave]:
        """读当前存档；``missing`` ⇒ 404、``broken`` ⇒ 409（绝不把坏档当空档）。"""
        view = self.save_view()
        if view.status is SaveStatus.MISSING:
            raise script_not_found("没有剧本存档")
        if view.status is SaveStatus.BROKEN or view.save is None:
            self._refuse_unusable(view)
        return view, view.save

    def _require_run(self, run_id: str) -> tuple[SaveView, ScriptSave]:
        view, save = self._require_save()
        if save.run.run_id != run_id:
            raise script_not_found(f"没有这一轮：{run_id}")
        return view, save

    def _require_revision(self, save: ScriptSave, expected: int) -> None:
        if expected != save.run.revision:
            raise SaveConflict(self._conflict_payload())

    def _checked_revision(self, save: ScriptSave, body: Mapping[str, Any]) -> None:
        self._require_revision(save, _expected_revision(body))

    # -- 价值表（锁表 / 生效表 / 编辑面） ------------------------------------

    def _value_state(
        self, slot: int | None = None
    ) -> tuple[SkillValueTable, SkillValuePresets, int]:
        """默认表 + 预设 + **这一屏要编辑 / 生效的槽号**（``None`` = ``presets.active``）。"""
        base = load_skill_values()
        presets = load_skill_value_presets(self.presets_path, base=base)
        index = presets.active if slot is None else _value_slot(slot)
        return base, presets, index

    def value_table(self) -> SkillValueTable:
        """本地生效表 = 随包默认表 + **``presets.active`` 那一槽**的差异（M7 票 02）。

        ``active`` 是 ``skill-value-presets.json`` 的结构字段（缺省 0，老文件照读成 0）；
        运行期与 ``GET /api/script-values`` / ``POST …/preset`` 读的都是它，不再有第二个
        "第 0 槽"的写死常量。
        """
        base = load_skill_values()
        presets = load_skill_value_presets(self.presets_path, base=base)
        return merge_skill_values(base, presets.slots[presets.active])

    def _value_payload(self, slot: int | None = None) -> dict[str, Any]:
        """``GET /api/script-values`` 的整份载荷（POST 回包也走它，形状只有一份）。

        行 / 遗物的名字与描述走**票 01 的目录拼装模块**（``skill_catalog``，武将技能段与
        ``/api/skill-catalog`` 同源；遗物走同一个 ``_skill_label`` + 展示口）。
        ``price`` 由 ``skill_price`` / ``RELIC_PRICE`` 现算，``prices`` / ``weights`` 读
        代码常数——前端不乘价、不抄第二份权重。
        """
        base, presets, index = self._value_state(slot)
        table = merge_skill_values(base, presets.slots[index])
        catalog = {
            row["id"]: row for row in skill_catalog() if row.get("carrier") == "hero"
        }
        rows: list[dict[str, Any]] = []
        for skill_id, value in table.skills.items():
            row = catalog.get(skill_id)
            rows.append(
                {
                    "id": skill_id,
                    "name": row["name"] if row is not None else _skill_label(skill_id),
                    "owner": (row or {}).get("owner") or "",
                    "kingdom": (row or {}).get("kingdom"),
                    "desc": (
                        row["desc"]
                        if row is not None
                        else display_skill_description(skill_id)
                    ),
                    "enabled": value.enabled,
                    "rarity": value.rarity.value,
                    "price": skill_price(table, skill_id),
                }
            )
        relics = [
            {
                "id": relic_id,
                "name": _skill_label(relic_id),
                "desc": display_skill_description(relic_id),
                "enabled": enabled,
                "price": RELIC_PRICE,
            }
            for relic_id, enabled in table.relics.items()
        ]
        return {
            "slot_count": SKILL_VALUE_PRESET_SLOTS,
            "active": presets.active,
            "locked": self.save_exists(),
            "slots": [
                {
                    "index": at,
                    "differences": len(preset.skills) + len(preset.relics),
                    "active": at == presets.active,
                }
                for at, preset in enumerate(presets.slots)
            ],
            "rows": rows,
            "relics": relics,
            "prices": {
                rarity.value: price for rarity, price in RARITY_PRICES.items()
            },
            "weights": {
                rarity.value: weight for rarity, weight in RARITY_WEIGHTS.items()
            },
        }

    def values_payload(self, *, slot: int | None = None) -> dict[str, Any]:
        """``GET /api/script-values[?slot=k]``：缺省 ``slot = active``；越界由 ``_value_slot`` 拒。"""
        with self._lock:
            return self._value_payload(slot)

    def save_values_preset(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /api/script-values/preset``：全量生效表 → 差异 → 原子写 + 置 active。

        ``table`` 是**全量生效表**（不是差异）：服务端用 :func:`diff_skill_values` 求差异，
        校验（未知 id / 非法稀有度 / 越界槽）不过 ⇒ ``ValueError``（HTTP 400）且不落盘。
        存档存在 ⇒ **409**（体里带 ``value_table_locked: true``），文件一个字节都不动。
        无 ``revision``：与将池预设同姿态（单写者进程、本地便利状态），锁表是唯一冲突语义。
        """
        with self._lock:
            if self.save_exists():
                payload = self._value_payload()
                payload["error"] = (
                    "存档存在 ⇒ 价值表只读：解锁 = 结束本轮或放弃存档"
                )
                payload["value_table_locked"] = True
                raise ScriptHttpError(409, payload)
            if not isinstance(body, Mapping):
                raise ValueError(f"价值表保存请求必须是对象：{body!r}")
            slot = _value_slot(body.get("slot"))
            raw_table = body.get("table")
            if not isinstance(raw_table, Mapping):
                raise ValueError(f"table 必须是对象：{raw_table!r}")
            base = load_skill_values()
            table = SkillValueTable.model_validate(
                {
                    "schema_version": base.schema_version,
                    "skills": raw_table.get("skills"),
                    "relics": raw_table.get("relics"),
                }
            )
            for label, submitted, known in (
                ("技能", set(table.skills), set(base.skills)),
                ("遗物", set(table.relics), set(base.relics)),
            ):
                unknown = sorted(submitted - known)
                if unknown:
                    raise ValueError(f"table 里有价值表不认识的{label} id：{unknown}")
                missing = sorted(known - submitted)
                if missing:
                    raise ValueError(f"table 缺少价值表里的{label}：{missing}")
            preset = diff_skill_values(base, table)
            save_skill_value_preset(
                path=self.presets_path,
                slot=slot,
                preset=preset,
                base=base,
                active=slot,
            )
            return self._value_payload()

    # -- 剧本库 -------------------------------------------------------------

    def library(self) -> ScriptLibrary:
        """运行期库：用户库（``runs/script-library.json``）优先，没有就用内置库。

        坏库 ⇒ :class:`~sgs.data.DataLoadError`（路由映射 400）：运行期严格档（票 14 的
        ``load_script_library``），"允许保存坏库"只属于编辑器路径（票 24）。
        """
        if not self.library_path.exists():
            return load_builtin_script_library()
        return load_script_library(
            self.library_path.read_bytes(), file=str(self.library_path)
        )

    def _script(self, library: ScriptLibrary, script_id: object) -> Script:
        if not isinstance(script_id, str) or not script_id:
            raise ValueError(f"script_id 必须是非空字符串：{script_id!r}")
        script = next((item for item in library.scripts if item.id == script_id), None)
        if script is None:
            raise ValueError(
                f"剧本库里没有 {script_id!r}（现有：{[item.id for item in library.scripts]}）"
            )
        return script

    # -- 战斗会话 -----------------------------------------------------------

    def _kill_battle(self, run_id: str) -> bool:
        """按 ``run_id`` 作废该 run 的战斗会话（僵尸清扫 / ``suspend`` 的共同落点）。

        "作废" = 标 ``abandoned`` + 从 ``GameRegistry.sessions`` 移除 ⇒ 后续取 404、
        ``advance_clock`` 再也碰不到它、``save_if_finished`` 对它零动作（票 04 §4）。
        """
        session_id = self._battles.pop(run_id, None)
        if session_id is None:
            return False
        session = self._sessions.sessions.pop(session_id, None)
        if session is not None:
            session.abandoned = True
        return True

    def _kill_all_battles(self) -> None:
        """作废**全部**已跟踪的战斗会话（换档 / 删档时用：一份存档只有一轮）。"""
        for run_id in list(self._battles):
            self._kill_battle(run_id)

    @staticmethod
    def _battle_spec(run: RunState) -> BattleSpec | None:
        """``pending.spec`` 是不是一场战斗（问号房揭晓成战斗也算）。"""
        if run.pending is None:
            return None
        spec = run.pending.spec
        if isinstance(spec, BattleSpec):
            return spec
        inner = getattr(spec, "revealed", None)
        if inner is not None and isinstance(inner.spec, BattleSpec):
            return inner.spec
        return None

    def _start_battle(self, run: RunState, spec: BattleSpec) -> str:
        """用档内冻结的 ``PveConfig`` + ``battle_seed`` 起一局（重打该场 = 同一场）。

        写 S_enter **之后**才走到这里：写失败 ⇒ 400 且不起会话，不留「档里没有、内存里有」
        的半个节点（票 04 §3）。
        """
        rule_config = RuleConfig(
            player_count=len(spec.pve.identities),
            mode=Mode.PVE,
            pve=spec.pve,
        )
        session = self._sessions.create_battle_session(
            rule_config=rule_config, seed=spec.battle_seed
        )
        self._battles[run.run_id] = session.session_id
        return session.session_id

    @staticmethod
    def _troop_seat(spec: BattleSpec, run: RunState) -> int | None:
        """这一场的**兵座**下标；``None`` = 这一场没有兵座（不扣账）。

        兵座是 :func:`sgs.script.compile_battle` 在 ``run.troop`` 非空时**追加在座位表末尾**
        的那个 ally 合成座位（spec §7）。故判据是"编译时 run 里有兵" + 末尾那座确为无武将的
        ally 座位——两句都对不上就当作没有兵座（fail-closed：没证据不扣兵）。
        """
        if run.troop is None or not spec.pve.seats:
            return None
        seat = len(spec.pve.seats) - 1
        if spec.pve.identities[seat] is not Identity.ALLY:
            return None
        if spec.pve.seats[seat].hero is not None:
            return None
        return seat

    @staticmethod
    def _troop_seat_alive(session: Session, seat: int) -> bool:
        """兵座这一场有没有活下来：**记录流判定** + 终局存活集合复核。

        记录流的读法：该座位最后一次 ``hp_change`` 的 ``after``——``0`` = 被打到 0（阵亡），
        没有这条记录 = 一次都没掉过体力（活着）。它与该局终局的存活集合必须一致（同
        :meth:`_battle_won` 的两处复核姿态）：不一致说明记录流与引擎各说各话，直接 400，
        绝不静默扣兵。

        ``pass_away``（技能直接致死、没有 ``hp_change``）今天到不了兵座：它是 ``upgrade_troop``
        授予的技能之一，而兵的技能集合里没有致死手段；真出现时这条复核会**判红**而不是漏账。
        """
        last_hp_change = None
        for record in session.records():
            if getattr(record, "delta_type", None) != "hp_change":
                continue
            if getattr(record, "seat", None) == seat:
                last_hp_change = record
        by_records = True if last_hp_change is None else last_hp_change.after > 0
        final = session.engine.state.players[seat].alive
        if by_records != final:
            raise ValueError(
                f"兵座 {seat} 的记录流读数（{'活' if by_records else '阵亡'}）与"
                f"终局存活集合（{'活' if final else '阵亡'}）不一致：拒绝结算，避免静默扣兵"
            )
        return final

    # -- 棋盘视图 -----------------------------------------------------------

    def _board(
        self,
        view: SaveView,
        *,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """棋盘 / 继续 / 背包三条路共用的视图（票 04 §3：继续 = 读档回棋盘，不重建引擎）。"""
        save = view.save
        assert save is not None, "棋盘只从 ok 存档里画"
        run = save.run
        library = save.script_snapshot
        script = next(item for item in library.scripts if item.id == run.script_id)
        layer = script.layers[run.layer_index]

        board_error: dict[str, str] | None = None
        available: tuple[Any, ...] = ()
        if run.pending is None:
            try:
                # ``run.reach`` = 事件写入的一次性覆盖（仙人指路 / 大雾迷途，M8 票 04）：
                # 可到达集的判据只在 :mod:`sgs.script.board` 里写一份，这里必须把覆盖带上，
                # 否则棋盘（载荷）与 ``enter_node``（服务端）会各算一套"下一格"。
                available = available_next(
                    layer,
                    flags=run.flags,
                    node_status=run.node_status,
                    reach=run.reach,
                )
            except ScriptError as error:  # 死路 / 大节已打通：棋盘上要能看见原因
                board_error = {
                    "rule_id": error.rule_id,
                    "loc": error.loc,
                    "reason": error.reason,
                }
        available_ids = [node.id for node in available]
        if run.pending is not None:
            current_id = run.pending.node_id.partition("/")[2]
        else:
            node = current_node(
                layer,
                node_status=run.node_status,
                pending=run.pending,
                # 覆盖的 ``source`` 是「这一步从哪儿出发」的事实：``close_node`` 关掉的远处
                # 节点也进 ``node_status``，只按"最靠后已结算"会把当前指到它的格子上。
                reach=run.reach,
            )
            current_id = None if node is None else node.id

        statuses = run.node_status
        nodes = [
            {
                "id": node.id,
                "row": node.row,
                "col": node.col,
                "status": self._status_of(statuses, progress_key(layer.id, node.id)),
                "current": node.id == current_id,
                "available": node.id in available_ids,
                "room": self._room(library, node.room, run=run),
            }
            for node in layer.nodes
        ]
        # 票 22「问号揭晓」：揭晓后要**按内层房间的流程走**，可 `pending.spec.revealed`
        # 只有 room id + 内层 spec——名字 / 文案 / 事件选项都在房间面上（票 16 的明说读法）。
        # 故待结算的那个问号节点在自己的 `room` 上多一个 `revealed`（与 `_room` 同形）。
        if run.pending is not None and isinstance(run.pending.spec, UnknownSpec):
            revealed_id = run.pending.spec.revealed.room
            for item in nodes:
                if item["id"] == current_id:
                    item["room"]["revealed"] = self._room(library, revealed_id, run=run)
        payload: dict[str, Any] = {
            "run_id": run.run_id,
            "revision": run.revision,
            "script": {
                "id": script.id,
                "name": script.name,
                "version": script.version,
                "digest": script_digest(script),
            },
            "layer": {
                "id": layer.id,
                "name": layer.name,
                "index": run.layer_index,
                "count": len(script.layers),
                "rows": layer.grid.rows,
                "cols": layer.grid.cols,
            },
            "nodes": nodes,
            "edges": [
                {
                    "from": edge.from_,
                    "to": edge.to,
                    "requires": _dump_requirement(edge.requires),
                }
                for edge in layer.edges
            ],
            "available_next": available_ids,
            "board_error": board_error,
            # 整备面 / 三选一 / 商店显示"一件东西"要的三个数（票 22 的备注：价格一律
            # 服务端下发）。行只覆盖**这一屏真的会显示的那些 id**，不下发整张价值表。
            "catalog": self._catalog(
                save.value_table,
                run=run,
                room=(
                    None
                    if current_id is None
                    else next(
                        (item["room"] for item in nodes if item["id"] == current_id),
                        None,
                    )
                ),
            ),
            "pending": (
                None
                if run.pending is None
                else {
                    "node_id": run.pending.node_id,
                    "spec": run.pending.spec.model_dump(mode="json"),
                }
            ),
            # 「刚才触发了什么」的一次性回执（M8 票 34）：进入节点时由 ``enter_node`` 写，
            # 每次进入整体换掉；界面的提示行只印这里的 ``applied``（前端不自己解释效果）。
            "tag_events": [
                event.model_dump(mode="json") for event in run.tag_events
            ],
            "run": {
                "seed": run.seed,
                "chosen_hero": run.chosen_hero,
                "roster_candidates": list(run.roster_candidates),
                "layer_index": run.layer_index,
                "flags": list(run.flags),
                "coins": run.coins,
                "backpack": run.backpack.model_dump(mode="json"),
                # script-batch-2 票 02（ADR-040）：兵法槽的格号（整备面给这些格画「兵法」签）。
                "bagua_slots": list(run.bagua_slots),
                "relics": list(run.relics),
                # M8 票 13：遗物与剧本级全局技能**各一栏**（只给名字；棋盘右栏只显示名字）。
                "relic_names": _relic_names(run),
                "global_skill_names": _global_skill_names(script, library),
                # M8 票 28：同一份行的说明版（整备面 / 详情页读 name + desc；名字列仍保留）。
                "global_skills": _global_skills(script, library),
                # M8 票 34：标签栏（与遗物同姿态的只读投影，只列当前持有且有规则的）。
                "tags": _tag_rows(run, library),
                # 跨战斗资源：士气 / 士气上限 / 兵 / 已见事件**计数**（与摘要同一份投影）。
                **_resource_payload(run),
                "node_status": {
                    key: value.value if isinstance(value, NodeStatus) else value
                    for key, value in run.node_status.items()
                },
            },
            "save": self._view_payload(view),
            "value_table_locked": self.save_exists(),
            "session_id": session_id,
        }
        return payload

    @staticmethod
    def _status_of(statuses: Mapping[str, Any], key: str) -> str | None:
        value = statuses.get(key)
        return None if value is None else str(getattr(value, "value", value))

    # -- 目录行（票 22：整备面 / 三选一 / 商店显示的"一件东西"） -------------

    def _catalog(
        self,
        table: SkillValueTable,
        *,
        run: RunState,
        room: Mapping[str, Any] | None,
    ) -> dict[str, dict[str, Any]]:
        """本屏"一件东西"的目录行：``{name, owner, kind, rarity, price, desc}``。

        只收**这一屏真的会显示的那些 id**（不下发整张价值表）：背包 24 格、遗物栏、
        ``pending.spec``（三选一候选 / Boss 遗物 / 商店库存 / 揭晓内层）、待结算房间的
        事件后果。价读**档内**冻结价值表（票 04 §6 的锁表口径在这一层生效），表外 id
        不造行（前端退回原样 id，不编造价格）。``owner``（M7 打磨批后续）= 技能拥有者，
        整备面 / 三选一的技能卡与价值表画同一套 UI 时要它。
        """
        ids: list[str] = [slot for slot in run.backpack.slots if slot is not None]
        ids.extend(run.relics)
        if run.pending is not None:
            ids.extend(_spec_item_ids(run.pending.spec))
        if room is not None:
            ids.extend(_effect_item_ids(room.get("events") or ()))
            # 问号房揭晓出来的内层房间也是这一屏（揭晓后按它的流程走）：它的事件后果同样要名字。
            ids.extend(_effect_item_ids((room.get("revealed") or {}).get("events") or ()))
        rows: dict[str, dict[str, Any]] = {}
        for item_id in dict.fromkeys(ids):
            row = _catalog_item(table, item_id)
            if row is not None:
                rows[item_id] = row
        return rows

    # -- 房间（悬停卡的进料：够画座位布局与敌人信息，票 21） -----------------

    def _room(
        self, library: ScriptLibrary, room_id: str, *, run: RunState
    ) -> dict[str, Any]:
        """房间的悬停卡进料；``run`` 既给事件选项的灰显判据（票 14）也给事件面的并集规则。

        事件选项的条件读**整份** ``RunState``（不是只读 flags）：服务端用结算那同一份
        ``requirement_unmet_reason`` 现算 ``disabled`` / ``disabled_reason``，前端只印。

        **``events`` 的一条规则**（M8 票 27 收口 19 / 26 两票的补丁）：这个房间**自己**的事件
        （``room.event`` 单条 + ``room.event_pool`` 整池，按 id 去重）**并上**"这一拍要以事件面
        显示的那一条"——``pending.spec`` 是 :class:`EventSpec` ⇒ 它的 ``event_id``；是
        :class:`ConvertSpec`（转化台开着时的「取消」回看）⇒ 它记着的那条（票 27）。

        前端 ``scriptFaceEvent()`` 在 ``room.events`` 里按 ``pending.spec.event_id`` 找事件，
        找不到就印"房间里没有这次抽出的事件"（用户 2026-12-01 实机）。事件房 + 单个 ``event``
        （票 19 的写法：神秘商人 / 人妖乱象）、问号池的 ``event_pool`` 源（票 26）、以及
        ``open_convert`` 之后的回看，之前都只按 ``room.event_pool`` 投影 ⇒ 丢这一条。

        只并**该房间自己的**（待结算节点在棋盘上的那个房间，也就是事件面读的那个）——不把
        整张事件表塞进每个房间：既控载荷大小，也不把没抽到的事件泄露到别的房间上。
        """
        room = next((item for item in library.rooms if item.id == room_id), None)
        if room is None:  # 存档语义门已经拒绝断链，这里只剩调用方传错 id
            raise script_not_found(f"房间里没有 {room_id!r}")
        payload: dict[str, Any] = {
            "id": room.id,
            "name": room.name,
            "kind": room.kind.value,
            "is_boss": room.is_boss,
            "text": room.text,
            "battle": None,
            "event_pool": room.event_pool,
            "events": [],
            "pool": [],
            # 棋盘体今天只读"完成时设哪些标签"（票 02 把它换成整份效果列表）。
            "on_clear": {"set_flags": list(room_clear_flags(room))},
        }
        if room.battle is not None:
            payload["battle"] = self._battle(library, room)
        event_ids = _room_event_ids(library, room)
        face_event_id = _pending_face_event_id(library, run, room.id)
        if face_event_id is not None:
            event_ids.append(face_event_id)
        events_by_id = {event.id: event for event in library.events}
        payload["events"] = [
            self._event(events_by_id[event_id], run=run)
            for event_id in dict.fromkeys(event_ids)  # 去重：整池里已有就不再加一份
            if event_id in events_by_id  # 快照里没有那条事件（手改 / 过期）⇒ 不造行，不抛 500
        ]
        if room.kind is RoomKind.UNKNOWN:
            payload["pool"] = self._pool_rows(library, room, run=run)
        return payload

    def _pool_rows(
        self, library: ScriptLibrary, room: Room, *, run: RunState
    ) -> list[dict[str, Any]]:
        """问号池的悬停卡行：按 ``entry.source`` 三源分派（票 17 / 24）。

        读法与 :func:`sgs.script.compile._revealed_spec` **同一套**（不另立一份解读）：

        - ``room`` 源 ⇒ 一行 = 那一个房间的投影（v1 的旧形状，键一个不改）；
        - ``battle_pool`` 源 ⇒ ``battle_rooms`` **逐房间各一行**——kind / name 取那些房间
          自己的（它们恒是 ``battle``），权重沿用条目（抽取时先按条目权重选源、再在源内
          均匀抽，故行上的权重仍是"这个源的分量"）；
        - ``event_pool`` 源 ⇒ 一行**描述池子**：池不是房间，故 ``room: None``，name = 池名，
          ``event_ids`` = 会抽的事件 id（悬停卡据此显示"会抽哪些事件"）。池被删（运行期
          快照可能比库旧）⇒ 一行可读的「（引用不存在的事件池 …）」，**不抛 500**。

        前端 ``script-board.js`` 只读 ``name`` / ``weight``（``entry.name || entry.room``），
        故事件池那一行照常印成「池名（权重 w）」；新增键只增不改名。
        """
        rows: list[dict[str, Any]] = []
        for entry in room.pool or ():
            if entry.source is QuestionSource.ROOM:
                assert entry.room is not None, "加载器保证 room 源写了 room"
                revealed = self._room(library, entry.room, run=run)
                rows.append(
                    {
                        "room": entry.room,
                        "weight": entry.weight,
                        "kind": revealed["kind"],
                        "name": revealed["name"],
                    }
                )
            elif entry.source is QuestionSource.BATTLE_POOL:
                for room_id in entry.battle_rooms:
                    battle_room = self._room(library, room_id, run=run)
                    rows.append(
                        {
                            "room": room_id,
                            "weight": entry.weight,
                            "kind": battle_room["kind"],
                            "name": battle_room["name"],
                        }
                    )
            elif entry.source is QuestionSource.EVENT_POOL:
                pool = next(
                    (
                        item
                        for item in library.event_pools
                        if item.id == entry.event_pool
                    ),
                    None,
                )
                rows.append(
                    {
                        "room": None,
                        "weight": entry.weight,
                        "kind": "event_pool",
                        "name": (
                            f"（引用不存在的事件池 {entry.event_pool}）"
                            if pool is None
                            else pool.name
                        ),
                        "event_pool": entry.event_pool,
                        "event_ids": [] if pool is None else [*pool.events],
                    }
                )
            else:  # pragma: no cover - QuestionSource 是封闭枚举，手拼绕不过 pydantic 校验
                raise ValueError(f"问号池条目有未知的 source：{entry.source!r}")
        return rows

    def _battle(self, library: ScriptLibrary, room: Room) -> dict[str, Any]:
        battle = room.battle
        assert battle is not None
        seats = [
            {
                "template": seat.template,
                "protected": seat.protected,
                "boss": seat.boss,
            }
            for seat in battle.allies
        ]
        if isinstance(battle.enemies, EnemyDraw):
            draw = battle.enemies.draw
            enemies: dict[str, Any] = {
                "kind": "draw",
                "band": draw.band,
                "count": list(draw.count),
            }
            templates = [item for item in library.templates if item.band == draw.band]
        else:
            enemies = {
                "kind": "fixed",
                "seats": [
                    {
                        "template": seat.template,
                        "protected": seat.protected,
                        "boss": seat.boss,
                    }
                    for seat in battle.enemies
                ],
            }
            wanted = [
                seat.template for seat in battle.enemies if seat.template is not None
            ]
            templates = [
                next(item for item in library.templates if item.id == template_id)
                for template_id in wanted
            ]
        return {
            "allies": seats,
            "enemies": enemies,
            "victory": battle.victory.model_dump(mode="json"),
            "global_skills": [
                reference.model_dump(mode="json") for reference in battle.global_skills
            ],
            "extra_reward": battle.extra_reward.model_dump(mode="json"),
            "templates": [
                {
                    "id": template.id,
                    "name": template.name,
                    "band": template.band,
                    "hp": template.hp,
                    "hp_max": template.hp_max,
                    "initial_skills": list(template.initial_skills),
                    "reward": template.reward.model_dump(mode="json"),
                }
                for template in templates
            ],
        }

    @staticmethod
    def _event(event: Event, *, run: RunState) -> dict[str, Any]:
        """事件的只读投影：每个选项带条件、**服务端算好的**灰显与原因（票 14）。

        ``disabled_reason`` 与结算校验同一个函数产出（``requirement_unmet_reason``），
        前端只印这个串——原因文案只有一份，界面与服务端不会各判一套。
        """
        options: list[dict[str, Any]] = []
        for option in event.options:
            unmet = requirement_unmet_reason(option.requires, run)
            options.append(
                {
                    "text": option.text,
                    "requires": _dump_requirement(option.requires),
                    "disabled": unmet is not None,
                    "disabled_reason": unmet or "",
                    "effects": [
                        effect.model_dump(mode="json") for effect in option.effects
                    ],
                }
            )
        return {
            "id": event.id,
            "name": event.name,
            "text": event.text,
            "options": options,
        }

    # ======================================================================
    # 端点
    # ======================================================================

    # -- 开局页（票 04 §6） -------------------------------------------------

    def roster(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /api/script-roster``：剧本清单 + 每份的 3 名初始角色候选（**不落盘**）。

        "抽 3 候选"是**作者编排的数据**（``Script.roster`` 恰好 3 名、库校验器钉死，票 14）：
        这就是 ``script.roster`` 子流在本轮的全部输入，故本端点不消耗随机数、也不写档——
        3 选 1 期间关页面 = 没建过（票 04 §2 的时机 1）。
        """
        library = self.library()
        scripts = [
            {
                "id": script.id,
                "name": script.name,
                "version": script.version,
                "roster_candidates": list(script.roster),
            }
            for script in library.scripts
        ]
        script_id = body.get("script_id")
        selected: dict[str, Any] | None = None
        if script_id is not None:
            script = self._script(library, script_id)
            selected = next(item for item in scripts if item["id"] == script.id)
        return {
            "script_id": None if selected is None else selected["id"],
            "roster_candidates": [] if selected is None else selected["roster_candidates"],
            "scripts": scripts,
        }

    def create_run(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /api/script-runs``：建档（写 S₀）——第一次可续的点（票 04 §2 时机 1）。

        已有存档时**必须**带当前 ``expected_revision``：这就是「新剧本撞旧档」的确认
        （前端三选一里的「覆盖新开」，票 04 §6）；不带 ⇒ 409 + 当前 revision 与摘要。
        """
        with self._lock:
            library = self.library()
            script_id = body.get("script_id")
            chosen_hero = body.get("chosen_hero")
            if not isinstance(chosen_hero, str) or not chosen_hero:
                raise ValueError(f"chosen_hero 必须是非空武将 id：{chosen_hero!r}")
            script = self._script(library, script_id)
            if chosen_hero not in script.roster:
                raise ValueError(
                    f"{chosen_hero!r} 不在剧本 {script.id!r} 的初始角色候选里"
                    f"（{[*script.roster]}）：3 选 1 只能选抽出来的那几名"
                )
            seed = body.get("seed", None)
            if seed is None:
                seed = new_seed()
            if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
                raise ValueError(f"seed 必须是 [0, 2**64) 的整数：{seed!r}")

            view = self.save_view()
            if view.status is SaveStatus.BROKEN:
                self._refuse_unusable(view)
            previous = view.save
            if previous is not None:
                # 「新剧本撞旧档」：**缺 expected_revision 也当冲突**（不是 400）——操作层
                # 的含义是"已经有一轮了，确认要不要覆盖"（票 04 §6 的三选一），409 的体
                # 正好给出当前 revision 与摘要，前端据此弹确认框。
                expected = _optional_revision(body)
                if expected is None or expected != previous.run.revision:
                    raise SaveConflict(self._conflict_payload())

            run = RunState(
                run_id=f"{seed}-{self._next_index(previous, seed)}",
                revision=0,
                seed=seed,
                script_id=script.id,
                script_version=script.version,
                script_digest=script_digest(script),
                roster_candidates=tuple(script.roster),
                chosen_hero=chosen_hero,
                backpack=Backpack(slots=(None,) * 24),
                # M8 票 05 / 13：新局建一个兵（spec §7 的初始值）。旧档（v2 之前）读不进来，
                # 走票 08 的版本拒绝路径，故这里不需要迁移分支。
                troop=Troop(),
            )
            candidate = ScriptSave(
                script_mode_version=SCRIPT_MODE_VERSION,
                saved_at=_now(),
                run=run,
                script_snapshot=library,
                value_table=self.value_table(),
            )
            # 新一轮的 revision 从 **0** 起（不是上一轮 +1）：run_id 变了，它是另一轮。
            self._write_save(candidate)
            self._kill_all_battles()
            return self._board(self.save_view())

    @staticmethod
    def _next_index(previous: ScriptSave | None, seed: int) -> int:
        """``run_id`` 的 ``<n>``：同一 seed 的建档序号（落盘前查重，票 04 §1）。"""
        if previous is None or previous.run.seed != seed:
            return 1
        _, _, tail = previous.run.run_id.rpartition("-")
        return (int(tail) if tail.isdigit() else 0) + 1

    # -- 继续 / 棋盘 ---------------------------------------------------------

    def resume(self, run_id: str) -> dict[str, Any]:
        """``POST …/resume``：读档 + 回棋盘；顺带作废该 run 未结算的战斗会话（票 04 §4）。"""
        with self._lock:
            view, save = self._require_run(run_id)
            self._kill_battle(run_id)
            return self._board(view)

    def view(self, run_id: str) -> dict[str, Any]:
        """``GET …/<run_id>``：棋盘视图（只读；不动会话）。"""
        with self._lock:
            view, _ = self._require_run(run_id)
            return self._board(view)

    # -- 进入节点（S_enter） --------------------------------------------------

    def enter(self, run_id: str, node_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST …/nodes/<node_id>``：写 S_enter；战斗房起会话并回 ``session_id``。

        同一节点再进一次（``pending.node_id`` 就是它）⇒ **不重抽**，直接把冻结的 ``spec``
        交回（票 04 §3.2），并换一个新的战斗会话（旧的按 run 作废）。
        """
        with self._lock:
            _, save = self._require_run(run_id)
            self._checked_revision(save, body)
            run = save.run
            script = next(
                item for item in save.script_snapshot.scripts if item.id == run.script_id
            )
            key = progress_key(layer_of(script, run.layer_index).id, node_id)
            if run.pending is not None and run.pending.node_id == key:
                updated = run  # 同一节点：不重抽、不写档（票 04 §3.2）
            else:
                updated = enter_node(
                    run=run,
                    library=save.script_snapshot,
                    node_id=node_id,
                    value_table=save.value_table,
                )
            candidate = save.model_copy(update={"run": updated, "saved_at": _now()})
            staged = stage_save(save, candidate)
            if staged is not None:
                try:
                    self._write_save(staged)
                except OSError as error:  # 写失败 ⇒ 400 且不起会话（票 04 §3.2）
                    raise ValueError(f"写 S_enter 失败，未起会话：{error}") from error
            final = self.save_view()
            self._kill_battle(run_id)
            spec = self._battle_spec(final.save.run)
            session_id = (
                None if spec is None else self._start_battle(final.save.run, spec)
            )
            return self._board(final, session_id=session_id)

    # -- 结算（S_done / 删档） -------------------------------------------------

    def settle(self, run_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST …/settle``：结算 ``pending``（票 04 §3.4–§3.6）。

        **胜负由服务端判**：战斗房的 ``won`` 从该会话的记录流 ``game_end`` 与
        :func:`sgs.engine.solve_pve_outcome` 读，body 里的 ``won`` 一概不看（不接受客户端自报）。
        结算结果 ``run is None`` ⇒ 通关 / 失败 ⇒ 删主档 + ``.bak``（票 04 §6）。
        """
        with self._lock:
            _, save = self._require_run(run_id)
            self._checked_revision(save, body)
            run = save.run
            order, session = self._settle_order(run, body)
            result = settle_node(
                run=run,
                library=save.script_snapshot,
                value_table=save.value_table,
                order=order,
            )
            if session is not None:
                # 打完的这一场照常是一份录像（票 04 §4.3 只豁免**被放弃**的战斗）。
                # 客户端的最后一拍轮询通常已经写过；这里补一次幂等落盘（``_SAVED`` 去重）。
                # 会话表的读改在注册表的请求锁里（settle-opening-race 票 01）：这一拍可能与
                # 牌桌的最后一次轮询同时在跑，``_finished_order`` / ``sessions`` 都是共享表。
                with self._sessions.request_scope():
                    self._sessions.save_if_finished(session)
            self._kill_battle(run_id)
            events = [event.model_dump(mode="json") for event in result.events]
            if result.run is None:
                self._delete_files()
                return {
                    "run_id": run_id,
                    "outcome": result.outcome,
                    "events": events,
                    "save": self.save_payload(),
                    "board": None,
                }
            candidate = save.model_copy(
                update={"run": result.run, "saved_at": _now()}
            )
            staged = stage_save(save, candidate)
            if staged is not None:
                self._write_save(staged)
            view = self.save_view()
            # 事件内战斗（M8 票 12 的中间态）：这一拍把 ``pending`` 推进成一场战斗
            # （``kind == "battle"`` + 续跑点，节点没结算）——与进战斗节点同一条
            # :meth:`_start_battle`，网页层据此直接进牌桌，不新起并行的状态机。
            spec = self._battle_spec(result.run)
            session_id = None if spec is None else self._start_battle(result.run, spec)
            return {
                "run_id": run_id,
                "outcome": result.outcome,
                "events": events,
                "save": self._view_payload(view),
                "board": self._board(view, session_id=session_id),
            }

    def _settle_order(
        self, run: RunState, body: Mapping[str, Any]
    ) -> tuple[SettleOrder, Session | None]:
        """把 body + 服务端事实拼成 :class:`SettleOrder`（形状由房间类型决定，票 17）。

        第二个返回值 = 这一场要结算的战斗会话（非战斗节点是 ``None``）：调用方据此在结算
        之后把这一局的录像落盘、再作废句柄。

        ``abandon``（M8 票 36）原样透传：它归**转化台**一条路，而"只有转化台认它、别的 spec
        收到就判红"是引擎的判据（``script.settle.abandon_unsupported``），网页层不复写一份。
        """
        abandon = body.get("abandon") is True
        spec = self._battle_spec(run)
        if spec is None:
            if body.get("session_id") is not None:
                raise ValueError("非战斗节点不接受 session_id：这一问没有会话")
            return SettleOrder(
                picks=_id_list(body, "picks"),
                option=body.get("option"),
                purchases=_purchases(body),
                abandon=abandon,
            ), None
        if body.get("purchases") or body.get("option") is not None:
            raise ValueError("战斗节点只接受 picks：purchases / option 属于别的房间类型")
        session_id = body.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("战斗节点必须带 session_id（结算从该会话的记录流判胜负）")
        tracked = self._battles.get(run.run_id)
        if tracked != session_id:
            raise script_not_found(f"没有这个战斗会话：{session_id}")
        session = self._sessions.get(session_id)
        won = self._battle_won(session)
        # 兵阵亡接线（spec §7 / Q27）：按记录流判兵座，填 ``troop_seat_alive``——不填 = 不扣兵。
        # 与 ``won`` 同源（这一局的记录流），不接受客户端自报。
        troop_seat = self._troop_seat(spec, run)
        # 战败不发奖励（``settle._settle_defeat`` 的 ``script.settle.picks_on_defeat``）：胜负是
        # 服务端从记录流判的，而界面在**开打前**就把 k 选 1 的候选铺出来了（它不可能知道胜负），
        # 于是败局这一拍把客户端带来的 picks 归空——引擎那条"战败不许带 picks"的判据仍只由引擎
        # 拥有，网页层不复制它，也不让一次败局结算因为界面先铺了候选就 400 卡死。
        return (
            SettleOrder(
                won=won,
                picks=_id_list(body, "picks") if won else (),
                troop_seat_alive=(
                    None
                    if troop_seat is None
                    else self._troop_seat_alive(session, troop_seat)
                ),
                abandon=abandon,
            ),
            session,
        )

    def _battle_won(self, session: Session) -> bool:
        """这一场赢没赢：``game_end`` 的侧别 + ``solve_pve_outcome`` 重算，两处必须一致。"""
        if not session.finished:
            raise ValueError("战斗还没到终局：结算发生在该局结束之后（票 04 §3.4）")
        end = next(
            (
                record
                for record in reversed(session.records())
                if getattr(record, "kind", None) == "game_end"
            ),
            None,
        )
        if end is None:  # pragma: no cover - finished 必有 game_end
            raise ValueError("记录流里没有 game_end：这一局没有可判的胜负")
        config = session.rule_config.pve
        if config is None:  # pragma: no cover - 剧本会话恒为 PvE
            raise ValueError("这个会话不是 PvE 局：判不出剧本的胜负")
        alive = frozenset(
            player.seat for player in session.engine.state.players if player.alive
        )
        expected = solve_pve_outcome(
            config=config, alive=alive, round_no=session.engine.state.round
        )
        if expected is None:
            raise ValueError("终局了却算不出这一场的胜负：配置与终局事实对不上")
        if end.side is not None and end.side != expected.side:
            raise ValueError(
                f"记录流的胜负（{end.side}）与重算的胜负（{expected.side}）不一致"
            )
        return expected.side == "ally"

    # -- 商店单件购买（剧本商店票 01） -----------------------------------------

    def purchase(self, run_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """``POST …/purchase``：商店里**单件即时购买**（用户 2026-12-03「点一下立刻买」）。

        与 :meth:`settle` 的差别只有收尾：这里**不完成节点**——只写铜钱 / 背包 / 遗物，
        ``pending`` 原样保留，玩家可以接着挑下一件；「收摊离开」才走 settle（空的
        ``purchases``）完成节点。

        一次一件（用户 2026-12-03：「只能单个购买，不要批量购买」）：body 只有 ``item``。
        客户端必须逐件串行发（每件的回包带新 ``revision``，下一件用新值）——并发同 revision
        的两件，后到的那条按既有乐观锁判 409，不重试、不双扣。
        """
        item = body.get("item")
        if not isinstance(item, str) or not item:
            raise ValueError(f"item 必须是非空技能 / 遗物 id：{body.get('item')!r}")
        with self._lock:
            _, save = self._require_run(run_id)
            self._checked_revision(save, body)
            result = buy_shop_item(
                run=save.run,
                value_table=save.value_table,
                item=item,
            )
            candidate = save.model_copy(
                update={"run": result.run, "saved_at": _now()}
            )
            staged = stage_save(save, candidate)
            if staged is not None:
                self._write_save(staged)
            view = self.save_view()
            return {
                "run_id": run_id,
                "item": item,
                "events": [
                    event.model_dump(mode="json") for event in result.events
                ],
                "save": self._view_payload(view),
                "board": self._board(view),
            }

    # -- 背包（立即写、幂等） ---------------------------------------------------

    def backpack(self, run_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """``PUT …/backpack``：交换 / 移动 / 丢弃，**立即写**；同内容 ⇒ 不写、不 +1。

        只在节点之间可编辑（战斗中与事件 / 商店流程内不可编辑，票 22）：``pending`` 非空即拒。
        """
        with self._lock:
            _, save = self._require_run(run_id)
            self._checked_revision(save, body)
            run = save.run
            if run.pending is not None:
                raise ValueError(
                    f"节点 {run.pending.node_id} 内不可编辑背包："
                    "背包只在节点之间可编辑（票 22）"
                )
            slots = body.get("slots")
            if isinstance(slots, str) or not isinstance(slots, Sequence):
                raise ValueError(f"slots 必须是 24 格的数组：{slots!r}")
            _unique_or_refuse(slots, label="背包")
            equipped = _int_list(body, "equipped_slots")
            backpack = Backpack(
                slots=tuple(slots),
                equipped_slots=(
                    run.backpack.equipped_slots if equipped is None else equipped
                ),
            )
            candidate = save.model_copy(
                update={
                    "run": run.model_copy(update={"backpack": backpack}),
                    "saved_at": _now(),
                }
            )
            staged = stage_save(save, candidate)
            if staged is not None:
                self._write_save(staged)
            return self._board(self.save_view())

    # -- 放弃 / 暂停 -----------------------------------------------------------

    def suspend(self, run_id: str) -> dict[str, Any]:
        """``POST …/suspend``：棋盘上 = 空操作；战斗中 = 作废会话（**都不写档**）。

        前端每次离桌都调一次，于是「离桌」只有一条路径（票 04 §2 / Q3=A）。
        """
        with self._lock:
            _, save = self._require_run(run_id)
            suspended = self._kill_battle(run_id)
            return {"suspended": suspended, "save": self.save_payload()}

    def discard(self, *, expected_revision: int | None) -> dict[str, Any]:
        """``DELETE /api/script-save``：放弃存档 = 删两份 + 解锁价值表（票 04 §6）。

        坏档**也允许放弃**（版本不认识时仍要能脱身，票 04 §5）；此时没有 revision 可对，
        故只在 ``ok`` 一态校验 ``expected_revision``。
        """
        with self._lock:
            view = self.save_view()
            if view.status is SaveStatus.MISSING:
                raise script_not_found("没有剧本存档")
            if view.status is SaveStatus.OK and view.save is not None:
                if expected_revision is None:
                    raise ValueError("放弃存档必须带 expected_revision（票 04 §7）")
                self._require_revision(view.save, expected_revision)
            self._kill_all_battles()
            self._delete_files()
            return {"save": self.save_payload()}

    def restore(self) -> dict[str, Any]:
        """``POST /api/script-save/restore``：用 ``.bak`` 的原字节写回主档（**不改 revision**）。

        只在坏档态可用（票 04 §5 的「从我上一份恢复」）；主档可用时 409——恢复一个没坏的
        存档等于静默丢弃它。
        """
        with self._lock:
            view = self.save_view()
            if view.status is SaveStatus.OK:
                raise SaveConflict(
                self._conflict_payload(reason="主档可用，不需要从备份恢复")
            )
            if view.status is SaveStatus.MISSING or not view.bak_available:
                raise ScriptHttpError(
                    400,
                    {
                        **self._view_payload(view),
                        "error": "备份不可用：只能放弃存档（票 04 §5）",
                    },
                )
            data = self._read_bytes(self.backup_path)
            assert data is not None, "bak_available ⇒ 备份文件在"
            self._restore_bytes(data)
            fresh = self.save_view()
            return {
                "save": self._view_payload(fresh),
                "revision": None if fresh.save is None else fresh.save.run.revision,
            }

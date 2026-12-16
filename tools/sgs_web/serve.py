"""SGS 接入层的 HTTP 门面（ADR-012 / 地图 D2、D7、D15、D16）。

标准库 ``http.server``：**不引任何依赖**。传输取**轮询**而不是 WebSocket——
记录流本来就带单调 ``seq``，"按序号取增量"天然成立，而单机单人类场景下延迟可忽略。

路由（``/api/`` 前缀之外是静态资源：``/art/`` 读立绘根——``pic/portraits/``，
``SGS_ART_DIR`` 可覆盖——**缺文件 404，不回落** ``index.html``；其余从包内 ``static/`` 读）：

===============  ==================================  ==================================
方法              路径                                 作用
===============  ==================================  ==================================
``POST``         ``/api/sessions``                   建局（可带 API-only 的 ``heroes`` 阵容）；返回首个挂起与快照
``POST``         ``/api/doudizhu/draft``             斗地主候选拍：抽身份 + 5 候选 + 2 个 AI 将 + 种子（**不建局**）
``GET``          ``/api/sessions/<id>?after=&logs=`` 取增量；**顺带判定超时**
``POST``         ``/api/sessions/<id>/answer``       提交应答；推进到下一个挂起或终局
``POST``         ``/api/sessions/<id>/preview``      预发动清单一步的**只读**预览（票 11）
``GET``          ``/api/heroes``                     开局页将池（启用并集、按真名分组的版本）
``GET``          ``/api/skill-catalog``              编辑器技能目录（225 武将技能 + 4 NPC，票 01；
                                                    另附遗物 / 副本全局技能显示名，M8 票 13）
``GET``          ``/api/hero-catalog``               编辑器武将目录（122 名，跨全部武将表、**不看** enabled）
``GET``          ``/api/portraits``                  武将立绘索引：显示名称 → 立绘相对路径 + 作者
``GET``          ``/api/hero-presets``               将池存档（5 个常驻槽位 + 活动槽位）
``POST``         ``/api/hero-presets``               保存某个槽位并置为活动（覆盖该槽位）
``GET``          ``/api/hero-crops``                 立绘特写表（键 = 显示名称 → zoom/x/y）
``PUT``          ``/api/hero-crops``                 整表覆盖保存立绘特写（换端口 / 重启不丢）
``GET``          ``/api/prompts``                    游戏内文案覆盖层（键 = 模板键 → ask/steps）
``POST``         ``/api/prompts``                    整表覆盖保存文案覆盖层（换端口 / 重启不丢）
``GET``          ``/api/skill-texts``                技能 / 术语文案覆盖层（skills / terms）
``POST``         ``/api/skill-texts``                整表覆盖保存技能文案覆盖层（换端口 / 重启不丢）
``GET``          ``/api/decks``                      开局页牌堆档位列表（内容包 decks 的键 + 文案）
``GET``          ``/api/runs``                       录像列表
``GET``          ``/api/runs/<name>``                某局录像（meta + 记录流）
``GET``          ``/api/script-save``                剧本存档三态摘要（M7 票 19）
``POST``         ``/api/script-save/restore``        从 ``.bak`` 恢复主档（坏档修复）
``DELETE``       ``/api/script-save``                放弃存档（删两份 + 解锁价值表）
``GET``          ``/api/script-values[?slot=k]``     技能价值表编辑面：槽摘要 + 生效表 + 价 / 权重
``POST``         ``/api/script-values/preset``       保存全量生效表的差异并把该槽置为 active
``POST``         ``/api/script-roster``              剧本清单 + 各自的 3 名初始角色候选
``POST``         ``/api/script-runs``                建档 S₀（撞旧档要带 ``expected_revision``）
``POST``         ``/api/script-runs/<id>/resume``    继续：读档回棋盘
``GET``          ``/api/script-runs/<id>``           棋盘视图（节点 / 连线 / 可到达集）
``POST``         ``/api/script-runs/<id>/nodes/<n>`` 进入节点（写 S_enter；战斗回 ``session_id``）
``POST``         ``/api/script-runs/<id>/settle``    结算（写 S_done 或删档；胜负由服务端判）
``POST``         ``/api/script-runs/<id>/purchase``  商店单件即时购买（写 S_enter 的中间态，节点仍 pending）
``PUT``          ``/api/script-runs/<id>/backpack``  背包交换 / 移动 / 丢弃（立即写）
``POST``         ``/api/script-runs/<id>/suspend``   离开牌桌（作废战斗会话，不写档）
===============  ==================================  ==================================

``POST /api/sessions`` 另收一个**可选**的 ``heroes``（座位序的武将 id 数组，长度 = 座位数）：
显式阵容优先于随机发放，用于把种子型 tape 与默认将池解耦。它是 **API-only** 字段
（tape-lineup 票 01）——开局页不下发、不进本地将池存档；缺席时行为与引入它之前逐字节相同。

**3 人斗地主两拍**（doudizhu 票 09 / spec §3.2）：`POST /api/doudizhu/draft` 是候选拍——
只抽身份（地主席位）+ 5 个候选 + 2 个 AI 将并把种子一起返回，**不建局**；玩家 5 选 1 之后
`POST /api/sessions`（`player_count=3` + `chosen_hero` + 候选拍的 `seed`）是提交拍，服务端
用同一粒种子重抽同一份签并建 `PveConfig(variant="doudizhu", ...)`。`my_hero` / `banned_heroes`
只在候选拍被消化；提交给 `create_session` 的只有 `rule_config` + 公共参数（`pve.seats` 非空
时那两格会被拒收）。候选名单不落 header / 记录流，最终 3 将 + 身份进 `rule_config`。

剧本模式那一段的语义、两次 rename 与「同一 ``runs/`` 只许一个 ``serve.py``」的进程级前提
都住 :mod:`sgs_web.script_runs`。**所有写端点带 ``expected_revision``**（不匹配 ⇒ 409，body
带当前 ``revision`` 与摘要）；剧本模式的三种错误语义见 :class:`sgs_web.script_runs.ScriptHttpError`。

**剧本编辑器（M7 票 24）**的库端点与上面同一套 400 / 404 / 409（写端点一律带
``expected_revision``）：

- ``GET|PUT /api/script-library``：整库 + ``revision`` + 校验面板 / 整库写回（允许语义坏）；
- ``POST /api/script-library/{validate,import-builtin}``：候选库错误清单 / 导入只读内置库；
- ``<表>`` ∈ ``scripts`` / ``rooms`` / ``templates`` / ``skill_pools`` / ``events`` /
  ``event_pools`` / ``global_skills``：``[/<id>[/{clone,rename,references}]]`` 的 CRUD、
  另存为副本、改名保引用、**删之前看引用点**（D30 的确认框）；
- ``scripts/<s>/layers[/<l>[/nodes/<n>|/edges/<from>/<to>]]``：大节 / 节点 / 边（含解除连线）；
- ``rooms/<r>/battle[/{allies,enemies}[/<index>]]``：战斗与两侧座位（房间的**归属**物）。

它的数据面住 :mod:`sgs_web.script_library`（同一个用户库文件、D30 删除规则、校验面板与加载器
**同一个函数**）。``revision`` 是 :func:`sgs.data.library_digest`（库文件里没有、也不能有
``revision`` 字段——根是 ``extra="forbid"`` 而票面要求"一个文件装整个库"）。

**一次请求最多推进到下一个暂停点或终局**（D16，由 :meth:`Session.drive` 保证）。
票 19 起"五谷的每名目标取牌之后"也是一个暂停点（逐目标可见）：:meth:`Session.submit_answer`
的返回值说明"这一趟已经交出了一个中间视图"，故 :meth:`GameRegistry.advance_clock` 在同一趟
响应里不再补推一步——一次响应最多一个暂停点，这是**同一调用栈上的事实**，不落在会话上。
**过期应答 409、结构非法 400、未知会话 404，三种都不写记录、不改状态**（D15）。
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qs, unquote, urlparse

if __package__ in (None, ""):  # pragma: no cover - 直接 `python tools/sgs_web/serve.py` 时
    # 脚本直跑：把 ``tools/`` 放进 ``sys.path``，让 ``sgs_web`` 成为一个可导入的顶层包。
    # （相对导入在"脚本直跑"下不成立——那时连父包都没有。）
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sgs_web import REPO_ROOT, ensure_engine_importable

ensure_engine_importable()

from sgs.data import (  # noqa: E402
    DataLoadError,
    Identity,
    Mode,
    PveConfig,
    PveSeat,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    SkillGrant,
    enabled_hero_ids,
    hero_by_id,
    hero_skill_names,
    load_content_pack,
    load_hero_tables,
)
from sgs.engine import IllegalActionError, RandomSource, new_seed  # noqa: E402
from sgs.script import ScriptError  # noqa: E402
from sgs.skills import CATALOG  # noqa: E402
from sgs_web.descriptions import (  # noqa: E402
    display_skill_description,
    display_skill_levels,
    term_segments,
)
from sgs_web.hero_catalog import hero_catalog_rows  # noqa: E402
from sgs_web.narrative import NarrativeCursor  # noqa: E402
from sgs_web.skill_text import (  # noqa: E402
    SKILL_TEXT_OVERLAY_FILENAME,
    copy_skill_text_overlay,
    load_skill_text_overlay,
    save_skill_text_overlay,
)
from sgs_web.portraits import (  # noqa: E402
    image_mime,
    portrait_index,
    resolve_portrait,
)
from sgs_web.voice_index import audio_mime, voice_index  # noqa: E402
from sgs_web.projection import (  # noqa: E402
    build_skills,
    card_events_after,
    concealed_by_later_reveal,
    concealed_guohuo_cards,
    damage_events_after,
    damage_prevented_events_after,
    decorate_records_card_tags,
    decorate_records_captions,
    decorate_records_designations,
    decorate_records_holds,
    decorate_records_swap_faces,
    issued_manifest,
    live_tag_deltas_after,
    life_loss_events_after,
    notices_after,
    pending_payload,
    processing_entry_faces,
    session_harvest_state,
    skill_events_after,
    snapshot_processing_captions,
    visible_record,
    visible_snapshot,
    window_has_processing_legs,
)
from sgs_web.replay import list_runs, load_run, save_run  # noqa: E402
from sgs_web.script_library import LIBRARY_TABLES, ScriptLibraryStore  # noqa: E402
from sgs_web.script_runs import (  # noqa: E402
    SaveConflict,
    ScriptHttpError,
    ScriptRuns,
)
from sgs_web.skill_catalog import (  # noqa: E402
    skill_catalog,
    skill_catalog_payload,
)
from sgs_web.session import (  # noqa: E402
    DEFAULT_TIMEOUT_SECONDS,
    RecordWindow,
    Session,
    StaleAnswer,
    create_session,
    parse_ask_policy,
)
from sgs_web.timeout import fallback_action  # noqa: E402

__all__ = [
    "HERO_POOL_SLOTS",
    "GameRegistry",
    "deck_catalog",
    "hero_catalog",
    "load_hero_crops",
    "load_hero_presets",
    "load_prompts_overlay",
    "load_skill_text_overlay",
    "make_server",
    "main",
    "save_hero_crops",
    "save_hero_presets",
    "save_prompts_overlay",
    "save_skill_text_overlay",
]

STATIC_ROOT = Path(__file__).resolve().parent / "static"
DEFAULT_PORT = 8100
DEFAULT_RUNS_DIR = REPO_ROOT / "runs"

HERO_POOL_SLOTS: Final = 5
"""将池存档的槽位个数（M6 票 13 / spec D6）：常驻 5 个，选中即编辑、保存覆盖当前槽位。"""

HERO_PRESETS_FILENAME: Final = "hero-presets.json"
DEFAULT_HERO_PRESETS_PATH: Final = DEFAULT_RUNS_DIR / HERO_PRESETS_FILENAME
"""将池存档的落点：与 serve 的录像 / pid / log 同处（``runs/``，gitignored，spec D6）。

文件是**服务端本地状态**，不进记录流、不进录像侧车——它只是"上次保存的将池"。
"""

DEFAULT_STATE_DIR: Final = REPO_ROOT / "state"
"""服务端**跨进程**的本地状态目录（用户 2026-12-04 第 3 条；gitignored）。

与 ``runs/`` 分开是刻意的：验收窗口会把 ``runs/`` 清空 / 换个 ``--runs-dir`` 重开，
而这里存的是"用户调好的东西"，**换端口 / 重启 / 清录像都不能丢**（本窗口踩过的那次）。
"""

HERO_CROPS_FILENAME: Final = "hero-crops.json"
DEFAULT_HERO_CROPS_PATH: Final = DEFAULT_STATE_DIR / HERO_CROPS_FILENAME
"""立绘特写调参的落点（键 = 显示名称，值 = ``{zoom, x, y}``）。

**唯一真源搬到服务端**：浏览器 ``localStorage`` 按 ``scheme://host:port`` 分区，而验收
窗口每次都换端口 ⇒ 调好的取景"换个窗口就没了"（用户报的正是这个）。本地表降级为
离线兜底：服务端读不到时仍按本地画，写成功一次就补回去。
"""

HERO_CROPS_MAX_ENTRIES: Final = 4096
"""一张表的条目上限：防一份失控的文件（每个条目只有三个数，正常玩家人数远到不了）。"""

PROMPTS_OVERLAY_FILENAME: Final = "prompts-overlay.json"
DEFAULT_PROMPTS_OVERLAY_PATH: Final = DEFAULT_STATE_DIR / PROMPTS_OVERLAY_FILENAME
"""游戏内文案覆盖层的**服务端**落点（bug-batch 票 14 / 用户 R15）。

与 ``hero-crops.json`` 同目录（``state/``，gitignored）、同一条理由：浏览器
``localStorage`` 按 ``scheme://host:port`` 分区，验收窗口每次都换端口 ⇒ 改过的文案
"换个窗口就没了"（用户报障的原话）。合并顺序 = 文件层 ``static/prompts.json``
⊕ **本文件** ⊕ ``localStorage['sgs.prompts']``（本地只留临时覆盖）。

形状与 ``static/prompts.json`` 同族：``{键: {ask?: str, steps?: {步骤: {ask?: str,
done?: str}}}}``。键族语义（``<skill_id>`` / ``window:<cause>``）只归前端解析，服务端
原样存取、不解释。
"""

PROMPTS_OVERLAY_MAX_ENTRIES: Final = 4096
"""覆盖层的条目上限（与立绘特写同一条防失控口径；一条文案最多几百字节）。"""


def _clean_prompt_entry(key: str, raw: object) -> dict[str, object] | None:
    """一条文案覆盖的规范化形态；形状不符 ⇒ ``None``（读路径丢这一条，写路径报错）。

    与前端 ``prompts.js:promptParseEntry`` 同一份键族：只认 ``ask``（主提示行）与
    ``steps.<步骤>.{ask, done}``；别的键一律不认（写路径据此 400，不让垃圾悄悄落盘）。
    """
    if not isinstance(raw, Mapping):
        return None
    entry: dict[str, object] = {}
    for name in raw:
        if name not in ("ask", "steps"):
            return None
    if "ask" in raw:
        if not isinstance(raw["ask"], str):
            return None
        entry["ask"] = raw["ask"]
    if "steps" in raw:
        steps_raw = raw["steps"]
        if not isinstance(steps_raw, Mapping):
            return None
        steps: dict[str, dict[str, str]] = {}
        for step, template in steps_raw.items():
            if not isinstance(step, str) or not step or not isinstance(template, Mapping):
                return None
            clean: dict[str, str] = {}
            for field in template:
                if field not in ("ask", "done"):
                    return None
            for field in ("ask", "done"):
                if field in template:
                    if not isinstance(template[field], str):
                        return None
                    clean[field] = template[field]
            if clean:
                steps[step] = clean
        if steps:
            entry["steps"] = steps
    return entry or None


def _copy_prompt_entry(entry: Mapping[str, object]) -> dict[str, object]:
    """一条文案覆盖的**深副本**（调用方改返回值回不到注册表缓存里）。"""
    out: dict[str, object] = {}
    if "ask" in entry:
        out["ask"] = entry["ask"]
    steps = entry.get("steps")
    if isinstance(steps, Mapping):
        out["steps"] = {
            step: dict(template)
            for step, template in steps.items()
            if isinstance(template, Mapping)
        }
    return out


def load_prompts_overlay(
    path: Path = DEFAULT_PROMPTS_OVERLAY_PATH,
) -> dict[str, dict[str, object]]:
    """读服务端文案覆盖层；缺文件 / 坏 JSON / 形状不符 ⇒ **空表**（fail-open）。

    坏一条只丢那一条（用户调好的其它文案不该跟着一份写坏的文件一起回默认）。
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, Mapping):
        return {}
    table: dict[str, dict[str, object]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key:
            continue
        entry = _clean_prompt_entry(key, value)
        if entry is not None:
            table[key] = entry
    return table


def save_prompts_overlay(
    overlay: object,
    path: Path = DEFAULT_PROMPTS_OVERLAY_PATH,
) -> dict[str, dict[str, object]]:
    """整表覆盖式保存（前端「一键保存」的写入口），返回落盘后的表。

    坏报文 ⇒ ``ValueError``（HTTP 层 400）且**一个字节都不写**；写盘先 ``.tmp`` 再
    ``os.replace``（与立绘特写 / 将池 / 录像同一条纪律：进程被杀不留半份）。

    整表替换是**刻意**的：前端 POST 的是"服务端层 ⊕ 本地临时层"合并后的结果，故一次
    保存不会把之前存下的其它键冲掉（``prompts.js:promptMergedOverlay``）。
    """
    if not isinstance(overlay, Mapping):
        raise ValueError(f"文案覆盖层必须是 {{键: {{ask, steps}}}}: {overlay!r}")
    if len(overlay) > PROMPTS_OVERLAY_MAX_ENTRIES:
        raise ValueError(
            f"文案覆盖层最多 {PROMPTS_OVERLAY_MAX_ENTRIES} 条：{len(overlay)}"
        )
    table: dict[str, dict[str, object]] = {}
    for key, value in overlay.items():
        if not isinstance(key, str) or not key:
            raise ValueError(f"文案覆盖层的键必须是非空字符串：{key!r}")
        entry = _clean_prompt_entry(key, value)
        if entry is None:
            raise ValueError(
                f"文案覆盖层「{key}」必须是 {{ask?: 字符串, steps?: {{步骤: {{ask?, done?}}}}"
                f"}}：{value!r}"
            )
        table[key] = entry
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(table, ensure_ascii=False, sort_keys=True, indent=2)
    tmp = target.with_name(f"{target.name}.tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)
    return table

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    # chain-death-voices 票 03：卡牌语音是**用户素材**（`static/voices/*.mp3`）。缺了这一行
    # 浏览器拿到的是 `application/octet-stream`，`<audio>` / `Audio` 仍能放，但类型是错的。
    ".mp3": "audio/mpeg",
    # battle-letter-fx 票 01：战斗字效的三幕音轨（`static/media/*.wav`，用户素材，48kHz/16bit）。
    # 与上面 `.mp3` 同一条理由：缺了它浏览器拿到的是 octet-stream，能放但类型是错的。
    ".wav": "audio/wav",
    # hero-portraits 票 01：立绘本身走 `/art/`（MIME 按**魔数**判，见 `_serve_art`），这张表
    # 补图片类型是"别处迟早要用"的兜底；`.jpeg` 也收，因为用户素材盘的命名不归我们管。
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


_SAVED: set[str] = set()
"""已经落过盘的 ``<录像目录>::<会话 id>``；**只写一次**的幂等键（地图 D14）。

键里带上录像目录，是因为同一进程可以有多个服务实例（测试就同时跑两个），
而会话 id 是每个注册表各自从 ``s1`` 起编号的。
"""


def hero_catalog(overlay: Mapping[str, Any] | None = None) -> list[dict[str, object]]:
    """开局页将池的只读面（M6 票 13）：**启用版本并集**按**真名**分组。

    与发放段**同源**：版本清单来自 ``enabled_hero_ids``（标准 + 界版的启用并集，票 12
    起默认混合池），跨表取武将走 ``hero_by_id``，故"面板上画出来的"与"引擎发得出的"
    不会各抄一份名单而漂开。分组键是数据里的 ``true_name``（**不从显示名剥前缀**：4 名
    只有界版的武将没有可剥的"界"前缀）——同一真名的标准 / 界两版落在同一行，界面因此能
    自解释"同一真名一局只出一个"。

    组的顺序 = 真名在启用池里首次出现的顺序；组内版本顺序 = 数据文件顺序（标准表在前、
    界版包在后）。``versions`` 里带 ``id`` / 显示名 / 版本标记：禁将是**版本粒度**
    （票 12 D5），界面按 ``id`` 划掉一格、按 ``true_name`` 判断这一行还有没有可用版本。

    每个版本另带**只读展示面**（ui-one-screen 票 01 / spec §8 R1）：技能清单（解析后的
    全限定 id、中文显示名、**裁过的**描述）与势力 / 体力，供开局页右栏「我的武将 + 技能
    全文」与技能浮层直接画——它们只进视图载荷，不进记录流与录像。

    **技能条目**（skill-detail-ux 票 02 / spec §2.6、§3）：``id`` / ``name`` /
    ``description``（默认完整描述，叠加覆盖层）+ ``description_segments``（服务端按术语
    切好的段，形状与票 03 共用一份：``[{"kind": "text" | "term", "text": …}]``，术语段另
    带 ``description`` = 叠加后的解释）；可升级技能（``SkillDef.level_max > 1``）多一格
    ``level_max``；覆盖层里有逐级文案时多一格 ``levels``（``{"1": "1级：…"}``，没有或
    为空就不带——向后兼容：既有读法照旧）。``overlay`` = 注册表的技能文案覆盖层
    （:meth:`GameRegistry.skill_text_overlay`）；缺省 ``None`` = 纯基础文案。
    """
    groups: dict[str, list[dict[str, object]]] = {}
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        assert hero is not None  # enabled_hero_ids 只从武将表里挑，找不到就是上游违约
        groups.setdefault(hero.true_name, []).append(
            {
                "id": hero.id,
                "name": hero.name,
                "version": hero.version,
                "kingdom": hero.kingdom.value,
                "hp_max": hero.hp_max,
                # 初始体力（神甘宁 3/6）：``None`` = 满体力，界面拿到的一律是**具体数**。
                "hp": hero.hp if hero.hp is not None else hero.hp_max,
                "skills": [
                    _hero_skill_payload(skill_id, name, overlay)
                    for skill_id, name in hero_skill_names(hero).items()
                ],
            }
        )
    return [
        {"true_name": true_name, "versions": versions}
        for true_name, versions in groups.items()
    ]


def _hero_skill_payload(
    skill_id: str, name: str, overlay: Mapping[str, Any] | None
) -> dict[str, object]:
    """``/api/heroes`` 的一条技能（见 :func:`hero_catalog` 的 docstring）。

    ``description`` 是默认完整描述（覆盖层优先、基础文案裁注记）；``description_segments``
    是它的术语分段（同一份 ``display_skill_description`` 的读法，别再调一次）；可升级技能
    带 ``level_max``，覆盖层有逐级文案时带 ``levels``（没有就不带，保持载荷向后兼容）。
    """
    description = display_skill_description(skill_id, overlay)
    entry: dict[str, object] = {
        "id": skill_id,
        "name": name,
        "description": description,
        "description_segments": term_segments(description, overlay),
    }
    definition = CATALOG.get(skill_id)
    if definition is not None and int(definition.level_max) > 1:
        entry["level_max"] = int(definition.level_max)
    levels = display_skill_levels(skill_id, overlay)
    if levels:
        entry["levels"] = levels
    return entry


def _empty_presets() -> dict[str, Any]:
    """5 个空槽位 + 活动槽位 0（每次新建，避免调用方共享同一份可变列表）。"""
    return {
        "slot_count": HERO_POOL_SLOTS,
        "active": 0,
        "slots": [{"banned_heroes": []} for _ in range(HERO_POOL_SLOTS)],
    }


def _preview_answers(raw: object) -> list[tuple[str, tuple[object, ...]]]:
    """预览请求体里的 ``answers`` → ``[(步名, 值元组)]``（**只**校验形状，非法 ⇒ 400）。

    "步名与顺序对不对"不是这里判的：那是预览自己的判据（它拿着这次下发的清单，按
    ``Step.name`` 逐步比对）。这里只保证载荷是个数组、每项有字符串步名与数组 ``values``
    —— 把 ``{"values": 3}`` 这类形状错当成"空答案"会让预览悄悄回一个错误的步。
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"预览请求的 answers 必须是数组：{raw!r}")
    out: list[tuple[str, tuple[object, ...]]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError(f"预览答案的每一项都必须是对象：{entry!r}")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError(f"预览答案缺步名：{entry!r}")
        values = entry.get("values", [])
        if not isinstance(values, list):
            raise ValueError(f"预览答案的 values 必须是数组：{entry!r}")
        out.append((name, tuple(values)))
    return out


def _pick_slots(raw: object, slot_count: int) -> tuple[int, ...]:
    """选牌预览请求体里的 ``picks`` → 面内下标元组（**只**校验形状，非法 ⇒ 400）。

    两种写法都收（与票 11 预览的座位 ``3`` / ``"seat:3"`` 同一姿态）：座位号式的
    ``"slot:3"`` 文本（`StepPool` 的文本候选同口径）与裸整数。**不**猜"越界的当没选"：
    槽位是这一面的下标，越界 / 重复 / 认不出的写法都按结构非法回落 400（fail-closed，
    静默纠正会让界面把"看不见的面"读成"全都点得动"）。
    """
    if not isinstance(raw, list):
        raise ValueError(f"选牌预览的 picks 必须是数组：{raw!r}")
    slots: list[int] = []
    for entry in raw:
        if isinstance(entry, str) and entry.startswith("slot:"):
            entry = entry[len("slot:") :]
        # 只认整数与 `slot:N` 文本：bool 是 int 的子类、float 会被 int() 悄悄截断，先挡掉。
        if isinstance(entry, bool) or not isinstance(entry, (int, str)):
            raise ValueError(f"选牌预览的 picks 只认面内下标：{entry!r}")
        try:
            index = int(entry)
        except (TypeError, ValueError) as error:
            raise ValueError(f"选牌预览的 picks 只认面内下标：{entry!r}") from error
        if not 0 <= index < slot_count:
            raise ValueError(f"选牌预览的 picks 越界（这一面只有 {slot_count} 槽）：{index}")
        if index in slots:
            raise ValueError(f"选牌预览的 picks 有重复的槽位：{index}")
        slots.append(index)
    return tuple(sorted(slots))


def _value_slot_query(raw: object) -> int | None:
    """``GET /api/script-values?slot=k`` 的槽号：缺省 = ``None``（服务端回 active）。

    非整数 ⇒ ``ValueError``（HTTP 400）；越界由 :func:`sgs_web.script_runs._value_slot`
    在接入层拒（同样 400）。空串按"没给"处理（``parse_qs`` 缺省本来就会丢掉它）。
    """
    if raw is None or raw == "":
        return None
    try:
        return int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError) as error:
        raise ValueError(f"技能价值表槽位必须是整数：{raw!r}") from error


def _known_hero_ids() -> set[str]:
    """可被禁的版本全集 = 启用池（与 :func:`hero_catalog` / 发放段同源）。"""
    return set(enabled_hero_ids())


def _parse_hero_lineup(raw: object, *, player_count: int) -> tuple[str, ...]:
    """建局请求体里的 ``heroes`` → **座位序**的武将 id 元组（只校验形状，非法 ⇒ 400）。

    与禁将（``banned_heroes``）同一条接入层姿态：必须是字符串数组（不是 str）、每项非空、
    长度等于座位数。**只**做这三件形状校验——未知 id / 真名重复由引擎的
    :func:`sgs.data.deal_heroes` fail-closed（同一个 ``ValueError`` 出口），接入层不另抄
    一份"谁跟谁同真名"的数据规则。字段缺席 ⇒ ``()``，与不传逐字节等价。

    显式阵容下 ``banned_heroes`` **不参与**（禁将只作用于随机配将，见 ``deal_heroes``）；
    它与 ``heroes`` + ``my_hero`` 不同——后者是两种互斥的发放入口，引擎会 fail-closed。

    这是 **API-only** 的测试字段（tape-lineup 票 01）：开局页不下发、不进本地将池存档。
    """
    if raw is None:
        return ()
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        raise ValueError(f"显式阵容必须是武将 id 的数组：{raw!r}")
    lineup: list[str] = []
    for hero_id in raw:
        if not isinstance(hero_id, str) or not hero_id:
            raise ValueError(f"显式阵容的武将 id 必须是非空字符串：{hero_id!r}")
        lineup.append(hero_id)
    if len(lineup) != player_count:
        raise ValueError(f"显式阵容的武将数 {len(lineup)} 与座位数 {player_count} 不一致")
    return tuple(lineup)


# ---------------------------------------------------------------------------
# 斗地主入口（doudizhu 票 09 / spec §1.5–1.6、§3.1–3.4）：3 人两拍候选 / 提交
#
# 3 人 = 斗地主模式（开局页人数下拉的 `3（斗地主模式）`；身份局没有 3 人档）。它不新开 Mode，
# 而是 PvE 的 `variant="doudizhu"`（票 04）。建局分两拍：
#
#   ① 候选（`POST /api/doudizhu/draft` → :meth:`GameRegistry.doudizhu_draft`）：抽身份（地主席位）
#      + 5 个候选 + 2 个 AI 将并返回（含种子），**不建局**；`5+1+1` 数量门在这里判。
#   ② 提交（`POST /api/sessions` + `player_count=3` + `chosen_hero` → :meth:`GameRegistry.create`
#      的斗地主分支）：用**同一粒种子 / 同一份输入**重抽同一份签（不信客户端传来的候选名单），
#      校验 `chosen_hero ∈ 5 候选`，再建 `PveConfig(variant="doudizhu", ...)`。
#
# 候选 / 身份全部从本局种子的 `identity` / `hero` 子流派生（spec §3.4；`RandomSource` 唯一随机
# 源），故两拍同种子同输入 ⇒ 同一份签。**候选名单不落 header / 记录流**：`PveConfig.seats`
# 只写最终 3 个座位（玩家选中的 + 两个 AI 将），身份照配置进 header 与 `identity_deal`。
# ---------------------------------------------------------------------------

DOUDIZHU_PLAYER_COUNT: Final = 3
"""3 人 = 斗地主模式（spec §1.6 / Q9）。"""

DOUDIZHU_CANDIDATE_COUNT: Final = 5
"""玩家 5 选 1 的候选数（5 个不同真名）。"""

DOUDIZHU_AI_COUNT: Final = 2
"""两个 AI 席位；从 5 个候选真名**之外**抽 2 个不同真名（Q2 / Q15）。"""

DOUDIZHU_FIVE_ONE_ONE: Final = "数量不足（5+1+1）"
"""`5+1+1` 数量门的固定文案（spec §1.5 / Q18；全角括号逐字照抄）。"""

DOUDIZHU_MODE_SKILLS: Final = ("mode.doudizhu.feiyang", "mode.doudizhu.bahu")
"""地主的两条模式规则技能（doudizhu 票 07）：`kind="global"` 授给地主席位。"""

_JS_SAFE_SEED_LIMIT: Final = 1 << 53
"""JS 安全整数上界（评审修复 1 / spec §3.4）：浏览器 `JSON.parse` / `JSON.stringify` 的数字是
IEEE-754 双精度，`2**53` 及以上的整数经前端往返会被取整。候选拍**现生成**的种子因此落在这个
上界内（调用方给的种子仍按 `[0, 2**64)` 的完整值域收，见 `doudizhu_draw`）。"""


def _doudizhu_seed(raw: object) -> Any:
    """两拍共用的种子：缺省（`None` / 空串）⇒ 候选拍现生成一粒并随响应返回。

    **现生成的种子落在 JS 安全整数区间**（`new_seed()` 的熵掩到 53 位，熵源不变；即
    `< 2**53`）：回包要经浏览器 `JSON.parse` → 提交拍 `JSON.stringify` 往返；超过 `2**53`
    的整数会被双精度取整，两拍就不是同一粒种子（候选重抽对不上 ⇒ `chosen_hero ∉ 候选`）。
    调用方给的种子原样收（`doudizhu_draw` 校验它在 `[0, 2**64)` 内）。
    """
    if raw is None or raw == "":
        return new_seed() & (_JS_SAFE_SEED_LIMIT - 1)
    return raw


def _doudizhu_my_hero(raw: object) -> str | None:
    """点将（`my_hero`）：缺席 / 空串 ⇒ 没点将（点将关）；否则必须是非空字符串。"""
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError(f"点将的武将 id 必须是字符串：{raw!r}")
    return raw


def _doudizhu_banned_heroes(raw: object) -> tuple[str, ...]:
    """禁将集合的形状校验（与 `Session.__init__` 同一条口径：数组、非空字符串、去重）。"""
    if raw is None:
        return ()
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        raise ValueError(f"禁将集合必须是武将 id 的数组：{raw!r}")
    banned: list[str] = []
    for hero_id in raw:
        if not isinstance(hero_id, str) or not hero_id:
            raise ValueError(f"禁将的武将 id 必须是非空字符串：{hero_id!r}")
        if hero_id not in banned:
            banned.append(hero_id)
    return tuple(banned)


def _enabled_true_name_groups() -> dict[str, tuple[str, ...]]:
    """启用池的**真名分组**（真名 → 版本 id，顺序 = `enabled_hero_ids()` 的数据文件序）。

    与 `hero_catalog` / `deal_heroes` 同源（不另建第二份真名表）；顺序确定 ⇒ 抽签可复现。
    """
    groups: dict[str, list[str]] = {}
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        if hero is None:  # pragma: no cover - `enabled_hero_ids` 只从武将表里挑
            continue
        groups.setdefault(hero.true_name, []).append(hero_id)
    return {name: tuple(ids) for name, ids in groups.items()}


def _draw_true_names(
    items: tuple[str, ...], count: int, *, stream: RandomSource
) -> tuple[str, ...]:
    """从 `items` 里**无放回**抽 `count` 个不同真名（与 `deal_heroes` 同一拒绝采样抽法）。"""
    drawn: list[str] = []
    while len(drawn) < count:
        name = items[stream.randbelow(len(items))]
        if name not in drawn:
            drawn.append(name)
    return tuple(drawn)


def _draw_hero_version(
    *,
    groups: Mapping[str, tuple[str, ...]],
    banned: frozenset[str],
    true_name: str,
    stream: RandomSource,
) -> str:
    """一个真名 → 一个**启用且未禁**的版本（版本序 = 数据文件序，确定性）。"""
    versions = tuple(
        hero_id for hero_id in groups[true_name] if hero_id not in banned
    )
    return versions[stream.randbelow(len(versions))]


def doudizhu_draw(
    *, seed: int, my_hero: str | None = None, banned_heroes: Sequence[str] = ()
) -> dict[str, Any]:
    """斗地主的一次抽签：地主席位 + 5 个候选 + 2 个 AI 将（spec §1.5 / §3.2）。

    **唯一的抽签口**：候选拍与提交拍都调它，故"同种子同输入 ⇒ 同一份签"。随机只走本局
    种子的 `identity` / `hero` 两条子流（spec §3.4；`RandomSource` 唯一随机源口径）：

    - 地主席位 = `identity` 子流 `randbelow(3)`（均匀随机、不写死座位）；
    - 真名池 = 启用池里**至少一版未禁**的真名（禁将是版本粒度，同 `deal_heroes`）；
    - 5 候选 = 5 个不同真名、每名一个未禁版本；点将开时被点**版本**固定为第 1 候选、
      其余 4 个从真名池排除被点真名抽（**点将忽略禁将**，被点真名占 7 个名额里的 1 个）；
    - 2 个 AI 将 = 从 5 个候选真名**之外**抽 2 个不同真名（各一版），点将不影响 AI；
    - `5+1+1` 数量门：点将关 ⇒ 真名池 ≥ 7；点将开 ⇒ `|真名池 \\ {被点真名}| ≥ 6`；
      不够即 :data:`DOUDIZHU_FIVE_ONE_ONE`（fail-closed，不放宽禁将也不重复真名）。
    """
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise ValueError(f"种子必须是 [0, 2**64) 的整数：{seed!r}")
    for hero_id in banned_heroes:
        if hero_by_id(hero_id) is None:
            raise ValueError(f"武将表里不存在武将 {hero_id!r}")
    enabled = set(enabled_hero_ids())
    # 点将开时的被点版本 `(版本 id, 真名)`：有它 ⇒ 被点版本占第 1 候选与 7 个名额里的 1 个。
    picked: tuple[str, str] | None = None
    if my_hero is not None:
        hero = hero_by_id(my_hero)
        if hero is None or my_hero not in enabled:
            raise ValueError(
                f"点将的武将 {my_hero!r} 不在启用将池里（点将只能点启用版本；"
                "禁将照旧忽略，但未启用的版本不是这一局的池成员）"
            )
        picked = (my_hero, hero.true_name)
    picked_name = None if picked is None else picked[1]

    groups = _enabled_true_name_groups()
    banned = frozenset(banned_heroes)
    pool = tuple(
        name
        for name, versions in groups.items()
        if any(version not in banned for version in versions)
    )
    others = tuple(name for name in pool if name != picked_name)
    needed = (
        DOUDIZHU_CANDIDATE_COUNT + DOUDIZHU_AI_COUNT - 1
        if picked is not None
        else DOUDIZHU_CANDIDATE_COUNT + DOUDIZHU_AI_COUNT
    )
    available = len(others) if picked is not None else len(pool)
    if available < needed:
        raise ValueError(
            f"真名{DOUDIZHU_FIVE_ONE_ONE}：本局需要 "
            f"{DOUDIZHU_CANDIDATE_COUNT} 个候选真名 + {DOUDIZHU_AI_COUNT} 个 AI 真名"
            f"{'（被点的真名另占 1 个名额）' if picked is not None else ''}，"
            f"当前只够 {available} 个可用真名（池 = 启用将池 − 禁将；点数 "
            f"{'开' if picked is not None else '关'}）"
        )

    landlord = RandomSource(seed).substream("identity").randbelow(DOUDIZHU_PLAYER_COUNT)
    hero_stream = RandomSource(seed).substream("hero")

    candidates: list[str] = []
    candidate_names: list[str] = []
    if picked is not None:
        candidates.append(picked[0])
        candidate_names.append(picked[1])
        for true_name in _draw_true_names(
            others, DOUDIZHU_CANDIDATE_COUNT - 1, stream=hero_stream
        ):
            candidates.append(
                _draw_hero_version(
                    groups=groups,
                    banned=banned,
                    true_name=true_name,
                    stream=hero_stream,
                )
            )
            candidate_names.append(true_name)
    else:
        for true_name in _draw_true_names(
            pool, DOUDIZHU_CANDIDATE_COUNT, stream=hero_stream
        ):
            candidates.append(
                _draw_hero_version(
                    groups=groups,
                    banned=banned,
                    true_name=true_name,
                    stream=hero_stream,
                )
            )
            candidate_names.append(true_name)

    taken = set(candidate_names)
    remaining = tuple(name for name in pool if name not in taken)
    ai_heroes = [
        _draw_hero_version(
            groups=groups, banned=banned, true_name=true_name, stream=hero_stream
        )
        for true_name in _draw_true_names(
            remaining, DOUDIZHU_AI_COUNT, stream=hero_stream
        )
    ]
    identities = tuple(
        Identity.ENEMY if seat == landlord else Identity.ALLY
        for seat in range(DOUDIZHU_PLAYER_COUNT)
    )
    return {
        "seed": seed,
        "landlord_seat": landlord,
        "identities": tuple(identity.value for identity in identities),
        "candidates": tuple(candidates),
        "ai_heroes": tuple(ai_heroes),
    }


def _doudizhu_rule_config(
    *, draw: Mapping[str, Any], chosen_hero: str, human_seat: int
) -> RuleConfig:
    """一次斗地主抽签 + 选中的版本 → `RuleConfig`（spec §2.1–2.2 的形状）。

    - `seats`：玩家席 = `chosen_hero`，两个 AI 席按座位升序拿 `ai_heroes`；地主席位
      `hp_max_bonus=1` 且初始 `hp = 武将体力 + 1`（其余座位 = 武将数据原值）；
    - `identities` = **抽签结果里的那一串**（`draw["identities"]`：一个 `ENEMY` 地主 +
      两个 `ALLY` 农民，不在这里重推一遍——单一真源，不会与抽签漂移）；`principal` =
      最低座号友（占位；斗地主求解器不读它，Q20）；
    - `first_seat` = `draw["landlord_seat"]`（spec §1.1）；`victory = ROUT`；
      `variant = "doudizhu"`；
    - `grants`：地主席位两条 `kind="global"` 的模式规则技能（飞扬 / 跋扈，票 07）。
    """
    landlord = int(draw["landlord_seat"])
    identities = tuple(Identity(value) for value in draw["identities"])
    heroes = [""] * DOUDIZHU_PLAYER_COUNT
    heroes[human_seat] = chosen_hero
    ai_seats = [seat for seat in range(DOUDIZHU_PLAYER_COUNT) if seat != human_seat]
    for seat, hero_id in zip(ai_seats, draw["ai_heroes"]):
        heroes[seat] = hero_id

    seats: list[PveSeat] = []
    for seat, hero_id in enumerate(heroes):
        hero = hero_by_id(hero_id)
        if hero is None:  # pragma: no cover - 候选 / AI 将都从启用池里抽
            raise ValueError(f"武将表里不存在武将 {hero_id!r}")
        bonus = 1 if seat == landlord else 0
        base_hp = hero.hp_max if hero.hp is None else hero.hp
        seats.append(
            PveSeat(
                hero=hero.id,
                name=hero.name,
                hp=base_hp + bonus,
                hp_max=hero.hp_max,
                hp_max_bonus=bonus,
                kingdom=hero.kingdom,
                gender=hero.gender,
            )
        )
    return RuleConfig(
        mode=Mode.PVE,
        player_count=DOUDIZHU_PLAYER_COUNT,
        first_seat=landlord,
        pve=PveConfig(
            variant="doudizhu",
            identities=identities,
            principal=min(
                seat for seat, side in enumerate(identities) if side is Identity.ALLY
            ),
            victory=PveVictory(kind=PveVictoryKind.ROUT),
            seats=tuple(seats),
            grants=tuple(
                SkillGrant(seat=landlord, kind="global", id=skill_id)
                for skill_id in DOUDIZHU_MODE_SKILLS
            ),
        ),
    )


def load_hero_presets(path: Path = DEFAULT_HERO_PRESETS_PATH) -> dict[str, Any]:
    """读将池存档；返回 ``{"slot_count", "active", "slots"}``（``slots[i].banned_heroes``）。

    文件缺失 / 坏 JSON / 结构不符 ⇒ **5 个空槽**：存档是本地便利状态，读不动不该把
    开局页炸掉（保存会覆盖它）。旧文件里已不在启用池的武将 id 在读取时丢掉——它们
    禁不出任何东西，留着只会让下一次建局 fail-closed 报一个玩家看不懂的错。
    """
    presets = _empty_presets()
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return presets
    if not isinstance(raw, dict):
        return presets
    slots = raw.get("slots")
    if not isinstance(slots, list) or len(slots) != HERO_POOL_SLOTS:
        return presets
    known = _known_hero_ids()
    cleaned: list[dict[str, list[str]]] = []
    for slot in slots:
        banned = slot.get("banned_heroes") if isinstance(slot, dict) else None
        if not isinstance(banned, list):
            return presets
        kept: list[str] = []
        for hero_id in banned:
            if isinstance(hero_id, str) and hero_id in known and hero_id not in kept:
                kept.append(hero_id)
        cleaned.append({"banned_heroes": kept})
    active = raw.get("active")
    if isinstance(active, bool) or not isinstance(active, int) or not 0 <= active < HERO_POOL_SLOTS:
        active = 0
    presets["active"] = active
    presets["slots"] = cleaned
    return presets


def save_hero_presets(
    *,
    slot: object,
    banned_heroes: Sequence[object],
    path: Path = DEFAULT_HERO_PRESETS_PATH,
) -> dict[str, Any]:
    """保存某个槽位（**覆盖**该槽位）并置为 active；返回保存后的全量存档。

    这是将池存档的唯一写入口：槽位越界 / 未知武将 id 一律 ``ValueError``（HTTP 层映射
    400）且**不落盘**——半份存档比没存档更难查。写盘先 ``.tmp`` 再 ``os.replace``，
    与录像落盘同一条纪律（进程被杀不留半份）。
    """
    if isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot < HERO_POOL_SLOTS:
        raise ValueError(f"将池槽位必须是 0..{HERO_POOL_SLOTS - 1} 的整数：{slot!r}")
    if isinstance(banned_heroes, str) or not isinstance(banned_heroes, Sequence):
        raise ValueError(f"禁将集合必须是武将 id 的数组：{banned_heroes!r}")
    known = _known_hero_ids()
    cleaned: list[str] = []
    for hero_id in banned_heroes:
        if not isinstance(hero_id, str) or hero_id not in known:
            raise ValueError(f"禁将里有未知武将 id：{hero_id!r}")
        if hero_id not in cleaned:
            cleaned.append(hero_id)
    presets = load_hero_presets(path)
    presets["slots"][slot] = {"banned_heroes": cleaned}
    presets["active"] = slot
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"schema_version": 1, **presets}, ensure_ascii=False, sort_keys=True, indent=2
    )
    tmp = target.with_name(f"{target.name}.tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)
    return presets


_HERO_CROP_FIELDS: Final = ("zoom", "x", "y")
"""立绘特写的三个数（与 ``core.js:HeroCrop`` 逐字同源；归一 / 钳制**只在** JS 那一份）。"""


def _clean_hero_crop(value: object) -> dict[str, float] | None:
    """一条特写参数：三个有限数缺一不可，别的形状一律 ``None``（调用方决定丢还是报错）。

    **不做钳制**：``zoom`` / ``x`` / ``y`` 的值域归 ``core.js:normalizeHeroCrop`` 一家管
    （两处各钳一次迟早对不上）。这里只保证"存进来的东西能原样读出去、也不会是 NaN"。
    """
    if not isinstance(value, Mapping):
        return None
    cleaned: dict[str, float] = {}
    for field in _HERO_CROP_FIELDS:
        number = value.get(field)
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            return None
        if not math.isfinite(float(number)):
            return None
        cleaned[field] = float(number)
    return cleaned


def load_hero_crops(path: Path = DEFAULT_HERO_CROPS_PATH) -> dict[str, dict[str, float]]:
    """读立绘特写表；缺文件 / 坏 JSON / 结构不符 ⇒ **空表**（fail-open，与将池存档同姿态）。

    坏一条只丢那一条：一份表里混进一条垃圾不该让整张表回默认（用户调好的几十条）。
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, Mapping):
        return {}
    table: dict[str, dict[str, float]] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not name:
            continue
        entry = _clean_hero_crop(value)
        if entry is not None:
            table[name] = entry
    return table


def save_hero_crops(
    crops: object,
    path: Path = DEFAULT_HERO_CROPS_PATH,
) -> dict[str, dict[str, float]]:
    """整表覆盖式保存（``{显示名称: {zoom, x, y}}``），返回落盘后的表。

    坏报文 ⇒ ``ValueError``（HTTP 层 400）且**一个字节都不写**——半份存档比没存档更难查。
    写盘先 ``.tmp`` 再 ``os.replace``（与将池 / 录像同一条纪律：进程被杀不留半份）。
    """
    if not isinstance(crops, Mapping):
        raise ValueError(f"立绘特写表必须是 {{显示名称: {{zoom, x, y}}}}：{crops!r}")
    if len(crops) > HERO_CROPS_MAX_ENTRIES:
        raise ValueError(f"立绘特写表最多 {HERO_CROPS_MAX_ENTRIES} 条：{len(crops)}")
    table: dict[str, dict[str, float]] = {}
    for name, value in crops.items():
        if not isinstance(name, str) or not name:
            raise ValueError(f"立绘特写的键必须是非空字符串：{name!r}")
        entry = _clean_hero_crop(value)
        if entry is None:
            raise ValueError(f"立绘特写「{name}」必须是 {{zoom, x, y}} 三个有限数：{value!r}")
        table[name] = entry
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(table, ensure_ascii=False, sort_keys=True, indent=2)
    tmp = target.with_name(f"{target.name}.tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)
    return table


DECK_PROFILE_DISPLAY: dict[str, tuple[str, str]] = {
    "standard_108": ("标准 108", "标准版全部 108 张牌。"),
    "standard_ex_160": ("军争 160", "标准 108 张 + 军争 52 张，共 160 张（默认档）。"),
}
"""开局页**提供给人选**的牌堆档位与文案（标签 + 说明）。

这不是第二份档位来源：会话 / CLI 的值域仍是内容包 ``decks`` 的全部键（加载器校验）；
这里只决定**开局页铺哪几项**。``basic_53`` 是 M1 回归网的 53 张测试切片
（``tests/data/test_deck_snapshot.py``），不对人开放，故不在此表。
"""

SCRIPT_BATTLE_DECK_PROFILE: Final = "standard_ex_160"
"""剧本战斗节点的牌堆档位（用户 2026-12-09 裁定，script-batch-2 票 04 D）。

**固定 160 档**、不读开局页的档位控件（那个控件对剧本入口本来就不生效）：108 档里没有
【火攻】一类军争牌，火计这类"要求牌堆里有某张牌"的技能在剧本里会恒灰。改这里 =
改 ``spec.pve`` header 的 ``deck_profile`` ⇒ 6 条 PvE 金录像要重录（用户点名后、单独提交）。
"""


def deck_catalog() -> list[dict[str, object]]:
    """开局页「牌堆档位」的只读面：可选档位 + 服务端文案 + 默认标记。"""
    pack = load_content_pack()
    catalog: list[dict[str, object]] = []
    for profile_id, (name, description) in DECK_PROFILE_DISPLAY.items():
        deck = pack.decks.get(profile_id)
        if deck is None:  # 数据删了档位而文案表没跟：开局页不出现死选项（测试会报漂移）
            continue
        catalog.append(
            {
                "id": profile_id,
                "name": name,
                "description": description,
                "cards": len(deck.cards),
                "default": profile_id == pack.deck_profile,
            }
        )
    return catalog


KEEP_FINISHED_SESSIONS = 2
"""终局会话在内存里最多保留几局（perf-web 票 01，用户 2026-11-08 指定）。

一局 8 人长局在引擎里是 1.4 万+ 条记录（其中 `query` 带完整 `legal_actions`，20MB 级）。
此前 `sessions` 只增不删、终局落盘后也不回收 ⇒ 每开一局进程内存 +20MB 常驻，GC/swap 把
服务拖钝。**回放本来就走 `runs/` 里的文件**（`/api/runs/<name>`），内存里只需要"还在打的"
以及"刚打完、页面可能还在轮询的那几局"，故留最近 2 局当缓冲。
"""

ABANDONED_SESSION_SECONDS = 30 * 60.0
"""未终局会话**多久没人访问**就算放弃（table-ux-overhaul 票 01）。

旧口径只在 `save_if_finished` 里回收 ⇒ 只有**打到终局**的局才会被回收；中途关掉标签页 /
输了就跑的局永远留在 `GameRegistry.sessions` 里，实测每局 +9~23 MB（RSS 47→64→87→101→110
MB / 4 局）——这就是"同一进程第二局也卡"的机制。阈值取 30 分钟：比任何一次真的思考 / 看
录像都长，又远短于"人已经走了、进程还开着"。
"""

KEEP_LIVE_SESSIONS = 2
"""未终局会话的**保底面**：最近访问的这几局永不按空闲回收（table-ux-overhaul 票 01）。

"最近"按 `Session.last_access` 算。与 :data:`KEEP_FINISHED_SESSIONS` 同姿态：内存里只需
"还在打的"那几局，超出且久未访问的局回收后客户端拿 404（页面自己会提示重新开局）。
"""


class GameRegistry:
    """内存里的会话表；**一局一个会话**，进程重启即丢（D15、`06` §2"单机跑通再谈"）。

    **会话回收**（perf-web 票 01 + table-ux-overhaul 票 01）三条口径：

    1. **终局落盘后**回收较旧的已终局会话（保留最近 :data:`KEEP_FINISHED_SESSIONS` 局）；
    2. **建新局时**回收"久未访问且未终局"的会话（保留最近 :data:`KEEP_LIVE_SESSIONS` 局）——
       中途放弃的局此前永远留在内存里，这是"同一进程第二局也卡"的机制；
    3. **每次取增量**时顺带按同一判据扫一眼（闲置进程不靠"有人建局"才回收）。

    被回收的会话再取 ⇒ :meth:`get` 抛 ``KeyError``（HTTP 层 404）；它的回放改走文件，
    不受影响。
    """

    def __init__(self, runs_dir: Path | None = None, state_dir: Path | None = None) -> None:
        self.sessions: dict[str, Session] = {}
        self.runs_dir = Path(runs_dir) if runs_dir is not None else DEFAULT_RUNS_DIR
        self.presets_path = self.runs_dir / HERO_PRESETS_FILENAME
        self.state_dir = Path(state_dir) if state_dir is not None else DEFAULT_STATE_DIR
        self.crops_path = self.state_dir / HERO_CROPS_FILENAME
        self.prompts_path = self.state_dir / PROMPTS_OVERLAY_FILENAME
        self.skill_text_path = self.state_dir / SKILL_TEXT_OVERLAY_FILENAME
        # 立绘特写：**加载期读回、进程内缓存**（用户 2026-12-04 第 3 条）。写路径走
        # `save_hero_crops`（整表原子替换），读路径只读这份缓存——牌桌每次重绘都要读它。
        self._hero_crops: dict[str, dict[str, float]] = load_hero_crops(self.crops_path)
        self._hero_crops_lock = threading.Lock()
        # 文案覆盖层（bug-batch 票 14）：与特写同姿态——加载期读回、写路径整表原子替换。
        self._prompts_overlay: dict[str, dict[str, object]] = load_prompts_overlay(
            self.prompts_path
        )
        self._prompts_lock = threading.Lock()
        # 技能 / 术语文案覆盖层（skill-detail-ux 票 02）：与上面两层同姿态——加载期读回、
        # 写路径整表原子替换。落点跟着本注册表的 ``state_dir``（测试因此不碰仓根 state/）。
        self._skill_text_overlay: dict[str, dict[str, Any]] = load_skill_text_overlay(
            self.skill_text_path
        )
        self._skill_text_lock = threading.Lock()
        self._counter = 0
        self._finished_order: list[str] = []
        # 会话请求锁（settle-opening-race 票 01）：**一次会话请求 = 一个原子步骤**。
        # 见 :meth:`request_scope` 的 docstring——取增量不是只读的，两条并发请求会同时
        # 推进引擎。可重入（与 `ScriptRuns` 的锁同姿态）：锁内的调用链以后若再取一次锁
        # （例如从某个请求路径里调 `create`），不该自锁。
        self._lock = threading.RLock()
        # 剧本模式接入层（M7 票 19）：存档 I/O / 端点语义 / 战斗会话 / 进程内锁。
        # 它**复用本注册表的会话表**（``sessions``）：剧本的战斗就是一局 PvE 会话，
        # 录像与轮询走同一批既有入口，不另建第二套注册表。
        self.script = ScriptRuns(runs_dir=self.runs_dir, sessions=self)
        # 剧本编辑器的库数据面（M7 票 24）：用户库 ``runs/script-library.json`` 的读写 /
        # 校验面板 / D30 删除规则。与 ``script`` 分住两个模块：一个是运行期存档，
        # 一个是编辑器库文件，只是都落在同一个 ``runs/``。
        self.editor = ScriptLibraryStore(runs_dir=self.runs_dir)

    # -- 请求锁（settle-opening-race 票 01） --------------------------------

    @contextmanager
    def request_scope(self) -> Iterator[None]:
        """一次会话请求的互斥区：同一注册表同一时刻只有一个请求在推进会话。

        **为什么需要**：``GET /api/sessions/<id>`` 不是只读的——它 ``advance_clock``（驱动
        引擎到下一个暂停点 / 超时代答）再出视图，一次请求就是一个推进步（D16）。接入层是
        :class:`ThreadingHTTPServer`，而客户端**会**在同一刻发两条：开局收口时
        ``finishPlayback`` 的立即 ``refresh()`` 不 await，烟测 ``settleOpening`` 又紧接着补
        一条；真实浏览器里 2 s 轮询也可能撞上一条还没回包的 refresh / 提交。两条请求同时
        ``engine.run`` 会把引擎打坏（实测：``当前没有待应答的询问`` / ``KeyError`` /
        ``ValueError``——之后每条请求都错，烟测就停在 60 s 的 ``settleOpening`` 上）。

        **为什么是注册表级的一把锁**：这是单用户自用服务，要的不是吞吐，而是"同一步不被打
        两遍"；按会话分锁要多管一张锁表（会话回收时摘锁）而换不来可测的收益。锁只包住
        "读会话 → 推进 → 落盘 → 出视图"，**响应体在锁外发**（慢客户端不占着锁）。

        **锁序**：剧本模式的 :class:`ScriptRuns` 有自己的进程内锁，它会在持锁时调
        :meth:`create_battle_session`（先剧本锁、后本锁）；本锁包住的路径**从不**回头调
        :class:`ScriptRuns`，故没有反向的获取顺序。
        """
        with self._lock:
            yield

    # -- 将池存档（M6 票 13） ----------------------------------------------

    def hero_presets(self) -> dict[str, Any]:
        """读 5 个常驻槽位 + 上次保存的 active（开局页自动加载它）。"""
        return load_hero_presets(self.presets_path)

    def save_hero_presets(self, body: dict[str, Any]) -> dict[str, Any]:
        """保存一个槽位并置为 active；**校验只在模块函数**（唯一写入口）里做。"""
        return save_hero_presets(
            slot=body.get("slot"),
            banned_heroes=body.get("banned_heroes", []),
            path=self.presets_path,
        )

    # -- 立绘特写（用户 2026-12-04 第 3 条） ---------------------------------

    def hero_crops(self) -> dict[str, dict[str, float]]:
        """当前特写表（**副本**：调用方拿到的是快照，改了也回不到缓存里）。"""
        with self._hero_crops_lock:
            return {name: dict(value) for name, value in self._hero_crops.items()}

    def save_hero_crops(self, body: object) -> dict[str, dict[str, float]]:
        """整表覆盖保存；**校验只在模块函数**（唯一写入口）里做，成功后刷新缓存。"""
        with self._hero_crops_lock:
            self._hero_crops = save_hero_crops(body, self.crops_path)
            return {name: dict(value) for name, value in self._hero_crops.items()}

    # -- 文案覆盖层（bug-batch 票 14 / R15） ---------------------------------

    def prompts_overlay(self) -> dict[str, dict[str, object]]:
        """当前服务端覆盖层（**副本**；键族与 ``static/prompts.json`` 同形）。"""
        with self._prompts_lock:
            return {
                key: _copy_prompt_entry(entry) for key, entry in self._prompts_overlay.items()
            }

    def save_prompts_overlay(self, body: object) -> dict[str, dict[str, object]]:
        """整表覆盖保存；**校验只在模块函数**（唯一写入口）里做，成功后刷新缓存。"""
        with self._prompts_lock:
            self._prompts_overlay = save_prompts_overlay(body, self.prompts_path)
            return {
                key: _copy_prompt_entry(entry) for key, entry in self._prompts_overlay.items()
            }

    # -- 技能 / 术语文案覆盖层（skill-detail-ux 票 02） ----------------------

    def skill_text_overlay(self) -> dict[str, Any]:
        """当前技能 / 术语文案覆盖层（**副本**；``{"skills": {...}, "terms": {...}}``）。

        落点跟着本注册表的 ``state_dir``（``<state_dir>/skill-text-overlay.json``）——
        与 ``prompts_overlay`` 同一条口径：服务端本地状态，不进记录流、不进录像。
        """
        with self._skill_text_lock:
            return copy_skill_text_overlay(self._skill_text_overlay)

    def save_skill_text_overlay(self, body: object) -> dict[str, Any]:
        """整表覆盖保存；**校验只在模块函数**（唯一写入口）里做，成功后刷新缓存。

        坏报文 ⇒ ``ValueError``（HTTP 层 400）且一个字节都不写（校验在落盘之前，且不碰
        这份缓存）；成功回**落盘后**的表（前端拿它当"服务端已认下的那份"）。
        """
        with self._skill_text_lock:
            self._skill_text_overlay = save_skill_text_overlay(body, self.skill_text_path)
            return copy_skill_text_overlay(self._skill_text_overlay)

    # -- 建局 ---------------------------------------------------------------

    def create(self, body: dict[str, Any]) -> Session:
        deck_profile = body.get("deck_profile") or None
        if deck_profile is not None and not isinstance(deck_profile, str):
            raise ValueError(f"牌堆档位必须是字符串：{deck_profile!r}")
        # 档位的唯一来源 = 内容包 ``decks`` 的键；缺省（None）= 包自带默认档。
        # 未知档位在这里抛 DataLoadError，由 HTTP 层映射成 400——**先加载、后登记**，
        # 故失败的请求不会在 registry 里留下半局会话。
        pack = load_content_pack(deck_profile=deck_profile)
        # 会话表的**读改**（编号 / 登记 / 回收）与请求路径共用一把锁（settle-opening-race
        # 票 01）：`_prune_abandoned` 会遍历 `sessions`，与并发建局的写入撞上就是
        # "dictionary changed size during iteration"（同样会把连接打掉）。引擎初始化不占锁。
        with self._lock:
            self._counter += 1
            session_number = self._counter
        player_count = int(body.get("player_count", 8))
        if player_count == DOUDIZHU_PLAYER_COUNT:
            # doudizhu 票 09 / spec §3.1：人数下拉的 3 = 斗地主模式，走两拍协议的**提交拍**。
            # `my_hero` / `banned_heroes` 已由候选拍消化进 `rule_config.pve.seats`，建局时
            # 不再传给 `create_session`（`pve.seats` 非空时那些参数会被拒收）。
            session = self._create_doudizhu(
                body, pack=pack, session_number=session_number
            )
        else:
            # 显式阵容（tape-lineup 票 01）：**API-only** 的测试字段，按座位序钉死整局武将，
            # 与默认将池解耦。缺席 = 空元组，随机发放那条路径一字未变。
            heroes = _parse_hero_lineup(body.get("heroes"), player_count=player_count)
            session = create_session(
                seed=body.get("seed"),
                player_count=player_count,
                ai=str(body.get("ai", "heuristic")),
                # 显式阵容优先于随机池（见 :func:`_parse_hero_lineup`）：不传时是 ``()``，
                # 与"从默认启用池随机发"的三态一字不差。
                heroes=heroes,
                human_seat=int(body.get("human_seat", 0)),
                my_hero=body.get("my_hero") or None,
                # 禁将（M6 票 13）：**版本粒度、只作用于随机配将**；随建局请求冻结进会话配置，
                # 不读本地存档——存档只是开局页的编辑器初值，玩家点了「开始」就以当时的集合为准。
                banned_heroes=body.get("banned_heroes") or (),
                timeout_seconds=body.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS),
                # 询问策略（table-ux-overhaul 票 02）：会话配置，缺省 **ON**（网页口径）。
                # 引擎缺省 OFF 的旧口径由"字段缺席"以外的一切调用方保持，见 AskPolicy。
                ask_policy=parse_ask_policy(body.get("ask_policy")),
                pack=pack,
                session_id=f"s{session_number}",
                # L0 边界（table-ux-overhaul 票 14）：建局响应止于"游戏开始时"派发完——
                # 这是**接入层的建局口径**，故只在这一条生产路径上打开；库层（单测 / 构造
                # 局面夹具）缺省仍是一路驱动到人类第一问。
                pause_after_game_start=True,
                # 显示事实（ui-live-refresh 票 02）：网页会话逐步骤采样派生显示字段
                # （≈0.2 ms/步），让废除 / 状态标签 / 化身这些"没有 delta"的格子也在批内更新。
                # 库层直接构造的会话缺省关——纯规则调用方不付这份钱。
                track_display=True,
            )
        # skill-detail-ux 票 03：对战载荷（`player.skills[]` / `view.skills[]`）的文案要叠加
        # 同一份技能文案覆盖层。挂在**会话**上而不是只在这次响应里传：载荷（`visible_snapshot`
        # / `build_skills`）与逐步骤显示事实（`Session.sample_display`）读同一个对象，两边
        # 不会各说各的。冻结在建局那一刻（与 seed / pack 同姿态）——开局页保存后开新局即生效；
        # 已经开着的局不会因为另一半改文案而让快照与事实对不上。
        session.skill_text_overlay = self.skill_text_overlay()
        session.mark_pending(time.monotonic())
        with self._lock:
            self.sessions[session.session_id] = session
            # **先登记、再回收**（table-ux-overhaul 票 01）：建局这一刻是回收"中途放弃的局"的
            # 时机——它们不会因为不再有人访问而自己消失。新局刚刚打了"此刻"的访问戳，永远排在
            # "最近 N 局"里，不会被这一趟误收。
            self._prune_abandoned(time.monotonic())
        return session

    # -- 斗地主候选拍 / 提交拍（doudizhu 票 09 / spec §3.2） -----------------

    def doudizhu_draft(self, body: dict[str, Any]) -> dict[str, Any]:
        """**候选拍**：抽身份 + 5 个候选 + 2 个 AI 将并返回（含种子），**不建局**。

        路径由 `POST /api/doudizhu/draft` 转进来（返回体直接是 JSON）。输入面板与提交拍
        同形（`player_count=3` / `my_hero` / `banned_heroes` / `seed` / `human_seat` /
        `deck_profile`）：种子留空就在这里生成并随响应返回，两拍共用同一粒种子。

        这里只做抽签与校验（`5+1+1` 数量门 / 未知禁将 / 未知或未启用的点将 / 未知牌堆档位
        / 人类座位越界）——全部 fail-closed 抛 `ValueError`（HTTP 400），不留任何会话。
        """
        player_count = int(body.get("player_count", DOUDIZHU_PLAYER_COUNT))
        if player_count != DOUDIZHU_PLAYER_COUNT:
            raise ValueError(
                f"斗地主候选拍只支持 3 人：player_count 实得 {player_count}"
            )
        deck_profile = body.get("deck_profile") or None
        if deck_profile is not None and not isinstance(deck_profile, str):
            raise ValueError(f"牌堆档位必须是字符串：{deck_profile!r}")
        # 未知档位在候选拍就报 400（与建局同一条 DataLoadError 出口）：点完 5 选 1 才失败
        # 是白让玩家点一次。
        load_content_pack(deck_profile=deck_profile)
        human_seat = int(body.get("human_seat", 0))
        if not 0 <= human_seat < DOUDIZHU_PLAYER_COUNT:
            raise ValueError(
                f"人类座位非法：{human_seat}（本局座位 0..{DOUDIZHU_PLAYER_COUNT - 1}）"
            )
        draw = doudizhu_draw(
            seed=_doudizhu_seed(body.get("seed")),
            my_hero=_doudizhu_my_hero(body.get("my_hero")),
            banned_heroes=_doudizhu_banned_heroes(body.get("banned_heroes")),
        )
        return {
            "seed": draw["seed"],
            "player_count": DOUDIZHU_PLAYER_COUNT,
            "human_seat": human_seat,
            "landlord_seat": draw["landlord_seat"],
            "identities": list(draw["identities"]),
            "candidates": list(draw["candidates"]),
            "ai_heroes": list(draw["ai_heroes"]),
        }

    def _create_doudizhu(
        self, body: dict[str, Any], *, pack: Any, session_number: int
    ) -> Session:
        """**提交拍**：用候选拍的同一粒种子重抽同一份签，校验 `chosen_hero` 后建局。

        `my_hero` / `banned_heroes` 在这里被**接入层的抽签**消化成 `PveConfig.seats`：
        建局不再把它们交给 `create_session`（`pve.seats` 非空时那两格会被拒收）。
        候选名单**不落 header / 记录流**——只有最终 3 个座位与身份进 `rule_config`。
        """
        if body.get("heroes"):
            raise ValueError("3 人斗地主走两拍候选 / 提交（不接受 heroes 显式阵容）")
        human_seat = int(body.get("human_seat", 0))
        if not 0 <= human_seat < DOUDIZHU_PLAYER_COUNT:
            raise ValueError(
                f"人类座位非法：{human_seat}（本局座位 0..{DOUDIZHU_PLAYER_COUNT - 1}）"
            )
        chosen_hero = body.get("chosen_hero")
        if not isinstance(chosen_hero, str) or not chosen_hero:
            raise ValueError(
                "3 人斗地主提交拍必须带 chosen_hero（先走 POST /api/doudizhu/draft 候选拍 5 选 1）"
            )
        raw_seed = body.get("seed")
        if raw_seed is None or raw_seed == "":
            raise ValueError(
                "3 人斗地主提交拍必须带候选拍返回的 seed（两拍共用同一粒种子，"
                "种子留空只在候选拍生成）"
            )
        seed = raw_seed
        draw = doudizhu_draw(
            seed=seed,
            my_hero=_doudizhu_my_hero(body.get("my_hero")),
            banned_heroes=_doudizhu_banned_heroes(body.get("banned_heroes")),
        )
        if chosen_hero not in draw["candidates"]:
            raise ValueError(
                f"chosen_hero = {chosen_hero!r} 不在本局 5 个候选里："
                "服务端用同一粒种子 / 同一份输入重抽候选（不信客户端传来的名单）"
            )
        rule_config = _doudizhu_rule_config(
            draw=draw, chosen_hero=chosen_hero, human_seat=human_seat
        )
        return create_session(
            seed=seed,
            rule_config=rule_config,
            ai=str(body.get("ai", "heuristic")),
            human_seat=human_seat,
            timeout_seconds=body.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS),
            ask_policy=parse_ask_policy(body.get("ask_policy")),
            pack=pack,
            session_id=f"s{session_number}",
            pause_after_game_start=True,
            track_display=True,
        )

    def get(self, session_id: str) -> Session:
        session = self.sessions.get(session_id)
        # 被放弃的会话（剧本模式的 ``suspend``）即使还留在表里也当不存在：``abandoned``
        # 是"玩家不会再来"的句柄标记，迟到的 GET / answer 一律 404（票 04 §4）。
        if session is None or session.abandoned:
            raise KeyError(session_id)
        return session

    def create_battle_session(
        self,
        *,
        rule_config: RuleConfig,
        seed: int,
        timeout_seconds: float | None = DEFAULT_TIMEOUT_SECONDS,
    ) -> Session:
        """剧本战斗节点的建局口（M7 票 19）：**接管一份现成的 ``RuleConfig``（含 ``pve``）**。

        与 :meth:`create` 的差别只有"配置从哪来"：那边从 ``player_count`` 现算，这边是档内
        冻结的 ``PveConfig`` + ``battle_seed``（票 04 §3.3）——重打该场因此是同一场。
        其余口径一字不差：先加载内容包、登记会话、打访问戳、再回收中途放弃的局。

        **牌堆固定 160 档**（用户 2026-12-09 裁定，script-batch-2 票 04 D）：剧本战斗不走开局页
        的牌堆档位控件（那个控件对剧本入口本来就不生效），一律 ``standard_ex_160``——
        ``standard_108`` 里没有【火攻】一类军争牌，火计这类技能在剧本里会恒灰。
        连带：``spec.pve`` header 的 ``deck_profile`` 变 ⇒ 6 条 PvE 金录像由用户点名后重录。
        """
        if not isinstance(rule_config, RuleConfig):  # pragma: no cover - 调用方恒传模型
            raise ValueError(f"战斗会话要一份 RuleConfig：{rule_config!r}")
        pack = load_content_pack(deck_profile=SCRIPT_BATTLE_DECK_PROFILE)
        # 与 :meth:`create` 同一条口径：编号 / 登记 / 回收都在会话表的锁里，引擎初始化不占锁。
        with self._lock:
            self._counter += 1
            session_number = self._counter
        session = create_session(
            seed=seed,
            rule_config=rule_config,
            human_seat=0,
            ai="heuristic",
            timeout_seconds=timeout_seconds,
            pack=pack,
            session_id=f"s{session_number}",
            pause_after_game_start=True,
            track_display=True,
        )
        # skill-detail-ux 票 03：与 `create` 同一条口径——覆盖层挂到会话上（剧本战斗的
        # 技能文案同样按它叠加）。
        session.skill_text_overlay = self.skill_text_overlay()
        session.mark_pending(time.monotonic())
        with self._lock:
            self.sessions[session.session_id] = session
            self._prune_abandoned(time.monotonic())
        return session

    # -- 取增量（**超时判定的唯一触发点**） ---------------------------------

    def perf_note(self, **entry: Any) -> None:
        """把一条计时写进 `<runs_dir>/perf.jsonl`（2026-12-15 手感批的性能探针）。

        为什么不走日志：`--quiet` 会把后台验收任务的输出整条丢掉，而这份读数恰恰要在
        那个模式下拿。写文件而不是改响应体——视图载荷有一堆金录像 / 烟测在钉，不动它。
        **只读、零行为**：写得失败也不许影响这条请求。
        """
        import json as _json
        import time as _time

        try:
            path = Path(self.runs_dir) / "perf.jsonl"
            with path.open("a", encoding="utf-8") as handle:
                handle.write(
                    _json.dumps({"at": round(_time.time(), 3), **entry}, ensure_ascii=False) + "\n"
                )
        except Exception:
            pass

    def advance_clock(self, session: Session, *, drive: bool = True) -> None:
        """取增量这一条路上的两件事：**把引擎推到下一个暂停点** + 到点就代答。

        前者是 table-ux-overhaul 票 14 的 L0 边界：建局响应止于 ``GAME_START``，人类第一问
        要由**下一次取增量**驱动出来（``Session.drive`` 只在 L0 边界停一次，第二趟就一路
        跑到人类第一问）。对已经停在询问上 / 已终局的会话它是零动作。
        顺序不能倒：先驱动、后打戳（``mark_pending`` 看到的那一问才是这一趟刚产出的那一问，
        倒计时从它出现的那一刻起算）。

        五谷逐目标暂停（票 19）：``drive=False`` = 这一趟的应答（``submit_answer``）**已经**
        停在取牌暂停点上（它的返回值就是这件事），那一次的视图就是中间状态本身——多推一步
        会把两个暂停点并进一份响应，前一个就看不见了。
        """
        if drive:
            session.drive()
        now = time.monotonic()
        # `mark_pending` 顺带打上"最后访问时刻"（票 01 的会话回收判据）。
        session.mark_pending(now)
        # 取增量是全进程最频繁的入口：顺手扫一次放弃的局，不必等"有人建新局"才回收。
        self._prune_abandoned(now)
        while session.expire_if_due(time.monotonic(), fallback_action):
            pass

    def arm_clock(self, session: Session, seq: int | None) -> bool:
        """把**面板刚上屏**的那一问的倒计时起点重打到此刻（票 05 / R13）。

        客户端在第一次提交一份含新询问的视图之后补 ``GET …&arm=<pending_seq>``；``seq``
        对不上当前挂起 ⇒ 零动作，同一询问只重打一次（幂等，见
        :meth:`Session.arm_pending`）。返回是否真的重打了。
        """
        if seq is None:
            return False
        return session.arm_pending(time.monotonic(), seq)

    def pause_clock(self, session: Session, paused_ms: float | None) -> bool:
        """离开牌桌的时长按同样多的量**后推**倒计时起点（票 05 / R14 / Q15=A）。

        ``paused_ms`` 是客户端报的离开时长（毫秒）；只碰接入层的时钟戳，不进记录流。
        没有挂起询问 / 零时长 ⇒ 零动作。返回是否真的后推了。
        """
        if paused_ms is None:
            return False
        return session.pause_pending(time.monotonic(), paused_ms / 1000.0)

    def view(
        self, session: Session, *, after: int, logs_after: int, display_after: int = 0
    ) -> dict[str, Any]:
        """会话视角的响应体（建局 / 取增量 / 应答三处**共用同一个形状**）。

        **记录流只扫一趟**（table-ux-overhaul 票 01）：`Session.window(after)` 一次给出
        本批切片 / 新游标 / 应答者表 / 序号上界；四条派生通道读**尾部窗口**而不是整条流，
        **例外 = 票 12 的交换窗口**（`window_has_processing_legs`）：回手腿要读"牌在处理区
        期间是否公开"，而这个答案可能来自上一批，故只在含交换两条腿的窗口里多扫一次全量
        记录（普通窗口 / 五谷的取牌窗口之外一次都不多扫）。
        **另一个例外 = 票 12 的借刀附带指定**（`decorate_records_designations`）：它要读
        上一条 accepted ``UseCard``（可能在批外），故每次 view 再扫一遍全量——只读
        ``kind`` / ``accepted`` / ``designations`` 三个属性，**不做任何序列化**（约 1 ms）。
        叙事走会话自己的增量缓存。此前这里对记录流扫了 7 趟，其中四条通道把整条流
        `model_dump + json.dumps + json.loads` 一遍（N=6612 时 2.38 s / 单次 view 2.7 s）。
        """
        # 技能文案覆盖层**每次请求重取**（skill-detail-ux 票 02 spec §2.6「保存后下一次请求
        # 生效」；评审修复）：建局时挂的那一份只是初值——开着的一局里，下一次请求就该看到
        # 别处（开局页 / 另一个窗口）刚保存的文案。挂在采显示事实之前：这一次的载荷与事实
        # 读同一份覆盖层。
        session.skill_text_overlay = self.skill_text_overlay()
        # 显示事实（ui-live-refresh 票 02）：进 view 前补采一次——驱动里每步已经采过，
        # 这一次兜住"最后一步之后 / 批外"的变化（`restore_slots` 这类一条记录都不发的写入）。
        session.sample_display()
        batch = session.window(after)
        window = batch.tail
        # U4-06 / D13：`action` 记录按查看者放行——只有人类座位自己的应答展开细节。
        # 应答者 = `answers_seq` 指向的那次询问的 actor；映射取**全量**记录（询问可能
        # 早于 `after` 游标），展开只对窗口里的记录做。
        query_actors = batch.query_actors
        # 掩码按"**这批记录里**谁在验明之前就在处理区"算，而不是只按当下的结算栈算：
        # 一次没有目标步的【蛊惑】会在同一批记录里走完扣置 → 验明，等这批下发时栈上已经
        # 不剩什么，只看栈就会把扣置那条搬牌记录连同**源牌牌面**一起发出去（用户实机
        # 报障 2026-11-02 §2 的残留）。两半同源：栈上还挂着的（画"声明的牌名"）+ 本窗口
        # 里先进处理区、后被亮出的（只掩码）。
        concealed = {
            **concealed_by_later_reveal(window, session.engine.state),
            **concealed_guohuo_cards(session.engine),
        }
        # 票 12：交换的**回手腿**要读"每张牌在处理区期间牌面是否公开"——这个表可能跨
        # 窗口（一张牌在上一批扣置、这一批回手），故按**需要时**扫一次全量记录；普通窗口
        # （没有交换的两条腿）一个字节都不多扫。这是 `view()` 唯一一次"本批之外"的额外
        # 全量扫描，且只在交换窗口发生（`window_has_processing_legs`）。
        exchange_faces = (
            processing_entry_faces(session.records(), session.engine.state)
            if window_has_processing_legs(window)
            else None
        )
        records = [
            payload
            for record in window
            if (
                payload := visible_record(
                    record,
                    viewer=session.human_seat,
                    query_actors=query_actors,
                    state=session.engine.state,
                    # UI1/UI2：未验明的【蛊惑】扣置牌**不给牌面**（处理区是公开区，
                    # 但扣置是"背面朝上"进去的）——事件流与舞台同一份判据。
                    concealed=concealed,
                    # 票 12：交换的回手腿按"交换前的公开性"裁——非公开的牌对第三方
                    # 只给张数（与舞台的 `processing_concealed` 同一份事实）。
                    exchange_faces=exchange_faces,
                )
            )
            is not None
        ]
        snapshot = visible_snapshot(session)
        # stage-caption 票 02：询问自带的公开亮牌（火攻弃牌步的 `pending.reveal.card`）也贴
        # 题名——它与舞台展示组用**同一个**渲染器，不贴就会出现"同一个动作两处字不一样"。
        pending = pending_payload(session)
        reveal = (pending or {}).get("reveal") or {}
        reveal_card = reveal.get("card")
        if isinstance(reveal_card, dict):
            snapshot_processing_captions(
                (reveal_card,),
                session.engine.stage_cause_of,
                state=session.engine.state,
                heroes=load_hero_tables(session.pack.pack_id),
            )
        # 标签 delta 仍不进人类记录流（`visible_record` 裁掉）；这张牌的**可见**增删
        # 另走展示通道，前端据此逐事件更新 live view，不必等下一次询问。
        decorate_records_card_tags(records, session.engine.state, session.human_seat)
        # bingshi-shi-lusu 票 04：交换手牌 = 一次原子操作 ⇒ 给**参与交换的本人**补一份
        # 「换出 / 换入的是哪几张」（网页载荷专用：引擎记录流里那条 `hand_swap` 仍然只有
        # 计数；第三人一个键都拿不到 ⇒ 动画只能画牌背，与「不泄露」一致）。
        decorate_records_swap_faces(
            records,
            session.engine.hand_swap_faces,
            viewer=session.human_seat,
            state=session.engine.state,
        )
        # stage-caption 票 02：舞台题名——与 `tags` 同一姿态贴到**网页载荷**的牌上。
        # 事实来源是引擎侧只增缓冲 `Engine.stage_causes`（票 01：技能实例 / 起因牌 /
        # 目标 / 承载帧 kind，记录流里都没有这几样）。键 = 记录自己的 `seq`。
        decorate_records_captions(
            records,
            session.engine.stage_causes,
            state=session.engine.state,
            heroes=load_hero_tables(session.pack.pack_id),
        )
        # 票 07（spec D8）：展示 / 亮出的**硬停**是播放参数（`hold_ms`），只贴网页载荷——
        # 不进记录流 / 金录像 / 引擎。回放路径（`replay.load_run`）调的是同一个函数，
        # 实时局与回放页因此算出同一个停留时长。
        decorate_records_holds(records)
        # 票 12：借刀的 A→B 线。附带指定只活在动作记录（非本人应答被裁掉）与帧私有里，
        # 时机记录自己的 `targets` 只有 A；故扫描**未裁剪**的引擎记录，把最近一条 accepted
        # `UseCard` 的 `designations` 贴到紧随其后的 `USE_DESIGNATE_TARGET` 网页载荷上。
        # 与题名同姿态：引擎记录流零改动（用户裁定 R13），金录像因此一个字节不变。
        decorate_records_designations(records, batch.records)
        payload: dict[str, Any] = {
            "session_id": session.session_id,
            "seed": session.seed,
            "player_count": session.rule_config.player_count,
            "human_seat": session.human_seat,
            "heroes": list(session.hero_assignments),
            "deck_profile": session.pack.deck_profile,
            "timeout_seconds": session.timeout_seconds,
            "pending_since": session.pending_since,
            "finished": session.finished,
            "cursor": batch.cursor,
            "log_seq": session.log_seq,
            "snapshot": snapshot,
            "skills": build_skills(session, session.human_seat),
            "pending": pending,
            # table-ux-overhaul 票 18（服务端 D 方案）：五谷结算的**视图级**派生状态，与
            # `pending.harvest` 同一份派生（`projection.session_harvest_state`，共用
            # `Session.harvest_cache`）。它让亮牌面**不依赖"这一次询问是不是亮牌步"**——
            # 客户端每次视图提交都能拿到结算的最新状态（谁拿走了哪张 / 目标条四态 / 当前
            # 目标），不必等下一条恰好带 `harvest` 的询问。键恒在（没有活跃结算 ⇒ None）；
            # 只读派生，不进记录流 / 金录像。
            "harvest": session_harvest_state(session),
            "records": records,
            "live_deltas": live_tag_deltas_after(
                window,
                after=after,
                state=session.engine.state,
                snapshot=snapshot,
                viewer=session.human_seat,
            ),
            # U1-05 叙事契约：简易事件流的条目由服务端生成、按查看者过滤；前端只渲染。
            # 游标复用记录流的 `after`——条目自带产生它的记录 `seq`，两批拼接 = 全量。
            "narrative": self._narrative(session, batch, after),
            # U3-04 / D8.2 + lei 票 06：技能发动是**派生通道**，不是记录流的新事实——
            # 两路合成同一条 `skill_events`：① 未裁剪记录里「已接受、动作点名了技能」的
            # 那几条（补上被 `visible_record` 裁掉的 skill_id / choices）；② 引擎的发动缓冲
            # `Engine.skill_activations`（记录面没有技能归属的锁定技 / 转化技）。与
            # `records` 共用同一个 `after` 游标。
            "skill_events": skill_events_after(
                window,
                after=after,
                state=session.engine.state,
                activations=session.engine.skill_activations,
                # 应答指向的询问可能早于本批游标 ⇒ 应答者表取**全量**那一份。
                query_actors=query_actors,
                # 排队面上点中的技能还能取消 ⇒ 记录流那条点选不算发动（用户 2026-12-13）；
                # 真发动由引擎在效果开跑时补记的那一条出事件。
                queue_face_queries=session.engine.queue_face_queries,
                # 技能目标线的落点（2026-12-15）：流水线里点选的座位只活在这条只增缓冲里
                # （记录流的 `ActivateSkill.choices` 只有"一次交齐"的提交才带座位）。
                target_hints=session.engine.skill_target_hints,
            ),
            # damage-fx 票 02：伤害事实是**第二条派生通道**，与 `skill_events` 同姿态——
            # 事实来源是引擎的只增缓冲 `Engine.damage_events`（票 01），共用同一个 `after`
            # 游标 ⇒ 轮询不重复下发。`HpChangeDelta` 里没有来源与属性，剑光的起 / 落点只能
            # 从这里读；伤害是公开事实（血条本来就公开），不按视角过滤。
            "damage_events": damage_events_after(
                window,
                after=after,
                state=session.engine.state,
                events=session.engine.damage_events,
            ),
            # chain-death-voices 票 03：卡牌使用 / 打出事实是**第三条派生通道**，与
            # `damage_events` 同姿态——事实来源是引擎的只增缓冲 `Engine.card_events`，
            # 共用同一个 `after` 游标 ⇒ 轮询不重复出声。记录面只有
            # `card_move(reason=USE)`，而"这次当成什么牌用掉"（转化 / 纯虚拟的产物牌型）
            # 与"使用者性别"都只能从这里读；使用 / 打出是公开事实，不按视角过滤。
            "card_events": card_events_after(
                window,
                after=after,
                state=session.engine.state,
                events=session.engine.card_events,
            ),
            # vital-fx 票 01：失去体力事实是**第四条派生通道**，与 `damage_events` 同姿态——
            # 事实来源是引擎的只增缓冲 `Engine.life_loss_events`，共用同一个 `after` 游标
            # ⇒ 轮询不重复下发。记录面分不出「失去体力」与「受到伤害」（判据是帧私有的
            # `LIFE_DECREASE_DAMAGE_KEY`，不进记录流），墨因此只能从这里读；体力是公开事实，
            # 不按视角过滤。排播 / 画面不在本票（票 02 / 03）。
            "life_loss_events": life_loss_events_after(
                window,
                after=after,
                state=session.engine.state,
                events=session.engine.life_loss_events,
            ),
            # immune-fx 票 02：免疫伤害事实是**第五条派生通道**，与前四条同姿态——事实来源是
            # 引擎的只增缓冲 `Engine.damage_prevented_events`，共用同一个 `after` 游标 ⇒ 轮询
            # 不重复下发。记录面里被免疫的伤害**什么都不留**（没有 `hp_change`、没有
            # `damage_events`），"这一下挡下来了"只能从这里读。三格：seq / source / target
            # ——不区分技能、不带伤害值（用户裁定 Q4 / Q6）。排播 / 画面不在本票（由 UI agent 接）。
            "prevented_events": damage_prevented_events_after(
                window,
                after=after,
                state=session.engine.state,
                events=session.engine.damage_prevented_events,
            ),
            # mo-caozhi 票 01 / FW02：**私有**的「区域中指定牌不足，获取失败」提示（F1）。
            # 与前五条派生通道同一游标，但**按查看者过滤**：只发 `seat == human_seat` 的那几条
            # （没有人类查看者 ⇒ 一条都不发）。它不是记录流的一部分、不进日志、不阻塞提交，
            # 客户端按 `notice_id` 去重并 2 秒渐淡。
            "notices": notices_after(
                window,
                after=after,
                state=session.engine.state,
                notices=session.engine.card_notices,
                viewer=session.human_seat,
            ),
            # 显示事实（ui-live-refresh 票 02）：派生显示字段的**逐步骤**取值，与
            # `damage_events` 同姿态不进记录流。投递游标是**计数**（`display_seq`），
            # 因为一条事实可以不伴随任何新记录——用记录序号当游标会既重发又漏发。
            #
            # **首屏（`after < 0`）一条都不发**：那一份视图就是基线，开局期间的采样值
            # 全部已经在载荷里；发出去只会让客户端在回放流里重放一遍"本来就是现状"的
            # 事实（表体白重建一次，`票01T3` 一类"这类记录不该重建"的判据因此翻红）。
            "display_facts": (
                session.display_facts_after(display_after) if after >= 0 else []
            ),
            "display_seq": session.display_cursor(),
            "session_log": [entry.as_dict() for entry in session.logs_after(logs_after)],
        }
        # 开局底稿（table-ux-overhaul 票 14）：**发牌前**那一帧的权威快照，只在
        # `after < 0`（首屏 / 建局那一次）随载荷下发。它不是记录流的一部分（不进
        # `records`、不是 delta），回放单独喂记录流时逐字节不受影响；前端拿它当开局批的
        # 回放底稿，不再从 post-init 快照倒推。其余批**不带这个键**（不是 `null`）。
        if after < 0:
            payload["setup"] = session.setup
        return payload

    # -- 叙事增量缓存（票 01） -----------------------------------------------

    def _narrative(
        self, session: Session, batch: RecordWindow, after: int
    ) -> list[dict[str, Any]]:
        """本批的叙事条目（票 01：只派生**新增的那一段**，不再整份重建再过滤）。

        缓存挂在会话自己身上（``Session.narrative_cursor``）：随会话一起建、一起丢，既不
        需要第二张注册表，也不会在回收会话时漏掉。首见 / 键（查看者·阵容·内容包）变了
        才喂**整条**记录流（保住轮次 / 阶段 / 亮牌帧这些跨批上下文），之后只喂尾部窗口。
        """
        cursor = session.narrative_cursor
        # 票 08：事件流也吃引擎的**技能发动缓冲**（锁定技 / 强制段 / 转化技在记录流里没有
        # `ActivateSkill`，旧事件流因此整段没有"发动【X】"行）。缓冲只增，游标按**发动号**
        # 去重，传全量即可。
        #
        # 用户 2026-12-13：**排队面**（多候选面）上点中的技能还能在它自己的流程里取消 ⇒
        # 记录流那条已接受的 `ActivateSkill` 不算"发动"，一并把那些询问的 seq 交给生成器；
        # 真发动由引擎在效果真的开跑时补记的那一条出行（取消掉的一条都不出）。
        activations = session.engine.skill_activations
        if not isinstance(cursor, NarrativeCursor) or not cursor.accepts(
            viewer=session.human_seat,
            heroes=session.hero_assignments,
            pack_id=session.pack.pack_id,
        ):
            cursor = NarrativeCursor(
                viewer=session.human_seat,
                heroes=session.hero_assignments,
                pack_id=session.pack.pack_id,
            )
            cursor.extend(
                batch.records,
                activations=activations,
                queue_face_queries=session.engine.queue_face_queries,
            )
            session.narrative_cursor = cursor
        else:
            cursor.extend(
                batch.tail,
                activations=activations,
                queue_face_queries=session.engine.queue_face_queries,
            )
        return cursor.entries_after(after)

    # -- 应答 ---------------------------------------------------------------

    def answer(
        self,
        session: Session,
        body: dict[str, Any],
        *,
        after: int,
        logs_after: int,
        display_after: int = 0,
    ) -> dict[str, Any]:
        from sgs.state import parse_action

        raw = body.get("action")
        try:
            action = parse_action(raw)
        except Exception as error:  # pydantic ValidationError：结构非法
            raise ValueError(f"应答结构非法：{error}") from error
        # 2026-12-15：三段计时（只读探针，进 runs 目录的 perf.jsonl，不妨碍 --quiet）。
        # 用户实机读数：POST 91 次 / 16.0s / 单次最大 2534ms（拼点佯解）——到底是
        # 落这一步、推 AI、还是投影慢，不量出来就只能猜。
        _t0 = time.monotonic()
        paused = session.submit_answer(action)
        _t1 = time.monotonic()
        self.advance_clock(session, drive=not paused)
        _t2 = time.monotonic()
        out = self.view(
            session, after=after, logs_after=logs_after, display_after=display_after
        )
        _t3 = time.monotonic()
        self.perf_note(
            kind="answer",
            session=str(getattr(session, "session_id", "")),
            pending=bool(paused),
            submit_ms=round((_t1 - _t0) * 1000, 1),
            drive_ms=round((_t2 - _t1) * 1000, 1),
            view_ms=round((_t3 - _t2) * 1000, 1),
            total_ms=round((_t3 - _t0) * 1000, 1),
        )
        return out

    # -- 步骤预览（票 11：只读） ---------------------------------------------

    def preview(self, session: Session, body: dict[str, Any]) -> dict[str, Any]:
        """**只读**预览：这一步此刻的候选 / 还能点哪些槽位（票 11 落清单步，票 15 扩选牌面）。

        两种形状、同一份纪律：

        - **预发动清单一步**（body 带 ``skill_id`` + ``answers``）⇒ :meth:`_manifest_preview`。
          读的是与校验器**同一份**池 / 界回调（:func:`sgs.skills.flow.preview_step` 复用
          ``_with_answers`` + ``_seat_bounds`` / ``_resolve_options`` / ``_card_options``），
          故"预览说能点"与"提交会被接受"不可能各说一套。
        - **选牌面**（body 只带 ``picks``）⇒ :meth:`_pick_preview`：自家手牌面上"还要点哪
          几张才凑得出合法答案"由引擎的选牌枚举器现算，前端只读 ``disabled``。

        **只读全停**：不建询问、不写记录、不耗序号、不搬牌、不抽随机数（与
        :meth:`Engine.respond_candidates` 同一条纪律），也不碰 ``view()`` / 投影 / 快照
        ——预览是"每变一次选择问一次"的热路径，票面的性能底线就落在这条上。

        ``answers_seq`` 对不上当前挂起 ⇒ :class:`StaleAnswer`（409，与 ``/answer`` 同形：
        服务端唯一承认的"当前询问"仍是那一个）。**不**走 :meth:`advance_clock`：预览不能
        触发超时代答（那会改状态），只打一次"最后访问"戳（会话回收的判据）。
        """
        pending = session.pending
        answers_seq = body.get("answers_seq")
        if pending is None or answers_seq != pending.seq:
            raise StaleAnswer(pending, human_seat=session.human_seat)
        if "picks" in body:
            return self._pick_preview(session, body)
        return self._manifest_preview(session, body)

    def _manifest_preview(self, session: Session, body: dict[str, Any]) -> dict[str, Any]:
        """预发动清单**一步**的现算候选：能点谁 / 能不能进下一步 / 能不能提交（票 11）。

        行为与回包字段自票 11 起**逐字不变**（票 15 只把 ``preview`` 拆成两档，没动这一档）。
        """
        from sgs.skills import preview_activation

        pending = session.pending
        skill_id = body.get("skill_id")
        if not isinstance(skill_id, str) or not skill_id:
            raise ValueError("预览请求缺 skill_id")
        steps = issued_manifest(pending, skill_id)
        if not steps:
            raise ValueError(f"技能 {skill_id} 不在这次询问下发的预发动清单里")
        answers = _preview_answers(body.get("answers"))
        engine = session.engine
        # 承载上下文与校验器**同一条取法**（栈顶优先，帧外时机退回那一次的承载帧）：
        # 池回调读的帧必须与复合动作提交时那份一致，否则预览与裁决会各说一套。
        frame = engine.stack.top if engine.stack else engine.activation_frame
        try:
            preview = preview_activation(
                engine.state,
                pending.actor,
                skill_id,
                answers,
                steps,
                timing=pending.timing,
                frame=frame,
            )
        except KeyError as error:
            # 池回调要帧上下文而这一问没有 / 提供步给了不在池里的牌 id：都是"这份载荷此刻
            # 算不出来"⇒ 结构非法（400）。**不能**漏成 KeyError——那会被 `do_POST` 的
            # "未知会话"分支接走，回一个与真相无关的 404。
            raise ValueError(f"预览算不出这一步的候选：{error}") from error
        session.touch(time.monotonic())
        return {
            "cursor": preview.cursor,
            "kind": preview.kind,
            "options": list(preview.options),
            "disabled": list(preview.disabled),
            "can_advance": preview.can_advance,
            "can_submit": preview.can_submit,
            "next": preview.next,
        }

    def _pick_preview(self, session: Session, body: dict[str, Any]) -> dict[str, Any]:
        """选牌面**此刻还能点哪些槽位**（table-ux-overhaul 票 15；body 只带 ``picks``）。

        判据**不是**另一条规则：它读 :func:`sgs.effects.pick_completions`——与候选生成
        同一个枚举器（`effects/actions.py:select_card_picks`）——回答"给定已选的这几张，
        哪些槽位还出现在某个**合法补全**里"。故"预览说点得动"与"候选里真有那条"不可能
        各说一套：`max_per_suit` 这类候选生成期的收窄因此自动同源，前端不再自己数花色。

        三个字段：

        - ``disabled`` = 不在任何含当前 picks 的补全里的槽位。**已选的除外**：再点一下是
          取消，把它锁死会让玩家退不出这一组（服务端自己的候选也从不排除"再点一次"）。
        - ``can_submit`` = 当前 picks **本身**就是一条合法答案（= 提交会被接受）。
        - ``can_advance`` = 还补得下去（``False`` = 这组选择已是死路，得先退一张）。

        与 :meth:`_manifest_preview` 同一条只读纪律：不建询问、不写记录、不耗序号、
        不搬牌、不抽随机数，也不碰 ``view()`` / 投影 / 快照。
        """
        from sgs.effects import pick_completions

        pending = session.pending
        if str(getattr(pending, "kind", "")) != "SELECT_CARDS":
            raise ValueError("这一问不是选牌面，不能问选牌预览")
        if int(pending.actor) != int(session.human_seat):
            raise ValueError("选牌预览只服务应答者本人的选牌面")
        skill_id = body.get("skill_id")
        if isinstance(skill_id, str) and skill_id:
            # 两种形状各有各的必需键。混着发会让"缺 skill_id"与"缺 picks"两条 400 互相
            # 掩盖，前端也就分不清自己问的是哪一种。
            raise ValueError("选牌预览的载荷不带 skill_id（那是预发动清单预览的形状）")
        slots = tuple(getattr(pending, "slots", ()) or ())
        picks = _pick_slots(body.get("picks"), len(slots))
        completions = pick_completions(slots, pending.spec, picks)
        reachable = {index for combo in completions for index in combo}
        session.touch(time.monotonic())
        return {
            "disabled": [
                f"slot:{index}"
                for index in range(len(slots))
                if index not in picks and index not in reachable
            ],
            "can_submit": picks in completions,
            "can_advance": bool(completions),
        }

    # -- 终局落盘 -----------------------------------------------------------

    def save_if_finished(self, session: Session) -> Path | None:
        """终局后**只写一次**；已写过就不再写。

        幂等键取**写出的路径**而不是 ``session_id``——同一进程里可能有多个服务实例
        （测试就同时跑两个），而 ``session_id`` 是**每个注册表各自**从 ``s1`` 起编号的，
        用它当键会让两个服务互相顶掉对方的"已保存"标记。
        """
        if not session.finished or session.abandoned:
            # 被放弃的战斗**不留录像**（票 04 §4.3）：``suspend`` 之后这一局可能已经
            # 打到了终局（另一个标签推进的），但它不是玩家打完的那一局。
            return None
        key = f"{self.runs_dir.resolve()}::{session.session_id}"
        if key in _SAVED:
            return None
        path = save_run(self.runs_dir, session)
        _SAVED.add(key)
        # perf-web 票 01：落盘成功才回收——**先保住文件、再丢内存**。按"落盘先后"记序，
        # 不按创建序：两局并行时先创建的那局可能后结束，按创建序会把它误当成"旧的"回收。
        self._finished_order.append(session.session_id)
        self._prune_finished()
        return path

    def _prune_finished(self) -> None:
        """回收较旧的已终局会话：保留最近 :data:`KEEP_FINISHED_SESSIONS` 局 + 全部未终局。"""
        while len(self._finished_order) > KEEP_FINISHED_SESSIONS:
            oldest = self._finished_order.pop(0)
            self._drop_session(oldest)

    def _prune_abandoned(self, now: float) -> None:
        """回收"久未访问且未终局"的会话：保留最近 :data:`KEEP_LIVE_SESSIONS` 局（票 01）。

        "最近"按 :attr:`Session.last_access`（GET / answer / create 三条入口都会打戳）：
        最近那几局**永不**按空闲回收——同一进程里可能还有页面在轮询；更旧的局只有空闲超过
        :data:`ABANDONED_SESSION_SECONDS` 才收。未落盘的**已终局**会话不在本函数的回收面内
        （它们马上会被 :meth:`save_if_finished` 写成文件，丢了就真丢了）。
        """
        live = [session for session in self.sessions.values() if not session.finished]
        if len(live) <= KEEP_LIVE_SESSIONS:
            return
        live.sort(key=lambda session: session.last_access, reverse=True)
        for session in live[KEEP_LIVE_SESSIONS:]:
            if not session.last_access:  # 直接构造、没打过戳的会话：无从判"久未访问"
                continue
            if now - session.last_access < ABANDONED_SESSION_SECONDS:
                continue
            self._drop_session(session.session_id)

    def _drop_session(self, session_id: str) -> None:
        """把一局从内存里摘掉（会话本身带着自己的叙事缓存，故这里只有一张表要清）。"""
        self.sessions.pop(session_id, None)


class _Handler(BaseHTTPRequestHandler):
    """每个请求一个实例（``http.server`` 的约定）；状态都在 :class:`GameRegistry` 里。"""

    registry: GameRegistry
    quiet: bool = False
    server_version = "sgs-web/0.1"

    # -- 工具 ---------------------------------------------------------------

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_body(
        self,
        body: bytes,
        content_type: str,
        cache_control: str,
        etag: str | None = None,
    ) -> None:
        """一条命中响应的公共形状（`/art/` 与静态资源共用）：类型 / 长度 / 缓存口径。

        ``etag`` 给了就按**条件请求**处理（用户 2026-12-04 第 4 条）：``If-None-Match``
        命中 ⇒ **304 + 零字节**，浏览器直接吃本地副本；否则把 ETag 发回去，下一次刷新就
        能命中。静态脚本 / 样式因此不再"每次刷新重下 20 份"（原来一律 ``no-store``）。
        文件一改 mtime / 长度就变 ⇒ 立刻生效，不会出现"改了没反应"。
        """
        if etag is not None and self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        if etag is not None:
            self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"请求体不是合法 JSON：{error}") from error
        if not isinstance(parsed, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return parsed

    def _after(self, query: dict[str, list[str]]) -> int:
        return int(query.get("after", ["-1"])[0])

    def _logs_after(self, query: dict[str, list[str]]) -> int:
        return int(query.get("logs", ["0"])[0])

    def _display_after(self, query: dict[str, list[str]]) -> int:
        """显示事实的**投递计数**游标（`display_seq`；缺省 0 = 还没投递过任何一条）。"""
        return int(query.get("display", ["0"])[0])

    def _arm_seq(self, query: dict[str, list[str]]) -> int | None:
        """`arm=<pending_seq>`（票 05 / R13）：缺省 `None` = 这一趟不重打起点。

        非整数 ⇒ `ValueError`（HTTP 400，与 `after` 同一条口径）：宁可让坏客户端报错，
        也不静默把一次重打戳吞掉（那正是"面板一出现就被代答"的来源）。
        """
        raw = query.get("arm", [None])[0]
        return None if raw is None else int(raw)

    def _paused_ms(self, query: dict[str, list[str]]) -> float | None:
        """`paused_ms=<毫秒>`（票 05 / R14）：缺省 `None` = 没有离开过牌桌。

        只认**非负有限**值（负数 / `nan` / `inf` 都是坏报文 ⇒ 400）；上限不设限——客户端
        诚实上报是这条通道的已知边界（spec §6），服务端不替它编一个"合理上限"。
        """
        raw = query.get("paused_ms", [None])[0]
        if raw is None:
            return None
        value = float(raw)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"paused_ms 必须是非负有限毫秒数：{raw!r}")
        return value

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - 基类签名
        """把访问日志压到一行（结构化侧车日志在会话里，不在这里）。

        ``quiet=True``（``serve.py --quiet``）时**整条丢弃**：后台验收任务把服务输出
        收进日志时，逐请求的 GET 行没有任何信息量，只会把真正的启动 / 报错行淹掉。
        """
        if self.quiet:
            return
        print(f"[sgs-web] {self.address_string()} {format % args}", flush=True)

    # -- 路由 ---------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - 基类签名
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/api/runs":
                self._send_json(200, {"runs": list_runs(self.registry.runs_dir)})
                return
            if parsed.path == "/api/heroes":
                self._send_json(
                    200, {"heroes": hero_catalog(self.registry.skill_text_overlay())}
                )
                return
            if parsed.path == "/api/skill-catalog":
                # M7 票 01：只读、无参数、无副作用（拼装全在 `sgs_web.skill_catalog`）。
                # M8 票 13：回包多一栏非武将技能显示名（遗物 + 副本全局技能）；全局技能取
                # **编辑器读的那份库**（用户库优先、缺省内置库）——与技能选择器同一个库，
                # 语义坏库仍能读到名字（编辑器档），229 行一个字节不动。
                self._script(
                    lambda: skill_catalog_payload(
                        self.registry.editor.library().global_skills
                    )
                )
                return
            if parsed.path == "/api/hero-catalog":
                # M7 打磨后续：编辑器「初始角色」选择器的武将目录。与 `/api/heroes` 的差别只有
                # 一处——**不看** `enabled`（剧本 roster 校验就是跨全部武将表），拼装全在
                # `sgs_web.hero_catalog`。
                self._send_json(200, {"heroes": hero_catalog_rows()})
                return
            if parsed.path == "/api/portraits":
                # hero-portraits 票 01：**不缓存**（`portrait_index` 每次现扫）——用户手编
                # `作者.txt` 后刷新即生效。立绘本体的长缓存走 `/art/` 的 max-age。
                self._send_json(200, {"heroes": portrait_index()})
                return
            if parsed.path == "/api/skill_voices":
                # skills-voice 票 03：与 `/api/portraits` 同一姿态——**不缓存**、每次现扫
                # `voice/` 目录树。用户丢一个 mp3 刷新即生效，不跑工具、不重启。
                self._send_json(200, {"heroes": voice_index()})
                return
            if parsed.path == "/api/hero-presets":
                self._send_json(200, {"presets": self.registry.hero_presets()})
                return
            if parsed.path == "/api/hero-crops":
                # 用户 2026-12-04 第 3 条：特写调参落服务端（`state/hero-crops.json`），
                # 换端口 / 重启不丢。响应就是**裸表**（键 = 显示名称），前端直接合并。
                self._send_json(200, self.registry.hero_crops())
                return
            if parsed.path == "/api/prompts":
                # bug-batch 票 14 / R15：游戏内文案覆盖层落服务端（`state/prompts-overlay.json`），
                # 换端口 / 重启不丢。与 `/api/hero-crops` 同一形状：响应就是**裸表**。
                self._send_json(200, self.registry.prompts_overlay())
                return
            if parsed.path == "/api/skill-texts":
                # skill-detail-ux 票 02 / spec §2.6：技能与术语的文案覆盖层落服务端
                # （`<state_dir>/skill-text-overlay.json`），与 `/api/prompts` 同一姿态：
                # 响应就是**裸覆盖层**（`{"skills": {...}, "terms": {...}}`）。
                self._send_json(200, self.registry.skill_text_overlay())
                return
            if parsed.path == "/api/decks":
                self._send_json(200, {"decks": deck_catalog()})
                return
            if parsed.path == "/api/script-save":
                self._send_json(200, self.registry.script.save_payload())
                return
            if parsed.path == "/api/script-values":
                # M7 票 02：只读；缺省 slot = active，越界 / 非整数 ⇒ 400（`_script` 映射）。
                raw_slot = query.get("slot", [None])[0]
                self._script(
                    lambda: self.registry.script.values_payload(
                        slot=_value_slot_query(raw_slot)
                    )
                )
                return
            if parsed.path == "/api/script-library" or parsed.path.startswith(
                "/api/script-library/"
            ):
                self._library_route("GET", parsed.path, query, {})
                return
            if parsed.path.startswith("/api/script-runs/"):
                rest = parsed.path[len("/api/script-runs/") :]
                if rest and "/" not in rest:
                    self._script(lambda: self.registry.script.view(rest))
                    return
                self._send_json(404, {"error": "未知路径"})
                return
            if parsed.path.startswith("/api/runs/"):
                name = parsed.path[len("/api/runs/") :]
                self._send_json(200, load_run(self.registry.runs_dir, name))
                return
            if parsed.path.startswith("/api/sessions/"):
                # 一次取增量 = 一个原子步骤（settle-opening-race 票 01）：读会话 → 推进 /
                # 超时代答 → 落盘 → 出视图都在 `request_scope` 里；响应体在锁外发。
                with self.registry.request_scope():
                    session = self.registry.get(parsed.path[len("/api/sessions/") :])
                    # 询问时限的两个接入层校正（bug-batch 票 05）：都必须在
                    # `advance_clock` 的**超时判定之前**——先代答再校正就等于没校正。
                    # 两个参数先全部校验完（坏报文 ⇒ 400 时一个字节都没改），再按
                    # 先补离开时长（冻结）、后按"面板已上屏"重打起点（后者更新）的顺序落。
                    paused_ms = self._paused_ms(query)
                    arm_seq = self._arm_seq(query)
                    self.registry.pause_clock(session, paused_ms)
                    self.registry.arm_clock(session, arm_seq)
                    # 带 `arm` 的这一趟**不驱动引擎**：它回答的是"这一问已上屏"，推进一步
                    # 没有意义（真客户端这时本来就停在那一问上；状态不同步时更不该白跑一批）。
                    self.registry.advance_clock(session, drive=arm_seq is None)
                    self.registry.save_if_finished(session)
                    payload = self.registry.view(
                        session,
                        after=self._after(query),
                        logs_after=self._logs_after(query),
                        display_after=self._display_after(query),
                    )
                self._send_json(200, payload)
                return
        except KeyError:
            self._send_json(404, {"error": "未知会话"})
            return
        except (ValueError, OSError) as error:
            self._send_json(400, {"error": str(error)})
            return
        if parsed.path.startswith("/art/"):
            # 立绘**不**走 `_serve_static`：那条路的缺文件会回落 index.html（见 `_serve_art`）。
            self._serve_art(parsed.path)
            return
        self._serve_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802 - 基类签名
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        try:
            body = self._read_body()
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        try:
            if parsed.path == "/api/hero-presets":
                self._send_json(200, {"presets": self.registry.save_hero_presets(body)})
                return
            if parsed.path == "/api/prompts":
                # bug-batch 票 14 / R15：「一键保存」的写入口。整表覆盖；坏报文 ⇒ 400 且
                # 一个字节都不写，成功则回**落盘后**的表（前端拿它当"服务端已认下的那份"）。
                self._send_json(200, self.registry.save_prompts_overlay(body))
                return
            if parsed.path == "/api/skill-texts":
                # skill-detail-ux 票 02 / spec §2.6：技能 / 术语文案的「保存」写入口。整表
                # 覆盖（前端 GET 当前表 → 改这一条 → 整表 POST）；坏报文 ⇒ 400 且一个字节
                # 都不写，成功回**落盘后**的表。
                self._send_json(200, self.registry.save_skill_text_overlay(body))
                return
            if parsed.path == "/api/script-roster":
                self._script(lambda: self.registry.script.roster(body))
                return
            if parsed.path == "/api/script-values/preset":
                # M7 票 02：全量生效表 → 差异 → 原子写 + active = slot；存档存在 ⇒ 409。
                self._script(lambda: self.registry.script.save_values_preset(body))
                return
            if parsed.path == "/api/script-library" or parsed.path.startswith(
                "/api/script-library/"
            ):
                self._library_route("POST", parsed.path, query, body)
                return
            if parsed.path == "/api/script-save/restore":
                self._script(self.registry.script.restore)
                return
            if parsed.path == "/api/script-runs":
                self._script(lambda: self.registry.script.create_run(body))
                return
            if parsed.path.startswith("/api/script-runs/"):
                self._script_run_post(parsed.path, body)
                return
            if parsed.path == "/api/doudizhu/draft":
                # doudizhu 票 09 / spec §3.2 第 1 拍：只抽签、**不建局**（返回含种子）。
                self._send_json(200, self.registry.doudizhu_draft(body))
                return
            if parsed.path == "/api/sessions":
                session = self.registry.create(body)
                self._send_json(200, self.registry.view(session, after=-1, logs_after=0))
                return
            if parsed.path.startswith("/api/sessions/") and parsed.path.endswith("/preview"):
                session_id = parsed.path[len("/api/sessions/") : -len("/preview")]
                with self.registry.request_scope():
                    payload = self.registry.preview(self.registry.get(session_id), body)
                self._send_json(200, payload)
                return
            if parsed.path.startswith("/api/sessions/") and parsed.path.endswith("/answer"):
                session_id = parsed.path[len("/api/sessions/") : -len("/answer")]
                # 提交与在飞的取增量是同一对风险（settleOpening 60 s 偶发的第二面）：
                # 两条都会推进引擎，故与 GET 走同一把请求锁。
                with self.registry.request_scope():
                    session = self.registry.get(session_id)
                    payload = self.registry.answer(
                        session,
                        body,
                        after=self._after(query),
                        logs_after=self._logs_after(query),
                        display_after=self._display_after(query),
                    )
                    self.registry.save_if_finished(session)
                self._send_json(200, payload)
                return
        except KeyError:
            self._send_json(404, {"error": "未知会话"})
            return
        except StaleAnswer as error:
            # 这份"当前挂起"是给人看的：查看者（这个会话的人类座位）随异常带出来，才能判
            # "该不该带观看来的牌面"（票 15 私密观看 / 评审 finding ①）。
            self._send_json(
                409,
                {
                    "error": str(error),
                    "pending": (
                        pending_payload(error.pending, human_seat=error.human_seat)
                        if error.pending is not None
                        else None
                    ),
                },
            )
            return
        except IllegalActionError as error:
            self._send_json(400, {"error": str(error), "reason_code": error.reason_code})
            return
        except DataLoadError as error:
            # 未知牌堆档位等加载期错误：400。建局是"先加载内容包、后登记会话"，
            # 故这条路径不会留下半局（D15 的"结构非法不改状态"同理）。
            self._send_json(400, {"error": str(error)})
            return
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        self._send_json(404, {"error": "未知路径"})

    # -- 剧本模式（M7 票 19） ------------------------------------------------

    def _script(self, work: Any) -> None:
        """跑一个剧本模式的端点并把结果发出去：**三种错误语义在这里映射成状态码**。

        400 = 结构非法 / 规则拒绝（带 ``rule_id`` + ``loc``）、404 = 寻址不到（没有存档 /
        没有这一轮 / 没有这个会话）、409 = ``expected_revision`` 对不上或存档此刻读不动
        （体里带当前 ``revision`` 与摘要，票 04 §4）。坏内容包 / 坏剧本库同样是 400。
        """
        try:
            self._send_json(200, work())
        except ScriptHttpError as error:
            self._send_json(error.status, error.payload)
        except SaveConflict as error:
            self._send_json(409, error.payload)
        except ScriptError as error:
            self._send_json(
                400,
                {"error": str(error), "rule_id": error.rule_id, "loc": error.loc},
            )
        except DataLoadError as error:
            self._send_json(400, {"error": str(error)})
        except KeyError as error:
            # 会话句柄不在表里（被回收 / 被作废 / id 打错）：与 ``/api/sessions`` 同一条 404。
            self._send_json(404, {"error": f"未知会话：{error.args[0] if error.args else ''}"})
        except (ValueError, OSError) as error:
            self._send_json(400, {"error": str(error)})

    def _script_run_post(self, path: str, body: dict[str, Any]) -> None:
        """``POST /api/script-runs/<id>/{resume,settle,purchase,suspend}`` 与 ``…/nodes/<node_id>``。"""
        segments = path[len("/api/script-runs/") :].split("/")
        registry = self.registry
        if len(segments) == 2 and segments[1] == "resume":
            self._script(lambda: registry.script.resume(segments[0]))
            return
        if len(segments) == 2 and segments[1] == "settle":
            self._script(lambda: registry.script.settle(segments[0], body))
            return
        if len(segments) == 2 and segments[1] == "purchase":
            self._script(lambda: registry.script.purchase(segments[0], body))
            return
        if len(segments) == 2 and segments[1] == "suspend":
            self._script(lambda: registry.script.suspend(segments[0]))
            return
        if len(segments) == 3 and segments[1] == "nodes":
            self._script(
                lambda: registry.script.enter(segments[0], segments[2], body)
            )
            return
        self._send_json(404, {"error": "未知路径"})

    # -- 剧本编辑器（M7 票 24） ----------------------------------------------

    def _library_route(
        self, method: str, path: str, query: dict[str, list[str]], body: dict[str, Any]
    ) -> None:
        """``/api/script-library…`` 的路径解析：资源 → 库的哪一张表 / 哪一层归属。

        路径形状（票 24 的端点清单；票 25 直接按它调）：

        - ``/api/script-library``：GET 整库（含 ``revision`` 与面板）+ PUT 整库写回；
        - ``/api/script-library/validate``：POST 候选库的错误清单（缺省 = 当前库）；
        - ``/api/script-library/import-builtin``：POST 把内置库克隆进用户库（id 重写）；
        - ``/api/script-library/<表>[/<id>[/{clone,rename,references}]]``：六个共享表 + ``scripts``；
        - ``/api/script-library/scripts/<sid>/layers[/<lid>[/nodes/<nid>|/edges/<from>/<to>]]``：
          剧本**归属**的大节 / 节点 / 边（``clone`` / ``rename`` / 解除连线都在这条路上）；
        - ``/api/script-library/rooms/<rid>/battle[/{allies,enemies}[/<index>]]``：战斗与座位。

        写端点的 ``expected_revision`` 走请求体（DELETE 走查询串），语义与
        ``/api/script-save`` 同一套：400 结构非法、404 寻址不到、409 revision 过期 / id 已存在。
        """
        editor = self.registry.editor
        rest = [part for part in path[len("/api/script-library") :].split("/") if part]
        if not rest:
            if method == "GET":
                self._script(editor.catalog)
            elif method == "PUT":
                self._script(lambda: editor.replace(body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        if rest == ["validate"] and method == "POST":
            self._script(lambda: editor.validate(body))
            return
        if rest == ["import-builtin"] and method == "POST":
            self._script(lambda: editor.import_builtin(body))
            return
        if len(rest) >= 3 and rest[0] == "scripts" and rest[2] == "layers":
            self._library_layers(method, rest[1], rest[3:], body)
            return
        if len(rest) >= 3 and rest[0] == "rooms" and rest[2] == "battle":
            self._library_battle(method, rest[1], rest[3:], body)
            return
        self._library_entities(method, rest, body)

    def _library_entities(
        self, method: str, rest: list[str], body: dict[str, Any]
    ) -> None:
        """``/<表>[/<id>[/{clone,rename,references}]]``：CRUD / 另存为副本 / 重命名 / 查引用点。"""
        editor = self.registry.editor
        kind = rest[0]
        if kind not in LIBRARY_TABLES:
            self._send_json(404, {"error": f"未知资源：{kind}"})
            return
        if len(rest) == 1:
            if method == "GET":
                self._script(lambda: editor.list_entities(kind))
            elif method == "POST":
                self._script(lambda: editor.create_entity(kind, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        ident = rest[1]
        if len(rest) == 2:
            if method == "GET":
                self._script(lambda: editor.get_entity(kind, ident))
            elif method == "PUT":
                self._script(lambda: editor.update_entity(kind, ident, body))
            elif method == "DELETE":
                self._script(lambda: editor.delete_entity(kind, ident, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        if len(rest) == 3 and method == "GET" and rest[2] == "references":
            self._script(lambda: editor.references(kind, ident))
            return
        if len(rest) == 3 and method == "POST":
            if rest[2] == "clone":
                self._script(lambda: editor.clone_entity(kind, ident, body))
                return
            if rest[2] == "rename":
                self._script(lambda: editor.rename_entity(kind, ident, body))
                return
        self._send_json(404, {"error": "未知路径"})

    def _library_layers(
        self, method: str, script_id: str, tail: list[str], body: dict[str, Any]
    ) -> None:
        """``scripts/<sid>/layers…``：大节 / 节点 / 边（都是剧本**归属**的）。"""
        editor = self.registry.editor
        if not tail:
            if method == "GET":
                self._script(lambda: editor.list_layers(script_id))
            elif method == "POST":
                self._script(lambda: editor.create_layer(script_id, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        layer_id = tail[0]
        if len(tail) == 1:
            if method == "GET":
                self._script(lambda: editor.get_layer(script_id, layer_id))
            elif method == "PUT":
                self._script(lambda: editor.update_layer(script_id, layer_id, body))
            elif method == "DELETE":
                self._script(lambda: editor.delete_layer(script_id, layer_id, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        if len(tail) == 2 and method == "POST":
            if tail[1] == "clone":
                self._script(lambda: editor.clone_layer(script_id, layer_id, body))
                return
            if tail[1] == "rename":
                self._script(lambda: editor.rename_layer(script_id, layer_id, body))
                return
        if tail[1] == "nodes":
            self._library_nodes(method, script_id, layer_id, tail[2:], body)
            return
        if tail[1] == "edges":
            self._library_edges(method, script_id, layer_id, tail[2:], body)
            return
        self._send_json(404, {"error": "未知路径"})

    def _library_nodes(
        self, method: str, script_id: str, layer_id: str, tail: list[str], body: dict[str, Any]
    ) -> None:
        editor = self.registry.editor
        if not tail:
            if method == "GET":
                self._script(lambda: editor.list_nodes(script_id, layer_id))
            elif method == "POST":
                self._script(lambda: editor.create_node(script_id, layer_id, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        node_id = tail[0]
        if len(tail) == 1:
            if method == "GET":
                self._script(lambda: editor.get_node(script_id, layer_id, node_id))
            elif method == "PUT":
                self._script(lambda: editor.update_node(script_id, layer_id, node_id, body))
            elif method == "DELETE":
                self._script(lambda: editor.delete_node(script_id, layer_id, node_id, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        if len(tail) == 2 and method == "POST":
            if tail[1] == "clone":
                self._script(lambda: editor.clone_node(script_id, layer_id, node_id, body))
                return
            if tail[1] == "rename":
                self._script(lambda: editor.rename_node(script_id, layer_id, node_id, body))
                return
        self._send_json(404, {"error": "未知路径"})

    def _library_edges(
        self, method: str, script_id: str, layer_id: str, tail: list[str], body: dict[str, Any]
    ) -> None:
        """边的身份是 ``(from, to)``：删一条 = 解除连线（票 24 的「连线可单独解除」）。"""
        editor = self.registry.editor
        if not tail:
            if method == "GET":
                self._script(lambda: editor.list_edges(script_id, layer_id))
            elif method == "POST":
                self._script(lambda: editor.create_edge(script_id, layer_id, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        if len(tail) == 2:
            source, target = tail
            if method == "GET":
                self._script(lambda: editor.get_edge(script_id, layer_id, source, target))
            elif method == "PUT":
                self._script(
                    lambda: editor.update_edge(script_id, layer_id, source, target, body)
                )
            elif method == "DELETE":
                self._script(
                    lambda: editor.delete_edge(script_id, layer_id, source, target, body)
                )
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        self._send_json(404, {"error": "未知路径"})

    def _library_battle(
        self, method: str, room_id: str, tail: list[str], body: dict[str, Any]
    ) -> None:
        """``rooms/<rid>/battle…``：战斗与两侧座位（战斗是房间的**归属**物）。"""
        editor = self.registry.editor
        if not tail:
            if method == "GET":
                self._script(lambda: editor.get_battle(room_id))
            elif method == "PUT":
                self._script(lambda: editor.set_battle(room_id, body))
            elif method == "DELETE":
                self._script(lambda: editor.delete_battle(room_id, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        side = tail[0]
        if side not in ("allies", "enemies"):
            self._send_json(404, {"error": f"未知座位侧：{side}"})
            return
        if len(tail) == 1:
            if method == "GET":
                self._script(lambda: editor.list_seats(room_id, side))
            elif method == "POST":
                self._script(lambda: editor.create_seat(room_id, side, body))
            else:
                self._send_json(404, {"error": "未知路径"})
            return
        if len(tail) == 2:
            try:
                index = int(tail[1])
            except ValueError as error:
                self._send_json(400, {"error": f"座位下标必须是整数：{tail[1]!r}"})
                return
            if method == "PUT":
                self._script(lambda: editor.update_seat(room_id, side, index, body))
                return
            if method == "DELETE":
                self._script(lambda: editor.delete_seat(room_id, side, index, body))
                return
        self._send_json(404, {"error": "未知路径"})

    def do_PUT(self) -> None:  # noqa: N802 - 基类签名
        parsed = urlparse(self.path)
        try:
            body = self._read_body()
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return
        if parsed.path == "/api/hero-crops":
            # 整表覆盖（用户 2026-12-04 第 3 条）：坏报文 ⇒ 400 且一个字节都不写，
            # 成功则回**落盘后**的表（前端拿它当"服务端已认下的那份"）。
            try:
                self._send_json(200, self.registry.save_hero_crops(body))
            except (ValueError, OSError) as error:
                self._send_json(400, {"error": str(error)})
            return
        if parsed.path == "/api/script-library" or parsed.path.startswith(
            "/api/script-library/"
        ):
            self._library_route("PUT", parsed.path, {}, body)
            return
        if parsed.path.startswith("/api/script-runs/"):
            segments = parsed.path[len("/api/script-runs/") :].split("/")
            if len(segments) == 2 and segments[1] == "backpack":
                self._script(
                    lambda: self.registry.script.backpack(segments[0], body)
                )
                return
        self._send_json(404, {"error": "未知路径"})

    def do_DELETE(self) -> None:  # noqa: N802 - 基类签名
        """``DELETE /api/script-save?expected_revision=N``：放弃存档（票 04 §6）。

        ``expected_revision`` 走查询串而不是请求体：DELETE 带体在 stdlib 与代理上都不算
        干净；坏档没有 revision 可对，故它是**可选**的（只在 ``ok`` 一态校验）。
        """
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path.startswith("/api/script-library"):
            # DELETE 的 expected_revision 走查询串（与 DELETE /api/script-save 同一姿态：
            # stdlib 与代理对带体的 DELETE 都不算干净）。
            revision = query.get("expected_revision", [None])[0]
            body = {} if revision is None else {"expected_revision": revision}
            self._library_route("DELETE", parsed.path, query, body)
            return
        if parsed.path == "/api/script-save":
            raw = query.get("expected_revision", [None])[0]
            try:
                expected = None if raw in (None, "") else int(raw)
            except (TypeError, ValueError):
                self._send_json(400, {"error": f"expected_revision 必须是整数：{raw!r}"})
                return
            self._script(
                lambda: self.registry.script.discard(expected_revision=expected)
            )
            return
        self._send_json(404, {"error": "未知路径"})

    # -- 静态资源 -----------------------------------------------------------

    def _serve_art(self, path: str) -> None:
        """``GET /art/<相对路径>``：立绘根（``pic/portraits/``）里的原图（hero-portraits 票 01）。

        与 :meth:`_serve_static` 的**三处故意不同**：

        1. 缺文件 / 越界 ⇒ **404 + 非 HTML body**，**不回落** ``index.html``——
           SPA 回落会让 ``<img>`` 拿到一份 HTML，静默坏图（本票唯一的行为改判）；
        2. 命中发 ``Cache-Control: public, max-age=86400``（其余静态资源走 "ETag +
           ``max-age=0, must-revalidate``" 的条件请求，见 :meth:`_serve_static`）：
           牌桌每次记录回放都重绘 DOM，不可缓存等于每重绘一次就重下立绘；
        3. MIME 按**魔数**判（:func:`sgs_web.portraits.image_mime` /
            :func:`sgs_web.voice_index.audio_mime`），不看扩展名——资源包
            里有 5 个 ``.jpg`` 实为 PNG 容器；**只发白名单媒体（图片 + 音频）**：
            ``作者.txt`` / ``index.json`` 这些与立绘同树的手编 / 生成期文件也按缺文件回同一个
            JSON 404（否则 ``<img>`` 之外谁按路径猜中就会拿到 200 + 一天的缓存）。
            skills-voice 票 03 起 ``voice/`` 下的 mp3 与立绘走同一条路由（同一棵树、同一套
            越界判据、同一个一天的缓存）。

        越界判据住 :func:`sgs_web.portraits.resolve_portrait`（``unquote`` 之后才判，故
        ``%2e%2e%2f`` 也逃不掉）；立绘根不存在时它同样返回 ``None`` ⇒ 全部 404。
        """
        target = resolve_portrait(unquote(path[len("/art/") :]))
        if target is None:
            self._send_json(404, {"error": "立绘不存在"})
            return
        try:
            body = target.read_bytes()
        except OSError:
            # `resolve_portrait` 只保证"存在"：扫描与读取之间文件被删 / 没权限 / 素材盘
            # 掉线 ⇒ 仍按缺文件回**同一个** JSON 404，别让异常把连接丢掉（`<img>` 拿到
            # 空响应比 404 更难查）。
            self._send_json(404, {"error": "立绘不存在"})
            return
        mime = image_mime(body)
        if mime == "application/octet-stream":
            # 不是图片：再试音频（skills-voice 票 03，`voice/` 与立绘同树）。
            mime = audio_mime(body)
        if mime == "application/octet-stream":
            # 魔数不认识 ⇒ 既不是图片也不是音频（``作者.txt`` / ``index.json``）：回与缺文件
            # 同一个 JSON 404，绝不把文本当媒体缓存一天。
            self._send_json(404, {"error": "立绘不存在"})
            return
        self._send_body(body, mime, "public, max-age=86400")

    def _serve_static(self, path: str) -> None:
        relative = "index.html" if path in ("", "/") else path.lstrip("/")
        target = (STATIC_ROOT / relative).resolve()
        if STATIC_ROOT.resolve() not in target.parents and target != STATIC_ROOT.resolve():
            self._send_json(404, {"error": "越界路径"})
            return
        if not target.is_file():
            # 单页应用：未知的根路径都回落到 index.html（回放页也在这里）。
            target = STATIC_ROOT / "index.html"
            if not target.is_file():
                self._send_json(404, {"error": f"静态资源缺失：{relative}"})
                return
        try:
            body = target.read_bytes()
            info = target.stat()
        except OSError:
            # 与 `_serve_art` 同姿态：`is_file()` 之后仍可能读不动（权限 / 并发删除），
            # 回既有 JSON 404，而不是让异常把连接丢掉。
            self._send_json(404, {"error": f"静态资源缺失：{relative}"})
            return
        # ETag = (mtime, 长度)：改文件立刻换值 ⇒ `max-age=0, must-revalidate` 下每次刷新
        # 都先问一句，没改就 304（不重传字节）。这就是"20 份脚本每次刷新重下"的解法。
        self._send_body(
            body,
            _CONTENT_TYPES.get(target.suffix, "application/octet-stream"),
            "max-age=0, must-revalidate",
            etag=f'"{info.st_mtime_ns:x}-{info.st_size:x}"',
        )


DEFAULT_HOST = "127.0.0.1"
"""缺省只监听回环：单机自用最安全，也不给同网段任何一台机器开门。

WSL2 里浏览器跑在 Windows 那侧时，回环**可能**被 localhost 转发接上，但不保证；
那时候用 ``--host 0.0.0.0`` 让 Windows 走 WSL 的 IP（见 `map.md` §Notes 的"跨 WSL 打开界面"）。
"""


def make_server(
    port: int = DEFAULT_PORT,
    runs_dir: Path | None = None,
    host: str = DEFAULT_HOST,
    quiet: bool = False,
    state_dir: Path | None = None,
) -> ThreadingHTTPServer:
    """造一个已装好路由的 HTTP 服务；``port=0`` 让内核分配（``server_address[1]`` 读回）。

    ``quiet=True`` 把"关访问日志"这件事挂在**绑定后的处理器类**上：``_Handler.log_message``
    只认 ``self.quiet``，故每个请求实例都看得见，不用改 ``ThreadingHTTPServer``。

    ``state_dir`` = **跨进程**的本地状态目录（立绘特写表；缺省仓根 ``state/``）。它与
    ``runs_dir`` 分家是刻意的：验收窗口换 ``--runs-dir`` / 清录像时，用户调好的取景不许丢。
    """
    registry = GameRegistry(runs_dir=runs_dir, state_dir=state_dir)
    handler = type("_BoundHandler", (_Handler,), {"registry": registry, "quiet": quiet})
    server = ThreadingHTTPServer((host, port), handler)
    server.registry = registry  # type: ignore[attr-defined]
    return server


def main(argv: list[str] | None = None) -> int:
    """``python tools/sgs_web/serve.py [--host H] [--port N] [--runs-dir DIR] [--quiet]``。

    启动行（``sgs-web listening on …``）与 ``--quiet`` 无关：它由 ``main`` 打到 stdout，
    后台任务仍照旧从这一行读端口。``--quiet`` 只关**逐请求**的访问日志。
    """
    import argparse

    parser = argparse.ArgumentParser(prog="sgs-web", description="SGS 极简 Web 界面（M4）。")
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"监听地址（缺省 {DEFAULT_HOST}）；想让 WSL 之外的浏览器访问就用 0.0.0.0。",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口；0 = 由内核分配。")
    parser.add_argument(
        "--runs-dir", type=Path, default=DEFAULT_RUNS_DIR, help="录像目录（缺省仓根 runs/）。"
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=DEFAULT_STATE_DIR,
        help="跨进程本地状态目录（立绘特写表；缺省仓根 state/，与 runs/ 分开）。",
    )
    parser.add_argument(
        "--quiet",
        "--no-access-log",
        dest="quiet",
        action="store_true",
        help="不打印逐请求的访问日志（启动行照旧）；后台 / 验收任务用。",
    )
    args = parser.parse_args(argv)

    server = make_server(
        args.port,
        args.runs_dir,
        host=args.host,
        quiet=args.quiet,
        state_dir=args.state_dir,
    )
    host, port = server.server_address[:2]
    print(f"sgs-web listening on http://{host}:{port}/  (runs: {args.runs_dir})", flush=True)
    if host == "0.0.0.0":  # noqa: S104 - 显式选项，不是缺省
        print(
            "提示：0.0.0.0 = 监听全部网卡。WSL 里从 Windows 打开请用 "
            "「在 PowerShell 里跑 wsl hostname -I 拿到的那个 IP」:端口。",
            flush=True,
        )
    elif host in ("127.0.0.1", "localhost", "::1"):
        # 2026-12-13 复盘：缺省值就是回环，而 WSL 的回环转发「可能接上、不保证」——
        # 网页验收时最常见的故障就是"agent 说服务起好了、用户在宿主机打不开"。
        # 打一行反向提示，让下一次别再来回一轮。
        print(
            "提示：当前只监听本机回环（缺省）。WSL 里从 Windows 打不开时改用 "
            "`--host 0.0.0.0`（网页验收一律用它）。",
            flush=True,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover - 入口
    raise SystemExit(main())

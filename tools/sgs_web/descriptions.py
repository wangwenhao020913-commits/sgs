"""描述全文（U1-04b）：独立内容文件 ``descriptions.json`` 的加载与查表。

**为什么单列一份内容文件**：

- 文案是**表现内容**，不是规则数据——它不进 ``src/sgs/`` 的牌名 / 技能定义，也不进
  记录流与录像（金录像因此逐字节不变）；
- 一份文件里同时放**牌名**（键 = :class:`~sgs.data.CardType` 的 ``id``）与
  **技能**（键 = :class:`~sgs.skills.SkillDef` 的 ``skill_id``），界面只需要一个来源；
- 缺条目时**显式**返回 :data:`DESCRIPTION_FALLBACK`（“暂无描述”），不返回空串——
  空串会让界面静默留白，看起来像渲染坏了。

**覆盖**：43 个牌名（标准 32 + 军争 11，M5-01a 起同一内容包）；99 条技能 =
``CATALOG`` 的全部装备技能（22）与武将技能（77，M6 票 15 后）。覆盖由
``tests/test_web.py::test_every_card_name_and_skill_id_has_a_description`` 逐 key 核。

**消费方**：服务端展示层把它并入载荷——:func:`sgs_web.display.card_display` 给每张牌加
``description``，:func:`sgs_web.projection.build_skills` 给每条技能加 ``description``；
前端读取口是 ``static/core.js`` 的 ``cardDescription`` / ``skillDescription``，调用点
在 ``static/interaction.js:cardChip``（牌面悬停）与 ``static/table.js:renderSkills``
（技能悬停），文案不在 JS 里抄第二份。

**裁切规则（ui-one-screen 票 01，spec §8 R7）**：内容文件里的正文后面常跟一段
实现注记（以「本仓」起头、以全角冒号收尾），它是给协作者的，不是给玩家的。裁切口就住在本模块：
:func:`trimmed_description` / :func:`display_skill_description` 是**唯一**实现——
服务端视图层（``serve.py`` / ``script_runs.py``）只调这两个口，前端（``static/``）零正则、
零第二份文案来源。

**术语表与引号约定（skill-detail-ux 票 01，spec §2.1–§2.3）**：内容文件新增 ``terms`` 段
（``{术语名: 解释}``，v1 共 19 条），加载纪律与 ``cards`` / ``skills`` 同姿态（:func:`_load_table`）。
读口 :func:`term_description` / :func:`display_term_description` 与技能那两个同形（缺条目显式
兜底、裁切只作用于**基础文案**）。引号是**唯一匹配入口**：``「…」`` 才是术语容器，
:func:`term_segments` 按它切段（整段内容精确匹配术语表才命中，命不中的连引号算普通文本；
``“…”`` 牌名与 ``【…】`` 技能名不挂下划线）。分段是服务端读口，前端只渲染。

**覆盖层（skill-detail-ux 票 02，spec §2.6 / §3）**：运行期还叠加一层**用户文案**
（``state/skill-text-overlay.json``，加载 / 校验住 :mod:`sgs_web.skill_text`）。本模块的读口
都收一个**可选**的 ``overlay`` 形参（``{"skills": {id: {description?, levels?}}, "terms":
{术语名: 解释}}``）：:func:`display_skill_description` 优先覆盖层 ``skills[id].description``，
:func:`display_skill_levels` **只**读覆盖层的逐级文案，:func:`display_term_description`
优先覆盖层 ``terms``。缺省 ``None`` = 纯基础文案——本模块因此仍是**无状态**的，读口的
测试互不依赖谁的注册表。**裁注记只作用于基础文案**（覆盖层是用户写的可见文案，不裁）；
:func:`term_segments` 把覆盖层 ``terms`` 也算进「认得哪些术语」，并把叠加后的解释挂在
术语段上（``description`` 键）——前端拿它直接出悬停，零解析。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

__all__ = [
    "CARD_DESCRIPTIONS",
    "DESCRIPTION_FALLBACK",
    "DESCRIPTIONS_PATH",
    "NOTE_TRIM_RE",
    "SCHEMA_VERSION",
    "SKILL_DESCRIPTIONS",
    "TERM_DESCRIPTIONS",
    "TERM_QUOTE_RE",
    "card_description",
    "display_skill_description",
    "display_skill_levels",
    "display_term_description",
    "skill_description",
    "term_description",
    "term_segments",
    "trimmed_description",
]

DESCRIPTION_FALLBACK: Final[str] = "暂无描述"
"""缺条目时给人看的显式文案（界面契约的一部分；不要改成空串）。"""

SCHEMA_VERSION: Final[int] = 2
"""内容文件的结构版本；改键形 / 表结构时升版（v2 = skill-detail-ux 票 01 加 ``terms`` 表）。"""

DESCRIPTIONS_PATH: Final[Path] = Path(__file__).resolve().with_name("descriptions.json")
"""内容文件路径（``tools/sgs_web/descriptions.json``，与加载器同目录）。"""


def _load_table(document: Mapping[str, Any], key: str) -> Mapping[str, str]:
    """读 ``document[key]`` 的 ``{id: 全文}`` 表；结构与空值在**加载期**就报错。"""
    table = document.get(key)
    if not isinstance(table, dict):
        raise ValueError(f"{DESCRIPTIONS_PATH.name} 缺 {key!r} 表（或它不是对象）")
    entries: dict[str, str] = {}
    for entry_key, text in table.items():
        if not isinstance(entry_key, str) or not entry_key:
            raise ValueError(f"{DESCRIPTIONS_PATH.name}:{key} 的键必须是非空字符串：{entry_key!r}")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{DESCRIPTIONS_PATH.name}:{key}.{entry_key} 的全文必须是非空字符串")
        entries[entry_key] = text
    return MappingProxyType(entries)


def _load() -> dict[str, Any]:
    """读一次内容文件并校验顶层结构（失败即启动期报错，不留半份内容）。"""
    try:
        document = json.loads(DESCRIPTIONS_PATH.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"读不到描述内容文件：{DESCRIPTIONS_PATH}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"{DESCRIPTIONS_PATH.name} 不是合法 JSON：{error}") from error
    if not isinstance(document, dict):
        raise ValueError(f"{DESCRIPTIONS_PATH.name} 的顶层必须是对象")
    if document.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"{DESCRIPTIONS_PATH.name} 的 schema_version 应为 {SCHEMA_VERSION}，"
            f"实得 {document.get('schema_version')!r}"
        )
    return document


_DOCUMENT = _load()

CARD_DESCRIPTIONS: Mapping[str, str] = _load_table(_DOCUMENT, "cards")
"""``CardType.id`` → 描述全文（43 条：标准 32 + 军争 11）。"""

SKILL_DESCRIPTIONS: Mapping[str, str] = _load_table(_DOCUMENT, "skills")
"""``SkillDef.skill_id`` → 描述全文（99 条：装备 22 + 武将 77）。"""

TERM_DESCRIPTIONS: Mapping[str, str] = _load_table(_DOCUMENT, "terms")
"""术语名 → 解释全文（19 条：spec §2.2「术语表 v1」，skill-detail-ux 票 01）。

键**就是**描述可见文案里 ``「…」`` 的内文（:func:`term_segments` 按它精确匹配）；
解释支持换行（``\\n``），读口原样保留。
"""

NOTE_TRIM_RE: Final = re.compile(r"本仓[^：]*：")
"""实现注记的起始标记（**裁切规则的唯一真源**，前端与服务端视图层都不许再抄一份）。

对 ``descriptions.json`` 的实测依据（``prototype/README.md``「裁切规则的实测依据」）：
标记有三种家族与多种带限定语的变体，其中一条括号**没闭合**（``…（口径 = **移动版**：``）
——按括号配对写的正则会漏掉它，故只能用 ``[^：]*``；没有任何条目含两个标记 ⇒「从第一个匹配
处裁到末尾」无歧义。
"""


def trimmed_description(text: str) -> str:
    """从**第一个** :data:`NOTE_TRIM_RE` 匹配处裁到字符串末尾；无匹配原样返回。"""
    match = NOTE_TRIM_RE.search(text)
    return text if match is None else text[: match.start()]


def card_description(card_type: str | None) -> str:
    """牌名 id → 描述全文；未知 / 空 key 显式返回「暂无描述」。"""
    if not isinstance(card_type, str) or not card_type:
        return DESCRIPTION_FALLBACK
    return CARD_DESCRIPTIONS.get(card_type, DESCRIPTION_FALLBACK)


def skill_description(skill_id: str | None) -> str:
    """技能 id → 描述全文；键就是 ``CATALOG`` 的完整 ``skill_id``。

    询问载荷里还会出现**合成键**（如 ``yiji:give:0:0``，由技能帧拼出来），它不是
    ``SkillDef.skill_id``，界面的技能清单 / 详情也不拿它查文案，故这里**不做**前缀猜测；
    未知 / 空 key 一律显式返回「暂无描述」。
    """
    if not isinstance(skill_id, str) or not skill_id:
        return DESCRIPTION_FALLBACK
    return SKILL_DESCRIPTIONS.get(skill_id, DESCRIPTION_FALLBACK)


def _overlay_terms(overlay: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """覆盖层的 ``terms`` 表（``{术语名: 解释}``）；没给 / 形状不对 ⇒ 空表。"""
    if not isinstance(overlay, Mapping):
        return {}
    terms = overlay.get("terms")
    return terms if isinstance(terms, Mapping) else {}


def _overlay_skill_entry(
    overlay: Mapping[str, Any] | None, skill_id: str | None
) -> Mapping[str, Any]:
    """覆盖层里一条技能的文案（``{description?, levels?}``）；没覆盖 ⇒ 空表。"""
    if not isinstance(overlay, Mapping) or not isinstance(skill_id, str) or not skill_id:
        return {}
    skills = overlay.get("skills")
    if not isinstance(skills, Mapping):
        return {}
    entry = skills.get(skill_id)
    return entry if isinstance(entry, Mapping) else {}


def _overlay_term_text(overlay: Mapping[str, Any] | None, name: str | None) -> str | None:
    """覆盖层里的术语解释（非空字符串）；没覆盖 ⇒ ``None``。"""
    if not isinstance(name, str) or not name:
        return None
    text = _overlay_terms(overlay).get(name)
    return text if isinstance(text, str) and text else None


def display_skill_description(
    skill_id: str | None, overlay: Mapping[str, Any] | None = None
) -> str:
    """技能 id → **给人看的**描述：覆盖层 ``skills[id].description`` 优先，否则基础文案裁注记。

    这是视图层（``serve.py`` / ``script_runs.py``）取展示文案的唯一口；未知 / 空 key 与
    合成键（如 ``yiji:give:0:0``）走 :func:`skill_description` 的同一兜底口径，不猜前缀。

    ``overlay`` = :func:`sgs_web.skill_text.load_skill_text_overlay` 读出的表（或服务端注册表
    的缓存副本）；缺省 ``None`` = 不叠加（本模块因此无状态，读口的测试互不依赖）。**覆盖层
    文本不裁「本仓」注记**——那是用户写的可见文案，不是实现注记（spec §2.6）。
    """
    text = _overlay_skill_entry(overlay, skill_id).get("description")
    if isinstance(text, str) and text:
        return text
    return trimmed_description(skill_description(skill_id))


def display_skill_levels(
    skill_id: str | None, overlay: Mapping[str, Any] | None = None
) -> dict[str, str]:
    """技能 id → 覆盖层里的**逐级文案**（``{"1": "1级：…", …}``）；没有 ⇒ 空表。

    基础 ``descriptions.json`` 没有逐级字段（可升级技能的各级效果连在一条 ``skills`` 文案
    里，spec §1 #1），故这一格**只**来自覆盖层（spec §2.6）。原样返回、**不裁注记**；
    返回**副本**（调用方改返回值回不到传入的 overlay 上）。
    """
    levels = _overlay_skill_entry(overlay, skill_id).get("levels")
    if not isinstance(levels, Mapping):
        return {}
    return {
        key: text
        for key, text in levels.items()
        if isinstance(key, str) and isinstance(text, str) and text
    }


def term_description(name: str | None) -> str:
    """术语名 → 解释全文；未知 / 空名显式返回「暂无描述」（与技能 / 牌同一个兜底，不返回空串）。"""
    if not isinstance(name, str) or not name:
        return DESCRIPTION_FALLBACK
    return TERM_DESCRIPTIONS.get(name, DESCRIPTION_FALLBACK)


def display_term_description(
    name: str | None, overlay: Mapping[str, Any] | None = None
) -> str:
    """术语名 → **给人看的**解释：覆盖层 ``terms`` 优先，否则基础文案按注记裁过。

    裁切只作用于**基础文案**（与 :func:`display_skill_description` 同一条口径）：复用已登记
    描述的三条（愁醴 = 牌描述、鸷烈境、整军 = 技能描述）基础文案带「本仓」注记，展示口裁掉；
    覆盖层（票 02 接的那一层）的文案不进这道裁切。换行原样保留。
    """
    overlay_text = _overlay_term_text(overlay, name)
    if overlay_text is not None:
        return overlay_text
    return trimmed_description(term_description(name))


TERM_QUOTE_RE: Final = re.compile(r"「([^「」]*)」")
"""术语引号的**唯一匹配式**（spec §2.1）：只认整对 ``「…」``，内文交给 :data:`TERM_DESCRIPTIONS`
精确匹配——``“…”`` 牌名与 ``【…】`` 技能名不是术语容器，不参与切分。"""


def term_segments(
    text: str, overlay: Mapping[str, Any] | None = None
) -> list[dict[str, str]]:
    """把文案按 ``「…」`` 切成术语段（spec §2.1 / §3）：服务端唯一切口，前端只照段渲染。

    形状：``[{"kind": "text" | "term", "text": …}, …]``；**术语段另带 ``description``**
    （叠加后的术语解释，给前端悬停直接用，零解析）——

    - 术语段的 ``text`` 就是**术语名**（不含引号：``「`` / ``」`` 落在普通文本段里，下划线只
      画在词上，spec §2.1「引号本身照原文显示；下划线只画在词上，不画在引号上」）；
    - 只认**整段精确**命中术语表（:data:`TERM_DESCRIPTIONS` ∪ 覆盖层 ``terms``）的 ``「…」``：
      ``「甲：摸2张牌/乙：回复1点体力」``、``「凶残」`` 这类命不中的内容原样算普通文本
      （连引号一起）；``description`` 走 :func:`display_term_description`（覆盖层优先、
      基础文案裁注记）；
    - ``"".join(segment["text"] for segment in term_segments(text)) == text``：逐字可拼回，
      换行（``\\n``）原样保留（服务端不 strip，前端按 ``pre-line`` 渲染）。

    ``overlay`` = 票 02 的覆盖层（缺省 ``None`` = 纯基础术语表）；对**叠加后的文本**同样
    调这一个函数（票 03 / 05 共用一份形状）。
    """
    if not isinstance(text, str) or not text:
        return []
    segments: list[dict[str, str]] = []
    overlay_terms = _overlay_terms(overlay)

    def push_text(chunk: str) -> None:
        if not chunk:
            return
        if segments and segments[-1]["kind"] == "text":
            segments[-1]["text"] += chunk
        else:
            segments.append({"kind": "text", "text": chunk})

    cursor = 0
    for match in TERM_QUOTE_RE.finditer(text):
        inner = match.group(1)
        overlaid = overlay_terms.get(inner)
        known = inner in TERM_DESCRIPTIONS or (isinstance(overlaid, str) and bool(overlaid))
        if not known:
            continue
        push_text(text[cursor : match.start()] + "「")
        segments.append(
            {
                "kind": "term",
                "text": inner,
                "description": display_term_description(inner, overlay),
            }
        )
        push_text("」")
        cursor = match.end()
    push_text(text[cursor:])
    return segments

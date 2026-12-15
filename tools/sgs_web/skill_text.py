"""技能 / 术语文案覆盖层（skill-detail-ux 票 02）：``state/skill-text-overlay.json`` 的加载 / 保存。

**为什么单列一层**：开局页右栏的技能全文与术语解释允许用户改写（spec §2.6），但
``tools/sgs_web/descriptions.json`` 是仓内内容文件（进版本库、进 golden 的口径基线），
用户改的字**不能**写回去。覆盖层因此住 ``state/``（gitignored）——与 ``hero-crops.json``
/ ``prompts-overlay.json`` 同一条理由：浏览器 ``localStorage`` 按 ``scheme://host:port``
分区，验收窗口每次都换端口 ⇒ 「换个窗口就没了」；而 ``runs/`` 会被验收窗口清空 / 换
``--runs-dir`` ⇒ 不能用 ``runs/``。它是**用户数据**：不进记录流、不进金录像，只影响
运行期读取（读口在 :mod:`sgs_web.descriptions`）。

**形状**（spec §2.6）::

    {
      "skills": {"<skill_id>": {"description"?: "…", "levels"?: {"1": "1级：…"}}},
      "terms": {"<术语名>": "解释"}
    }

- ``description`` = 默认完整描述（覆盖层优先，**不**裁「本仓」注记：那是用户写的可见文案）；
- ``levels`` = 可升级技能的逐级文案（键只许**数字串**，值自带「N级：」前缀）；
- ``terms`` = 术语解释（覆盖层优先，否则回落到 ``descriptions.json`` 的 ``terms`` 表）。

**读 / 写两半共用同一个校验器**（:func:`_clean_overlay`，与 ``prompts_overlay`` 同姿态）：

- 读路径（:func:`load_skill_text_overlay`）**fail-open**：缺文件 / 坏 JSON / 坏一条只丢
  那一条——用户调好的其它文案不该跟着一份写坏的文件一起回默认；
- 写路径（:func:`save_skill_text_overlay`）**fail-closed**：同样的坏形状抛 ``ValueError``
  （HTTP 层 400），且**一个字节都不写**；写盘先 ``.tmp`` 再 ``os.replace``（进程被杀不留
  半份），整表替换（前端 POST 的是合并后的全表）。

**没有缓存**：每次 :func:`load_skill_text_overlay` 都读盘。服务端进程内的缓存归
:class:`sgs_web.serve.GameRegistry`（与 ``prompts_overlay`` 同一个写法：加载期读回、
写路径刷新、读路径出副本）——注册表落点跟着它的 ``state_dir``，测试因此永远不碰仓根
那个真的 ``state/``。
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from sgs_web import REPO_ROOT

__all__ = [
    "SKILL_TEXT_OVERLAY_FILENAME",
    "SKILL_TEXT_OVERLAY_MAX_ENTRIES",
    "SKILL_TEXT_OVERLAY_PATH",
    "copy_skill_text_overlay",
    "load_skill_text_overlay",
    "save_skill_text_overlay",
]

DEFAULT_STATE_DIR: Final = REPO_ROOT / "state"
"""服务端**跨进程**的本地状态目录（与 ``serve.DEFAULT_STATE_DIR`` 同一处，gitignored）。"""

SKILL_TEXT_OVERLAY_FILENAME: Final = "skill-text-overlay.json"
"""覆盖层的文件名（``state/`` 下的用户数据）。"""

SKILL_TEXT_OVERLAY_PATH: Final = DEFAULT_STATE_DIR / SKILL_TEXT_OVERLAY_FILENAME
"""覆盖层的**缺省**落点（``state/skill-text-overlay.json``，gitignored）。

服务端实际用的路径跟着注册表的 ``state_dir``（``GameRegistry.skill_text_path``）；这个常量
是命令行缺省与「落点在不在 ``state/``」断言的读口（同 ``DEFAULT_PROMPTS_OVERLAY_PATH``）。
"""

SKILL_TEXT_OVERLAY_MAX_ENTRIES: Final = 4096
"""覆盖层的条目上限 = ``skills`` 与 ``terms`` 两表的条数之和（与立绘特写 / prompts 同一条
防失控口径：一条文案最多几百字节，正常玩家的编辑量远到不了）。"""

_LOCK = threading.Lock()
"""模块级写锁：``save_skill_text_overlay`` 的「校验 → 写 ``.tmp`` → ``os.replace``」是一次
原子步，同进程两个注册表（测试会同时开）存同一份文件时不互相踩半份。"""

_TOP_LEVEL_KEYS: Final = ("skills", "terms")
"""顶层只认这两格（别的键写路径 400、读路径忽略）。"""


def _clean_skill_entry(skill_id: object, raw: object) -> dict[str, object] | None:
    """一条技能覆盖的规范化形态；形状不符 ⇒ ``None``（读路径丢这条，写路径报错）。

    只认 ``description``（非空字符串）与 ``levels``（``{数字串: 非空字符串}``）；别的键
    一律不认。``description`` 与 ``levels`` 至少有一格非空（空条目没有意义，不落盘）。
    """
    if not isinstance(skill_id, str) or not skill_id:
        return None
    if not isinstance(raw, Mapping):
        return None
    entry: dict[str, object] = {}
    for name in raw:
        if name not in ("description", "levels"):
            return None
    if "description" in raw:
        text = raw["description"]
        if not isinstance(text, str) or not text.strip():
            return None
        entry["description"] = text
    if "levels" in raw:
        raw_levels = raw["levels"]
        if not isinstance(raw_levels, Mapping):
            return None
        levels: dict[str, str] = {}
        for level, text in raw_levels.items():
            # 键只许**数字串**（`"1"` / `"12"`）；``isascii`` 挡掉 ``"²"`` 这类 Unicode
            # 数字（``str.isdigit`` 会把它们算成数字）。
            if not isinstance(level, str) or not level.isascii() or not level.isdigit():
                return None
            if not isinstance(text, str) or not text.strip():
                return None
            levels[level] = text
        if levels:
            entry["levels"] = levels
    return entry or None


def _clean_terms_table(raw: object) -> dict[str, str] | None:
    """``terms`` 表：``{术语名: 非空解释}``；形状不符 ⇒ ``None``（读丢一条 / 写报错）。"""
    if not isinstance(raw, Mapping):
        return None
    table: dict[str, str] = {}
    for name, text in raw.items():
        if not isinstance(name, str) or not name:
            return None
        if not isinstance(text, str) or not text.strip():
            return None
        table[name] = text
    return table


def _clean_overlay(raw: object, *, strict: bool) -> dict[str, Any]:
    """把一份覆盖层报文规范化成 ``{"skills": {...}, "terms": {...}}``（**唯一校验器**）。

    ``strict=True``（写路径）：任何形状不符都抛 ``ValueError``（HTTP 400，一个字节不写）。
    ``strict=False``（读路径）：坏一条只丢那一条、坏顶层回空表（fail-open）。
    """
    table: dict[str, Any] = {"skills": {}, "terms": {}}
    if not isinstance(raw, Mapping):
        if strict:
            raise ValueError(f"技能文案覆盖层必须是 {{skills, terms}} 对象：{raw!r}")
        return table
    for key in raw:
        if key not in _TOP_LEVEL_KEYS and strict:
            raise ValueError(f"技能文案覆盖层只有 skills / terms 两个键：{key!r}")
    entries = 0
    skills_raw = raw.get("skills", {})
    if not isinstance(skills_raw, Mapping):
        if strict:
            raise ValueError(f"技能文案覆盖层的 skills 必须是对象：{skills_raw!r}")
        skills_raw = {}
    for skill_id, value in skills_raw.items():
        entry = _clean_skill_entry(skill_id, value)
        if entry is None:
            if strict:
                raise ValueError(
                    f"技能文案覆盖层「{skill_id}」必须是 "
                    f"{{description?: 非空字符串, levels?: {{数字串: 非空字符串}}}}：{value!r}"
                )
            continue
        if entries >= SKILL_TEXT_OVERLAY_MAX_ENTRIES:
            if strict:
                raise ValueError(
                    f"技能文案覆盖层最多 {SKILL_TEXT_OVERLAY_MAX_ENTRIES} 条：超出上限"
                )
            continue
        table["skills"][skill_id] = entry
        entries += 1
    terms_raw = raw.get("terms", {})
    terms = _clean_terms_table(terms_raw)
    if terms is None:
        if strict:
            raise ValueError(f"技能文案覆盖层的 terms 必须是 {{术语名: 非空字符串}}：{terms_raw!r}")
        terms = {}
        if isinstance(terms_raw, Mapping):
            for name, text in terms_raw.items():
                if isinstance(name, str) and name and isinstance(text, str) and text.strip():
                    terms[name] = text
    for name, text in terms.items():
        if entries >= SKILL_TEXT_OVERLAY_MAX_ENTRIES:
            if strict:
                raise ValueError(
                    f"技能文案覆盖层最多 {SKILL_TEXT_OVERLAY_MAX_ENTRIES} 条：超出上限"
                )
            break
        table["terms"][name] = text
        entries += 1
    return table


def copy_skill_text_overlay(overlay: Mapping[str, Any]) -> dict[str, Any]:
    """覆盖层的**深副本**（调用方改返回值回不到注册表缓存里；形状始终两格俱全）。"""
    skills_raw = overlay.get("skills") if isinstance(overlay, Mapping) else None
    terms_raw = overlay.get("terms") if isinstance(overlay, Mapping) else None
    skills: dict[str, dict[str, object]] = {}
    if isinstance(skills_raw, Mapping):
        for skill_id, entry in skills_raw.items():
            if not isinstance(skill_id, str) or not isinstance(entry, Mapping):
                continue
            copy: dict[str, object] = {}
            if isinstance(entry.get("description"), str):
                copy["description"] = entry["description"]
            levels = entry.get("levels")
            if isinstance(levels, Mapping):
                copy["levels"] = {
                    key: text for key, text in levels.items() if isinstance(text, str)
                }
            if copy:
                skills[skill_id] = copy
    terms: dict[str, str] = {}
    if isinstance(terms_raw, Mapping):
        for name, text in terms_raw.items():
            if isinstance(name, str) and isinstance(text, str):
                terms[name] = text
    return {"skills": skills, "terms": terms}


def load_skill_text_overlay(
    path: Path = SKILL_TEXT_OVERLAY_PATH,
) -> dict[str, Any]:
    """读服务端覆盖层；缺文件 / 坏 JSON / 形状不符 ⇒ **空表**（fail-open）。

    结果始终是 ``{"skills": {...}, "terms": {...}}`` 两格俱全（前端拿它当"当前整表"，
    改一格就整表 POST 回来）。坏一条只丢那一条。
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"skills": {}, "terms": {}}
    return _clean_overlay(raw, strict=False)


def save_skill_text_overlay(
    overlay: object,
    path: Path = SKILL_TEXT_OVERLAY_PATH,
) -> dict[str, Any]:
    """整表覆盖式保存（前端「保存」的写入口），返回落盘后的表。

    坏报文 ⇒ ``ValueError``（HTTP 层 400）且**一个字节都不写**；写盘先 ``.tmp`` 再
    ``os.replace``（与立绘特写 / 将池 / 录像同一条纪律）。
    """
    table = _clean_overlay(overlay, strict=True)
    target = Path(path)
    payload = json.dumps(table, ensure_ascii=False, sort_keys=True, indent=2)
    with _LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)
    return table

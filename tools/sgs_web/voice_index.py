"""武将技能语音的目录索引与音频魔数（skills-voice 票 03 / homebrew-voice-awakened 票 02）。

形状（``.scratch/skills-voice/spec.md`` §3）::

    pic/portraits/<真名>/<显示名>/voice/<技能>/[<变体>/]<文件>.mp3
    pic/portraits/<真名>/<显示名>/voice/阵亡/[<变体>/]<文件>.mp3
    pic/portraits/<真名>/<显示名>/voice/胜利/[<变体>/]<文件>.mp3

三条口径：

1. **每次调用现扫**（与 :func:`sgs_web.portraits.portrait_index` 同姿态）：用户丢一个 mp3、
   刷新页面就生效——不缓存、不跑生成工具、不重启服务。
2. **目录即归属**：只看文件落在哪个目录，**不看文件名**。自制武将手丢
   ``voice/鸿志/随便什么.mp3`` 也算数（文件名只给人和搬运脚本看）。
3. **空目录不成条**：载荷里只出现"真有文件"的武将；前端查不到 = 这个武将没语音（不猜）。

载荷::

    {"heroes": {"<显示名>": {
        "skills": {"<技能中文名>": {"": ["关羽/关羽/voice/武圣/a.mp3"], "成功": ["…/b.mp3"]}},
        "阵亡": {"": ["…/c.mp3"], "觉醒前": ["…/d.mp3"], "觉醒后": ["…/e.mp3"]},
        "胜利": {"": ["…/f.mp3"]},
    }}}

文件值一律是**相对立绘根的 posix 路径**（前端直接拼 ``/art/`` + 逐段编码）——前端只拿得到
显示名，拿不到真名，路径由服务端一次给全，不让它自己拼目录。

键取**武将显示名**（与 ``/api/portraits`` 同一套键、也是牌桌载荷里的 ``hero_name``）——
前端按座位拿得到它，故引擎侧的 ``hero_id`` 不必再透传一层。

``skills`` 的键是**技能中文名**（素材目录名），值的第一层是**变体目录名**：``""`` = 不分变体
（``voice/<技能>/`` 里的文件），其余是子目录名（【整军】的 ``成功`` / ``失败``；阵亡的
``觉醒前`` / ``觉醒后``——homebrew-voice-awakened 票 02 起类别目录与技能**同形**，
前端按同一个"变体缺失回退 ``""``"的规则查表）。``阵亡`` / ``胜利`` 是**类别目录**（不是技能），
与 ``skills`` 同级、不混进去。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from sgs_web import REPO_ROOT
from sgs_web.portraits import portraits_root

__all__ = [
    "AUDIO_SUFFIXES",
    "VOICE_CATEGORIES",
    "VOICE_DIRNAME",
    "audio_mime",
    "voice_index",
]

VOICE_DIRNAME: Final = "voice"
"""武将语音的目录名（住在 ``<真名>/<显示名>/`` 下，与立绘同级）。"""

VOICE_CATEGORIES: Final[tuple[str, ...]] = ("阵亡", "胜利")
"""非技能语音的类别目录（spec §3）：它们与技能目录同级，不是某条技能。"""

AUDIO_SUFFIXES: Final[tuple[str, ...]] = (".mp3",)
"""索引只收这些后缀。素材盘是 mp3；收窄的名单让误丢的 ``.txt`` / ``.zip`` 不进载荷。"""

_HERO_FILES: Final = REPO_ROOT / "src" / "sgs" / "data" / "files"


def audio_mime(data: bytes) -> str:
    """按**魔数**判音频 MIME（不看扩展名）；不是音频 ⇒ ``application/octet-stream``。

    与 :func:`sgs_web.portraits.image_mime` 同一姿态：``/art/`` 之前只发图片，现在发
    "图片 + 音频"两种**白名单**媒体，其余一律当缺文件（防止把手编文本当二进制缓存一天）。
    """
    if data.startswith(b"ID3"):
        return "audio/mpeg"
    # MPEG 帧同步：11 个 1 的帧头 ⇒ mp3（覆盖没有 ID3 头的素材）。
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return "audio/mpeg"
    if data.startswith(b"OggS"):
        return "audio/ogg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    return "application/octet-stream"


def _load_heroes() -> list[dict[str, Any]]:
    """仓内全部武将（与 ``tools/build-skill-voices.py`` 同源：``heroes.*.json`` 的数据顺序）。"""
    heroes: list[dict[str, Any]] = []
    for path in sorted(_HERO_FILES.glob("heroes.*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        heroes.extend(document.get("heroes") or [])
    return heroes


def _audio_files(folder: Path, root: Path) -> list[str]:
    """这个目录下的音频文件（排好序的**相对立绘根 posix 路径**；不递归——变体由调用方展开）。"""
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return []
    return [
        entry.relative_to(root).as_posix()
        for entry in entries
        if entry.is_file() and entry.suffix.lower() in AUDIO_SUFFIXES
    ]


def _scan_groups(folder: Path, root: Path) -> dict[str, list[str]]:
    """一条技能 / 类别目录 → ``{变体名: [相对路径]}``；``""`` 是"平铺在这一层"的那一组。

    技能与类别（``阵亡`` / ``胜利``）走**同一份**扫描：它们的形状本来就是同一个（一个目录，
    下面可选一层变体目录），homebrew-voice-awakened 票 02 起连载荷形状也统一了。
    """
    groups: dict[str, list[str]] = {}
    flat = _audio_files(folder, root)
    if flat:
        groups[""] = flat
    try:
        children = sorted(folder.iterdir())
    except OSError:
        return groups
    for child in children:
        if not child.is_dir():
            continue
        files = _audio_files(child, root)
        if files:
            groups[child.name] = files
    return groups


def voice_index() -> dict[str, dict[str, Any]]:
    """现扫立绘根下的 ``voice/`` ⇒ ``{显示名: {"skills": …, "阵亡": …, "胜利": …}}``。

    **只要有文件的条目**：没语音的武将不出现在载荷里（前端"查不到 = 没声音"，与卡牌语音表
    "显式 ``null``" 是同一种"不猜"）。``阵亡`` / ``胜利`` 的值与技能同形（变体 → 文件表），
    故 ``voice/阵亡/觉醒前/`` 与 ``voice/整军/成功/`` 是同一套读法。
    """
    root = portraits_root()
    index: dict[str, dict[str, Any]] = {}
    for hero in _load_heroes():
        name = str(hero.get("name") or "")
        true_name = str(hero.get("true_name") or name)
        if not name:
            continue
        voice = root / true_name / name / VOICE_DIRNAME
        if not voice.is_dir():
            continue
        entry: dict[str, Any] = {}
        skills: dict[str, dict[str, list[str]]] = {}
        try:
            children = sorted(voice.iterdir())
        except OSError:
            children = []
        for child in children:
            if not child.is_dir():
                continue
            groups = _scan_groups(child, root)
            if not groups:
                continue
            if child.name in VOICE_CATEGORIES:
                entry[child.name] = groups
                continue
            skills[child.name] = groups
        if skills:
            entry["skills"] = skills
        if entry:
            index[name] = entry
    return index

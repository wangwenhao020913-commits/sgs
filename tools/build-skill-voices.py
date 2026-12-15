#!/usr/bin/env python3
"""把用户素材盘里的**原皮**技能台词搬进 ``pic/portraits/**/voice/``（只读素材盘，只写 pic/）。

口径（``.scratch/skills-voice/spec.md`` §3 / §8）：

- 只搬**原皮**：文件名是两段式 ``<武将>_<技能>_<n>.mp3``；带皮肤段的
  ``<武将>_<皮肤>_<技能>_<n>.mp3`` **跳过**（玩家自己丢进目录才生效）。
- **第二个来源 = 武将素材目录**（用户 2026-12-04）：``<素材盘>/<包>/<武将>√/台词/`` 下的
  ``<技能>_<n>_<台词文本>.mp3``（标了 √ 的目录名去掉角标再匹配）。这一档只**补空档**：
  同一 ``<武将>_<技能>_<n>`` 已在 ``skill_audio`` 里有 ⇒ 以它为准，不重复搬、不覆盖。
  落点文件名统一成 ``<显示名>_<技能>_<n>.mp3``（与 ``skill_audio`` 那一档同形）。
- **整段录音**（自制包，homebrew-voice-awakened 票 01，用户 2026-12-07）：同一 ``台词/`` 目录里
  还可能是 ``<武将>_<技能>_<n>[_<标签>].mp3``（``锋于禁_定乱_01.mp3``；标签段可缺省）。
  它与散装 ``<技能>_<n>_<文本>`` 的区别是**武将段写在文件名里**（归档的是"这个武将的整套嗓"），
  故对它另立两条口径：① 落点同样是 ``<显示名>_<技能>_<n>.mp3``，整段录音**优先于** ``skill_audio``
  的同技能旧录音（换嗓就整份换掉，不许新旧混播）；② 标签段是 ``觉醒前`` / ``觉醒后`` 时落
  ``voice/<技能>/<变体>/``（锋·关羽【心汉】觉醒后阵亡换一句，用户 2026-12-07 签）。
- **魔·关羽的三种新命名**（用户 2026-12-15 供材；圈号按**牌面效果编号**，用户 2026-12-15
  把原 ①/② 顺延成 ②/③）：``<类别>_<子效果>_<n>``（``鸷烈境_开启_01_B_神谕叠声.mp3`` ⇒
  ``voice/鸷烈境/开启/``，见 :data:`SUB_LINES`）、``<类别><圈号>_<n>``（``鸷烈境②_01…`` ⇒
  ``voice/鸷烈境/②/``，见 :data:`CIRCLED`；② = 出刀、③ = 清算）、带标签的结局
  ``阵亡_<标签>.mp3``（⇒ ``voice/阵亡/<显示名>_阵亡_0.mp3``，算整段录音、压过借真名借来的
  旧录音，见 :data:`CATEGORY_LINES`）。显示名里的 ``·`` 素材目录名不带
  （``魔·关羽`` ↔ ``魔关羽√``，见 :func:`_candidate_keys` 的"去间隔号"）。
- 武将匹配：显示名优先、``true_name`` 回退，**大小写不敏感**（素材盘里是
  ``sp庞统_展骥_1.mp3``，仓里的显示名是 ``SP庞统``）。真名复用不算借嗓
  （``吕布_无双`` 同时喂界吕布）。末档是**素材别名**（:data:`HERO_ALIASES`）：素材盘把
  这条嗓记在另一个武将名下时按别名找（今天只有 ``SP徐庶 → 徐庶``，界徐庶【潜心】）。
- 落点 ``<真名>/<显示名>/voice/<技能中文名>/<原文件名>``；**文件名不改**，从素材盘直接复制。
- 幂等：已存在且字节相同 ⇒ 跳过；字节不同 ⇒ 默认**不覆盖**（``--force`` 才覆盖）。
- ``--check`` 只报差集（缺 / 多 / 不一致），不写盘，不一致即非零退出。

用法::

    python3 tools/build-skill-voices.py                 # 搬
    python3 tools/build-skill-voices.py --dry-run       # 只看计划
    python3 tools/build-skill-voices.py --check         # CI / 提交前核一遍
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # SGS/
DEFAULT_SRC = Path("/mnt/d/SGS_HEROS/skill_audio")  # Windows 上是 D:\SGS_HEROS\skill_audio
OUT = ROOT / "pic" / "portraits"

# 原皮：`<武将>_<技能>_<n>.mp3`，允许后面跟 `_160CBR` 与 ` (432_11066_1)` 这类来源后缀。
ORIGINAL = re.compile(
    r"^(?P<hero>[^_]+)_(?P<skill>[^_]+)_(?P<index>\d+)(?: \([^()]*\))?(?:_160CBR)?\.mp3$"
)

VARIANTS: dict[str, dict[int, str]] = {
    # 台词变体：**同一个技能按效果分支念不同的话**（spec §3 / 票 02 的整军）。
    # 键 = 武将数据里的全限定技能 id（`heroes.*.json`，不是引擎的 `…_mark` 段），
    # 值 = {序号: 变体目录名}；不在表里的技能平铺在 `voice/<技能>/`。
    # 皇甫嵩【整军】（用户 2026-12-04）：1、2 = 整肃成功（随机抽），3 = 整肃失败。
    "hero.huangfusong.zhengjun": {1: "成功", 2: "成功", 3: "失败"},
}

SOURCE_ALIASES: dict[str, str] = {
    # 夏侯霸【豹变】（sp1-xiahouba 票 01）：素材盘里这条嗓子记在「豹烈」名下（用户
    # 2026-12-08 确认"豹烈就是豹变"）。**只改从 `skill_audio` 取文件的键**，落点目录仍用
    # 武将数据里的技能名「豹变」。
    "hero.xiahouba.baobian": "豹烈",
}
"""``skill_audio`` 那一档的**源名覆盖**（键 = 全限定技能 id，值 = 素材盘里用的技能名）。

只服务"素材盘的技能名与牌面 / 数据里的技能名不一致"的情形（今天唯一一条 = 夏侯霸
【豹变】↔「豹烈」）；不在表里的技能照旧按数据里的技能名匹配。"""

HERO_ALIASES: dict[str, str] = {
    # 界徐庶【潜心】（script-batch-2 票 05）：素材盘把这条嗓归档在「SP徐庶」名下
    # （``SP徐庶_潜心_{1,2}.mp3``），而仓里 ``徐庶/界徐庶/voice/`` 原先只有【诛害】。
    # 用户 2026-12-09 裁定界徐庶照用这一份 ⇒ 在"显示名 → 去版字尾 → 真名"之后再挂一档。
    "SP徐庶": "徐庶",
}
"""素材盘**武将名别名**（别名 → 仓里的真名；比较大小写不敏感）。

只服务"素材盘用**另一个武将名**归档这条嗓"的情形（今天唯一一条 = 界徐庶【潜心】的素材
挂在 ``SP徐庶`` 名下）；不在表里的武将照旧按显示名 / 去版字尾 / 真名匹配。别名排在
**真名之后**：真名自己也有这条台词时仍以真名为准（别名只补空档）。"""


SUFFIXES: tuple[str, ...] = ("移动版", "标准版", "自制版", "OL版", "版")
"""版字尾（与 ``tools/build-portraits.py`` 同一份）：素材盘的键是**去版字尾**的 OL 武将名
（``界徐盛`` / ``神关羽`` / ``势赵云``），而仓里的显示名常带 ``移动版``（``界徐盛移动版``）。"""

HERO_LINES_DIR = "台词"
"""武将素材目录里的台词子目录名（``<素材盘>/<包>/<武将>/台词/``）。"""

HERO_LINES = re.compile(r"^(?P<skill>[^_]+)_(?P<index>\d+)(?:_[^.]*|\[[^.]*)?\.mp3$")
"""武将素材目录的**散装**命名：``<技能>_<n>_<台词文本>.mp3``（文本段可缺省）。

文本段也允许**方括号**（魔·关羽的 ``武魔_01[恍惚，略微沙哑]杀出···[威严，激昂]血路！.mp3``：
表演提示写在方括号里、不再是下划线前缀）。"""

RECORDED = re.compile(
    r"^(?P<hero>[^_]+)_(?P<skill>[^_]+)_(?P<index>\d+)(?:_(?P<tag>[^.]*))?\.mp3$"
)
"""武将素材目录的**整段录音**命名：``<武将>_<技能>_<n>[_<标签>].mp3``（``锋于禁_定乱_01.mp3``）。

武将段只给人看：归属仍然是**目录名**（与 ``voice_index`` 的"目录即归属"同一条口径），
所以这里不拿它去匹配武将、也不要求它和目录名逐字相同（``锋·于禁`` vs ``锋于禁``）。
标签段只有 :data:`AWAKENED_VARIANTS` 里的两个词进变体目录，其余当台词文本忽略。
"""

AWAKENED_VARIANTS: frozenset[str] = frozenset({"觉醒前", "觉醒后"})
"""标签段里算**变体目录**的词：``voice/<技能>/<变体>/``。其余标签是台词文本，忽略。"""

DONE_MARKERS: tuple[str, ...] = ("√", "✓", "✅")
"""用户给"这个武将填完了"打的角标（``神姜维√``）——匹配前去掉。"""

CATEGORIES: tuple[str, ...] = ("阵亡", "胜利", "愁醴", "幽思境", "鸷烈境")
"""非技能语音的类别目录：文件名里的"技能段"是它们时，落到 ``voice/<类别>/``。

它们不属于任何一条技能，所以不查武将数据里的技能表，直接按类别匹配。
``鸷烈境`` = 魔·关羽的境（四个技能之外的第五格语音，带子效果变体目录：``开启`` / ``②`` / ``③``
—— 圈号按牌面效果编号：② = 出刀、③ = 清算）。
"""

SUB_LINES = re.compile(
    r"^(?P<skill>[^_]+)_(?P<variant>[^_\d][^_]*)_(?P<index>\d+)(?:_[^.]*)?\.mp3$"
)
"""``<类别>_<子效果>_<n>[_<标签>].mp3``（魔·关羽的 ``鸷烈境_开启_01_B_神谕叠声.mp3``）。

与整段录音 ``<武将>_<技能>_<n>`` **同形**（都是三段），故只在**首段不是本武将目录名**时
才按这一档读（由 :func:`_folder_line` 判）；首段等于目录名 ⇒ 仍是 :data:`RECORDED`。"""

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
"""写在技能名尾的圈号 ⇒ 变体目录（魔·关羽的 ``鸷烈境②_01_B_神谕叠声.mp3``）。

与 :data:`SUB_LINES` 同一种语义（``voice/<类别>/<子效果>/``），只是子效果写成圈号、
跟着技能名一起。"""

CATEGORY_LINES = re.compile(r"^(?P<category>阵亡|胜利)_(?P<label>.+)\.mp3$")
"""带标签的结局语音：``<阵亡|胜利>_<标签>.mp3``（魔·关羽的
``阵亡_[阴沉而悲怆地]-退身永堕阎罗狱，罪业难逃几多秋.mp3``）。

序号恒 0，且算**整段录音**（:attr:`FolderLine.recorded`）——它压过 ``skill_audio`` 里
借真名借来的同类别旧录音（如 ``关羽_阵亡_1.mp3``）。"""

MANUAL_NOTE = "手动新增（自制武将 / 皮肤台词 / 自录）——不算多余，--check 不判红"
"""``voice/`` 里素材盘没有的文件：那是用户手丢的，属于预期形态（spec §8）。"""


@dataclass(frozen=True)
class Plan:
    """一个待搬文件的计划行。"""

    hero_name: str
    true_name: str
    skill: str
    source: Path
    target: Path
    via: str = "显示名"
    """文件是按哪个名字匹配到的：``显示名`` / ``真名``（后者 = 真名复用，值得人核对一眼）。"""


@dataclass(frozen=True)
class FolderLine:
    """武将素材目录 ``台词/`` 下的一条台词（homebrew-voice-awakened 票 01）。

    ``skill`` = 技能中文名（``阵亡`` / ``胜利`` 也是这一栏的取值）；``index`` = 序号；
    ``variant`` = 变体目录名（``觉醒前`` / ``觉醒后``）或 ``None``；``recorded`` = 是不是
    **整段录音**命名（``<武将>_<技能>_<n>``）——只有它为真时才**压过** ``skill_audio`` 的同技能
    旧录音，散装 ``<技能>_<n>_<文本>`` 仍只补空档（其它 116 个武将的搬法因此一字不变）。
    """

    skill: str
    index: int
    path: Path
    variant: str | None = None
    recorded: bool = False


def load_heroes() -> list[dict]:
    """仓内全部武将（与 ``build-portraits.py`` 同源：``heroes.*.json`` 的数据顺序）。"""
    heroes: list[dict] = []
    for path in sorted((ROOT / "src" / "sgs" / "data" / "files").glob("heroes.*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        heroes.extend(document.get("heroes") or [])
    return heroes


ENDING = re.compile(r"^(?P<hero>[^_]+)(?:_(?P<skin>[^_]+))?_(?P<ending>阵亡|胜利)\.mp3$")
"""无编号的结局语音：``<武将>_[<皮肤>_]阵亡|胜利.mp3``（mo-caozhi 票 01 / §0 G）。

两套来源（有无皮肤段）都收 —— 文件落点由 ``plan_for`` 按"同一类别两条"处理，
**不在这里推断先后**（§0 G 明说不能仅由有无「情逆万古」前缀推断）。
"""

SKIN = re.compile(
    r"^(?P<hero>[^_]+)_(?P<skin>[^_]+)_(?P<skill>[^_]+)_(?P<index>\d+)"
    r"(?: \([^()]*\))?(?:_160CBR)?\.mp3$"
)
"""皮肤段：``<武将>_<皮肤>_<技能>_<n>.mp3``。``SKILL_687_400_1.mp3`` 这类原始名不匹配。"""


def scan_source(
    src: Path,
) -> tuple[dict[str, dict[str, list[Path]]], dict[str, dict[str, list[tuple[str, Path]]]]]:
    """素材盘 → ``(原皮表, 皮肤表)``。

    原皮表 = ``{武将 casefold: {技能: [文件]}}``；皮肤表 = ``{武将 casefold: {技能:
    [(皮肤名, 文件)]}}``。皮肤段**不进原皮池**（spec Q4），只在"这条技能一条原皮线都没有"
    时兜底（用户 2026-12-04：标黄月英的【集智】全盘只有皮肤「奇智女杰」那一条）。
    """
    original: dict[str, dict[str, list[Path]]] = {}
    skins: dict[str, dict[str, list[tuple[str, Path]]]] = {}
    for path in sorted(src.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".mp3":
            continue
        matched = ORIGINAL.match(path.name)
        if matched:
            hero = matched.group("hero").casefold()
            original.setdefault(hero, {}).setdefault(matched.group("skill"), []).append(path)
            continue
        skin = SKIN.match(path.name)
        if skin:
            hero = skin.group("hero").casefold()
            skins.setdefault(hero, {}).setdefault(skin.group("skill"), []).append(
                (skin.group("skin"), path)
            )
    return original, skins


def _folder_hero_name(name: str) -> str:
    """武将素材目录名 → 武将名（去掉用户打的"已完成"角标与首尾空白）。"""
    cleaned = name.strip()
    for marker in DONE_MARKERS:
        if cleaned.endswith(marker):
            cleaned = cleaned[: -len(marker)].strip()
    return cleaned


FOLDER_INDEX_VARIANTS: dict[tuple[str, str], dict[int, str]] = {
    # **序号决定变体目录**（mo-caozhi 票 01 / §0 G 的分组表）：素材目录的整段录音只有
    # 序号、没有标签段，故分组只能在这里按 `(武将显示名, 类别/技能名)` 定。
    # 键里的中文是**素材盘上的目录/类别名**，与 `VARIANTS` 那张按全限定技能 id 的表分开——
    # 那张只服务 `skill_audio` 旧盘通道，这张只服务武将素材目录通道。
    ("魔曹植", "维清"): {5: "境内", 6: "境内", 7: "境内", 8: "境内", 9: "境内", 10: "境内"},
    ("魔曹植", "式微"): {3: "境内", 4: "境内"},
    ("魔曹植", "黍离"): {5: "境内", 6: "境内", 7: "境内", 8: "境内"},
    ("魔曹植", "愁醴"): {3: "境内", 4: "境内"},
    # 魔·关羽【武魔】的编号规则（用户 2026-12-15）：**`1X` = 入境后、`0X` = 入境前**。
    # `0X` 平铺在 `voice/武魔/`（= 入境前那一层），`1X` 归 `voice/武魔/境内/`——10–19 全留位，
    # 将来补档不必再改表（今天在盘上的是 01 / 02 与 11 / 12 / 13）。
    ("魔·关羽", "武魔"): {index: "境内" for index in range(10, 20)},
}
"""按**序号**分组的素材目录台词（`voice/<类别>/境内/`）；不在表里的序号平铺。"""


def _with_folder_variants(
    hero_name: str, key: str, rows: list[FolderLine]
) -> list[FolderLine]:
    """把 :data:`FOLDER_INDEX_VARIANTS` 落到这一格的每一行上（其余原样返回）。"""
    variants = FOLDER_INDEX_VARIANTS.get((hero_name, key))
    if not variants:
        return rows
    return [
        replace(row, variant=variants[row.index]) if row.index in variants else row
        for row in rows
    ]


def scan_hero_folders(root: Path) -> dict[str, dict[str, list[FolderLine]]]:
    """武将素材目录 → ``{武将 casefold: {技能: [FolderLine]}}``。

    目录形状 = ``<素材盘>/<包>/<武将>√/台词/<文件>``。只收**台词**子目录（立绘在同一个武将
    目录里、由 `build-portraits.py` 管）。本函数认两种命名，返回的 :class:`FolderLine` 把
    "是哪一种"记在 ``recorded`` 里、把觉醒标签记在 ``variant`` 里：

    - ``<技能>_<n>_<台词文本>.mp3``（其它包）：``recorded=False``，只补 ``skill_audio`` 的空档；
    - ``<武将>_<技能>_<n>[_<标签>].mp3``（自制包的整段录音）：``recorded=True``，同技能压过
      ``skill_audio``；标签是 ``觉醒前`` / ``觉醒后`` 时 ``variant`` = 那个词。
    """
    table: dict[str, dict[str, list[FolderLine]]] = {}
    if not root.is_dir():
        return table
    hero_dirs: list[Path] = []
    for pack_dir in sorted(root.iterdir()):
        if not pack_dir.is_dir():
            continue
        for hero_dir in sorted(pack_dir.iterdir()):
            # 包装一层：``<素材盘>/<包>/<武将>√/台词/``（绝大多数）。
            if (hero_dir / HERO_LINES_DIR).is_dir():
                hero_dirs.append(hero_dir)
    for hero_dir in sorted(root.iterdir()):
        # **根目录直放**（mo-caozhi 票 01 / §0 G）：``<素材盘>/<武将>/台词/``。后扫，
        # 故包目录里同名的武将目录先占位；这里只补"盘上一处都没有"的那一档。
        if hero_dir.is_dir() and (hero_dir / HERO_LINES_DIR).is_dir():
            hero_dirs.append(hero_dir)
    for hero_dir in hero_dirs:
        hero_key = _folder_hero_name(hero_dir.name).casefold()
        if not hero_key:
            continue
        for path in sorted((hero_dir / HERO_LINES_DIR).glob("*.mp3")):
            line = _folder_line(path, hero_dir.name)
            if line is None:
                continue
            table.setdefault(hero_key, {}).setdefault(line.skill, []).append(line)
    return table


def _dotless(text: str) -> str:
    """去掉间隔号（``魔·关羽`` → ``魔关羽``）：素材盘目录名不带 ``·``。"""
    return text.replace("·", "")


def _split_circled(skill: str) -> tuple[str, str | None]:
    """``鸷烈境①`` → ``("鸷烈境", "①")``；尾字不是圈号 ⇒ 原样、无变体。"""
    if len(skill) > 1 and skill[-1] in CIRCLED:
        return skill[:-1], skill[-1]
    return skill, None


def _folder_line(path: Path, hero_dir_name: str = "") -> FolderLine | None:
    """一条台词文件 → :class:`FolderLine`（四种命名都认；都不匹配 ⇒ ``None``）。

    先试散装命名：它更严格（第三段必须是台词文本），整段录音的文件永远不会被它误吃——
    ``锋于禁_定乱_01.mp3`` 在它眼里是"技能 锋于禁 + 序号 定乱"，序号不是数字，匹配失败。

    ``hero_dir_name`` = 武将目录名：只用来区分"三段式"的两种意思（:data:`SUB_LINES`：
    首段 ≠ 目录名 ⇒ ``<类别>_<子效果>_<n>``）。
    """
    matched = HERO_LINES.match(path.name)
    if matched is not None:
        skill, variant = _split_circled(matched.group("skill"))
        return FolderLine(
            skill=skill,
            index=int(matched.group("index")),
            path=path,
            variant=variant,
        )
    sub = SUB_LINES.match(path.name)
    if sub is not None and _dotless(sub.group("skill")) != _dotless(_folder_hero_name(hero_dir_name)):
        return FolderLine(
            skill=sub.group("skill"),
            index=int(sub.group("index")),
            path=path,
            variant=sub.group("variant"),
        )
    matched = RECORDED.match(path.name)
    if matched is None:
        # 皮肤段（mo-caozhi 票 01 / §0 G）：``<武将>_<皮肤>_<类别>_<两位编号>.mp3``
        # （``魔曹植_情逆万古_愁醴_01.mp3``）。判据用既有的 :data:`SKIN`（素材盘旧盘那边
        # 早就在用同一条命名）；只收**类别**是技能名的那一档，皮肤段本身不参与归属。
        matched = SKIN.match(path.name)
        if matched is not None:
            skill, variant = _split_circled(matched.group("skill"))
            return FolderLine(
                skill=skill,
                index=int(matched.group("index")),
                path=path,
                variant=variant,
            )
        # 无编号的结局语音（``魔曹植_阵亡.mp3`` / ``魔曹植_情逆万古_胜利.mp3``，§0 G 的
        # 「其余 4 个无编号文件」）：类别就是 阵亡 / 胜利，序号恒 0。
        ending = ENDING.match(path.name)
        if ending is None:
            labelled = CATEGORY_LINES.match(path.name)
            if labelled is None:
                return None
            return FolderLine(
                skill=labelled.group("category"),
                index=0,
                path=path,
                recorded=True,
            )
        # 两套来源（无皮肤段的 / 带皮肤段的）**都要留**：落点文件名带序号，故序号必须
        # 互异，否则后一条会覆盖前一条（§0 G 明令不许互相覆盖）。序号只用来分槽，
        # **不表达先后**——两条都进同一个 `voice/<类别>/`，播放时按种子确定性选一。
        return FolderLine(
            skill=ending.group("ending"),
            index=1 if ending.group("skin") else 0,
            path=path,
        )
    tag = matched.group("tag")
    skill, circled = _split_circled(matched.group("skill"))
    return FolderLine(
        skill=skill,
        index=int(matched.group("index")),
        path=path,
        variant=circled if circled is not None else (tag if tag in AWAKENED_VARIANTS else None),
        recorded=True,
    )


def plan_for(
    heroes: list[dict],
    source: dict[str, dict[str, list[Path]]],
    skins: dict[str, dict[str, list[tuple[str, Path]]]] | None = None,
    folder_source: dict[str, dict[str, list[FolderLine]]] | None = None,
) -> list[Plan]:
    """按"显示名 → 真名"**逐技能**匹配出全部待搬文件。

    两个名字的素材表要**合并**而不是二选一：素材盘里 `界华雄` 目录存在（只有恃勇），
    而「耀武」的台词挂在 `华雄` 名下（真名复用）——按"显示名命中就整个用它"会把耀武漏掉。

    **优先级**（homebrew-voice-awakened 票 01）：某一格（技能 / 阵亡 / 胜利）只要有"整段录音"
    （:attr:`FolderLine.recorded`），就整格用素材目录、不再看 ``skill_audio``（换嗓 = 整份换，
    不许新旧两条混着随机抽）；没有整段录音时照旧是 ``skill_audio`` 优先、散装台词补空档。
    """
    plans: list[Plan] = []
    for hero in heroes:
        name = str(hero["name"])
        true_name = str(hero.get("true_name") or name)
        candidates = _candidate_keys(name, true_name)
        # ``source`` 的键是小写（素材盘的武将段统一 casefold），查表必须同样 casefold：
        # ``sp庞统_展骥`` 才吃得到显示名 ``SP庞统``。
        tables = [(label, source.get(key.casefold()) or {}) for label, key in candidates]

        def pick(key: str) -> tuple[list[Path], str]:
            """按**显示名 → 去版字尾 → 真名**的顺序找；返回 ``(文件, 来源标签)``。

            顺序是硬口径（skills-voice 匹配修复）：素材盘的键是 OL 武将名，仓里的显示名常带
            版字尾。少了"去版字尾"这一档，``界徐盛移动版`` 会直接掉到真名 ``徐盛``——
            于是**界版用了标版的嗓**（全仓曾一次错 15 条技能对）。
            """
            for label, table in tables:
                hit = table.get(key)
                if hit:
                    return hit, label
            if skins:
                # 皮肤兜底（**只在原皮一条都没有时**）：取字典序第一个皮肤，结果确定。
                # 注意变量名：``pick`` 的参数 ``key`` 是**技能名**，这里的 ``hero_key`` 才是
                # 武将键——两者混用过一次，结果是兜底永远取不到（黄月英【集智】曾因此静音）。
                for _label, hero_key in candidates:
                    table = skins.get(hero_key.casefold()) or {}
                    hit = table.get(key)
                    if hit:
                        skin_name, _path = sorted(hit)[0]
                        return [path for _skin, path in sorted(hit)], f"皮肤兜底（{skin_name}）"
            return [], "显示名"

        def folder_rows(key: str) -> list[FolderLine]:
            """这一格在武将素材目录里的全部台词（显示名 → 去版字尾 → 真名的顺序，先命中先用）。"""
            if not folder_source:
                return []
            for _label, hero_key in candidates:
                rows = (folder_source.get(hero_key.casefold()) or {}).get(key)
                if rows:
                    return _with_folder_variants(name, key, list(rows))
            return []

        def folder_plans(key: str, rows: list[FolderLine]) -> list[Plan]:
            """素材目录的台词 → 计划行（``variant`` 有值就落 ``voice/<技能>/<变体>/``）。"""
            base = OUT / true_name / name / "voice" / key
            return [
                Plan(
                    name,
                    true_name,
                    key,
                    row.path,
                    (base / row.variant if row.variant else base)
                    / f"{name}_{key}_{row.index}.mp3",
                    "整段录音" if row.recorded else "武将素材目录",
                )
                for row in sorted(rows, key=lambda item: (item.variant or "", item.index))
            ]

        def recorded_only(key: str) -> list[FolderLine]:
            """整段录音（有则整格压过 ``skill_audio``；同格里散装那些不再参与）。"""
            return [row for row in folder_rows(key) if row.recorded]

        for category in CATEGORIES:
            recorded = recorded_only(category)
            if recorded:
                plans.extend(folder_plans(category, recorded))
                continue
            files, via = pick(category)
            folder = OUT / true_name / name / "voice" / category
            if files:
                for path in files:
                    plans.append(Plan(name, true_name, category, path, folder / path.name, via))
            else:
                plans.extend(folder_plans(category, folder_rows(category)))
        for skill in hero.get("skills") or []:
            skill_name = str(skill["name"])
            source_name = SOURCE_ALIASES.get(
                f"hero.{hero['id']}.{skill['id']}", skill_name
            )
            recorded = recorded_only(source_name)
            if recorded:
                plans.extend(folder_plans(skill_name, recorded))
                continue
            files, via = pick(source_name)
            if not files:
                # `skill_audio` 里没有 ⇒ 看武将素材目录（散装台词只补空档，见 docstring）。
                plans.extend(folder_plans(skill_name, folder_rows(source_name)))
                continue
            folder = OUT / true_name / name / "voice" / skill_name
            variants = VARIANTS.get(f"hero.{hero['id']}.{skill['id']}") or {}
            for path in files:
                matched = ORIGINAL.match(path.name)
                index = int(matched.group("index")) if matched else 0
                variant = variants.get(index)
                target = folder / variant / path.name if variant else folder / path.name
                plans.append(Plan(name, true_name, skill_name, path, target, via))
    return plans


def _candidate_keys(name: str, true_name: str) -> list[tuple[str, str]]:
    """解析顺序：(标签, 键)。**显示名 → 去版字尾 → 真名 → 素材别名**，去重保序（全小写比较）。"""
    ordered: list[tuple[str, str]] = [("显示名", name)]
    # 去间隔号（魔·关羽）：素材盘目录名不带 ``·``（``魔关羽√``），显示名带（``魔·关羽``）。
    ordered.append(("去间隔号", _dotless(name)))
    stripped = name
    for suffix in SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            stripped = name[: -len(suffix)]
            ordered.append(("去版字尾", stripped))
            break
    ordered.append(("真名", true_name))
    # 素材别名（script-batch-2 票 05）排在**真名之后**：真名自己有这条台词时仍以真名为准，
    # 别名只补"真名下没有"的空档（界徐庶【潜心】的嗓归档在 SP徐庶 名下）。
    for alias, owner in HERO_ALIASES.items():
        if owner.casefold() == true_name.casefold():
            ordered.append(("素材别名", alias))
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for label, key in ordered:
        folded = key.casefold()
        if not key or folded in seen:
            continue
        seen.add(folded)
        unique.append((label, key))
    return unique


def existing_voice_files() -> set[Path]:
    """``pic/portraits/**/voice/`` 下今天的全部 mp3（相对 ``OUT``，posix 形式）。"""
    found: set[Path] = set()
    for folder in OUT.glob("*/*/voice"):
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.mp3"):
            found.add(path.relative_to(OUT))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="build-skill-voices",
        description="把素材盘里的原皮技能台词整理成 pic/portraits/<真名>/<显示名>/voice/<技能>/。",
    )
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC, help=f"素材盘（缺省 {DEFAULT_SRC}）")
    parser.add_argument(
        "--folder-src",
        type=Path,
        default=DEFAULT_SRC.parent,
        help=f"武将素材目录（``<包>/<武将>√/台词/``；缺省 {DEFAULT_SRC.parent}）",
    )
    parser.add_argument("--check", action="store_true", help="只核差集、不写盘（不一致即非零退出）")
    parser.add_argument("--dry-run", action="store_true", help="打印计划、不写盘")
    parser.add_argument("--force", action="store_true", help="目标字节不同也覆盖")
    parser.add_argument(
        "--prune",
        action="store_true",
        help="删掉 voice/ 里不在本次计划内的 mp3（改过匹配规则后清旧拷贝；先 --dry-run 看清单）",
    )
    parser.add_argument(
        "--list-borrowed",
        action="store_true",
        help="列出\"借真名\"的条目（显示名没有这条台词、回落到真名）",
    )
    args = parser.parse_args(argv)

    if not args.src.is_dir():
        print(f"素材盘不存在：{args.src}（未改动 {OUT}）", file=sys.stderr)
        return 1
    heroes = load_heroes()
    source, skins = scan_source(args.src)
    folder_source = scan_hero_folders(args.folder_src)
    plans = plan_for(heroes, source, skins, folder_source)
    # 两个来源可能指向**同一个**落点（同一技能同序号）：去重保序，先到先得（`skill_audio` 在前）。
    seen_targets: set[Path] = set()
    unique_plans: list[Plan] = []
    for plan in plans:
        if plan.target in seen_targets:
            continue
        seen_targets.add(plan.target)
        unique_plans.append(plan)
    plans = unique_plans
    planned = {plan.target.relative_to(OUT) for plan in plans}
    current = existing_voice_files()

    missing = sorted(planned - current)
    extra = sorted(current - planned)
    stale = [p for p in plans if p.target.exists() and p.target.read_bytes() != p.source.read_bytes()]
    skills = {(plan.hero_name, plan.skill) for plan in plans if plan.skill not in CATEGORIES}
    no_voice = [
        (hero["name"], skill["name"])
        for hero in heroes
        for skill in (hero.get("skills") or [])
        if (str(hero["name"]), str(skill["name"])) not in skills
        and (str(hero.get("true_name") or hero["name"]), str(skill["name"])) not in skills
    ]
    total = sum(plan.source.stat().st_size for plan in plans if not plan.target.exists())
    skill_plans = [plan for plan in plans if plan.skill not in CATEGORIES]
    print(
        f"素材盘 {sum(len(files) for rows in source.values() for files in rows.values())} 个原皮 mp3；"
        f"仓内武将 {len(heroes)} 个；技能文件 {len(skill_plans)} 个 / "
        f"类别文件 {len(plans) - len(skill_plans)} 个（{'、'.join(CATEGORIES)}）"
    )
    print(
        f"待搬 {len(missing)} / 已在位 {len(planned) - len(missing)} / "
        f"手动新增 {len(extra)} / 字节不同 {len(stale)}"
    )
    print(f"没素材的技能对 {len(no_voice)} 条（详见 tools/voice-gap.py）")
    skin_fallback = [plan for plan in plans if str(plan.via).startswith("皮肤兜底")]
    if skin_fallback:
        print(
            f"皮肤兜底 {len(skin_fallback)} 个文件（原皮一条都没有，用皮肤名下那一条；"
            f"{sorted({plan.skill for plan in skin_fallback})}）"
        )
    borrowed = [plan for plan in plans if plan.via == "真名"]
    print(f"借真名 {len(borrowed)} 个文件（显示名 / 去版字尾 都没有、回落到真名；--list-borrowed 看清单）")
    if args.list_borrowed:
        for plan in borrowed:
            print(f"  {plan.hero_name:<14}{plan.skill:<8}← {plan.source.name}")

    if args.check:
        for relative in extra:
            print(f"  {MANUAL_NOTE}：{relative.as_posix()}")
        for plan in stale:
            print(f"  不一致：{plan.target.relative_to(OUT).as_posix()}")
        print(f"  待搬：{len(missing)} 个文件")
        if missing or stale:
            return 1
        print("一致：素材盘的每一条都已在位（手动新增不影响判定）")
        return 0

    if args.dry_run:
        for plan in plans:
            if plan.target.relative_to(OUT) in missing:
                print(f"  {plan.source.name} → {plan.target.relative_to(ROOT).as_posix()}")
        print(f"（dry-run：未写盘，待搬 {len(missing)} 个，约 {total / 1048576:.2f} MB）")
        return 0

    pruned = 0
    if args.prune:
        for relative in sorted(current - planned):
            target = OUT / relative
            try:
                target.unlink()
                pruned += 1
                print(f"  剪掉：{relative.as_posix()}")
            except OSError:
                print(f"  剪不动（跳过）：{relative.as_posix()}", file=sys.stderr)
    copied = skipped = 0
    for plan in plans:
        if plan.target.exists():
            same = plan.target.read_bytes() == plan.source.read_bytes()
            if same or not args.force:
                skipped += 1
                continue
        plan.target.parent.mkdir(parents=True, exist_ok=True)
        plan.target.write_bytes(plan.source.read_bytes())
        copied += 1
    print(f"复制 {copied} / 跳过 {skipped} / 剪掉 {pruned}" + ("" if args.force else "（其中字节不同的一律未覆盖，加 --force 才盖）"))
    print(f"落点 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

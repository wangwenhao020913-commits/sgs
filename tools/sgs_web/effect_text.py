"""剧本事件「奖惩」的玩家向中文文案（ADR-044）：**服务端渲染，前端只印**。

为什么在这一层：chip 上的字与"进节点回执"里的名字必须同源，而名字（武将技能 / 遗物 /
房间）只有接入层拿得到（``sgs.data`` 的武将表 + 本目录 ``descriptions.json`` 的
``skill_names``）。先例是事件选项灰显的 ``requirement_unmet_reason``——用户可见的句子在
服务端产出、前端不拼第二份，故这里也只留一份实现。

三个出口：

- :func:`effect_text`：一条 ``EventEffect`` → ``(text, details)``。``text`` 是 chip 那一行，
  ``details`` 是"一行一项"的悬浮说明（今天只有 ``upgrade_troop`` 有）；
- :func:`name_of`：``id → 中文显示名``（节点 → 它的房间名 / 房间 / 技能 / 遗物），给
  :func:`sgs.script.compile.enter_node` 的标签回执用（只影响回执文案，不碰规则）；
- :func:`skill_label` / :func:`skill_owner`：一件东西的显示名与拥有者（从 ``script_runs``
  搬来，仍是全仓唯一一份读法）。
"""

from __future__ import annotations

from typing import Final

from sgs.data import (
    CloseNodeEffect,
    CoinsEffect,
    EventEffect,
    GrantRelicEffect,
    GrantSkillEffect,
    MoraleEffect,
    MoraleMaxEffect,
    OpenConvertEffect,
    OpenReachEffect,
    PickSkillEffect,
    RandomTagEffect,
    SetBaguaSlotEffect,
    SetFlagsEffect,
    StartBattleEffect,
    TroopCountEffect,
    UpgradeTroopEffect,
    hero_by_id,
    hero_skill_name,
)
from sgs.script import RunState, lookup

from .display import catalog_skill_name, non_hero_skill_name

__all__ = [
    "RARITY_TEXT",
    "effect_text",
    "name_of",
    "skill_label",
    "skill_owner",
]

RARITY_TEXT: Final = {
    "common": "普通",
    "rare": "稀有",
    "epic": "史诗",
    "legendary": "传说",
}
"""四档稀有度的显示名（chip 的「（史诗）技能 3 选一」读它）。

卡面上的那份（``script-loadout.js:SCRIPT_RARITY_LABELS`` / ``skill-tip.js``）画的是材质与
稀有度标签，与这句 chip 文案不是同一处输出；名字的**取值**仍是 ``sgs.data.Rarity`` 一档一个。
"""

_MINUS: Final = "−"
"""负号用 U+2212（与既有 chip 的「铜钱 −5」同一个字符，不用 ASCII 连字符）。"""


def skill_label(skill_id: str) -> str:
    """技能 / 遗物 id → 中文显示名（武将表反查；查不到就**原样印 id**，不编名字）。

    合成键（``yiji:give:0:0``）只看冒号前那一段——与 ``sgs_web.projection`` 的
    ``_skill_display_name`` 同一个读法。不在武将表里的 id（遗物 ``relic.*``、NPC ``npc.*``、
    将来任何新来源）走同一条 :func:`sgs_web.display.catalog_skill_name` 兜底（M7 票 34）：
    名字只有 ``CATALOG`` 那处定义一个来源，这里也不按前缀特判。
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


def skill_owner(skill_id: str) -> str:
    """技能 id → 拥有者（武将中文名）；遗物 / NPC / 合成键 ⇒ 空串（**不编拥有者**）。"""
    head = skill_id.split(":", 1)[0]
    pieces = head.split(".")
    if len(pieces) >= 3 and pieces[0] == "hero":
        hero = hero_by_id(pieces[1])
        if hero is not None:
            return hero.name
    return ""


def name_of(library: ScriptLibrary, run: RunState):
    """``id → 中文显示名`` 的取名函数（标签回执用；节点按它指向的房间名说）。

    依次认：本大节的节点 id → 房间 id → 技能 / 遗物 id；都不认识就原样印 id。
    ``enter_node`` 只把它用在**回执文案**上——规则判据一个字节都不读它。
    """
    rooms = {room.id: room.name for room in library.rooms}
    nodes: dict[str, str] = {}
    script = lookup.script_of(library, run.script_id)
    layer = lookup.layer_of(script, run.layer_index)
    for node in layer.nodes:
        nodes[node.id] = rooms.get(node.room, node.room)

    def resolve(ident: str) -> str:
        return nodes.get(ident) or rooms.get(ident) or skill_label(ident)

    return resolve


def _signed(amount: int) -> str:
    """``+3`` / ``−2``：正数带 ``+``、负数用 U+2212（与既有 chip 逐字一致）。"""
    return f"+{amount}" if amount >= 0 else f"{_MINUS}{abs(amount)}"


def _room_name(library: ScriptLibrary, room_id: str) -> str:
    """房间 id → 名字；快照里没有（手改档 / 过期）⇒ 原样印 id，不编名字。"""
    return next(
        (room.name for room in library.rooms if room.id == room_id),
        room_id,
    )


def _node_name(library: ScriptLibrary, run: RunState, node_id: str) -> str:
    """节点 id → 它指向的房间名；不在本大节里 ⇒ 原样印 id。"""
    script = lookup.script_of(library, run.script_id)
    layer = lookup.layer_of(script, run.layer_index)
    node = next((item for item in layer.nodes if item.id == node_id), None)
    return node_id if node is None else _room_name(library, node.room)


def _upgrade_lines(effect: UpgradeTroopEffect) -> tuple[str, ...]:
    """升级兵的四项增量各占一行（没填的项不写；技能按条目序去重后顿号连接）。"""
    lines: list[str] = []
    if effect.d_hp_max:
        lines.append(f"体力上限 {_signed(effect.d_hp_max)}")
    if effect.d_armor:
        lines.append(f"护甲 {_signed(effect.d_armor)}")
    if effect.d_start_hand:
        lines.append(f"起手牌 {_signed(effect.d_start_hand)}")
    if effect.skills:
        names = "、".join(skill_label(skill) for skill in dict.fromkeys(effect.skills))
        lines.append(f"追加技能【{names}】")
    return tuple(lines)


def effect_text(
    effect: EventEffect, *, library: ScriptLibrary, run: RunState
) -> tuple[str, tuple[str, ...]]:
    """一条事件效果 → ``(chip 文案, 悬浮说明)``（ADR-044 的文案口径）。

    文案逐条：``铜钱 +18`` / ``设置标签：a、b`` / ``获得技能：仁德`` / ``获得遗物：孙子兵法``
    （随机 ⇒ "随机一件"）/ ``士气 +1`` / ``士气上限 +1`` / ``升级兵``（细项进 details）/
    ``开放可达：下一列全部``（随机 ⇒ "下一列随机一个"）/ ``关闭节点：<房间名>`` /
    ``打开转化台`` / ``进入战斗：<战斗房名>`` / ``兵 +1`` / ``（史诗）技能 3 选一`` /
    ``随机获得 2 个标签`` / ``开辟兵法槽 +1``；认不出的种类（将来新增、旧前端）印
    ``未知后果（<kind>）``——**永远不把英文 kind 直接露给玩家**。
    """
    if isinstance(effect, CoinsEffect):
        return f"铜钱 {_signed(effect.amount)}", ()
    if isinstance(effect, SetFlagsEffect):
        return f"设置标签：{'、'.join(effect.flags)}", ()
    if isinstance(effect, GrantSkillEffect):
        return f"获得技能：{skill_label(effect.skill)}", ()
    if isinstance(effect, GrantRelicEffect):
        if effect.relic is None:
            return "获得遗物：随机一件", ()
        return f"获得遗物：{skill_label(effect.relic)}", ()
    if isinstance(effect, MoraleEffect):
        return f"士气 {_signed(effect.delta)}", ()
    if isinstance(effect, MoraleMaxEffect):
        return f"士气上限 {_signed(effect.delta)}", ()
    if isinstance(effect, UpgradeTroopEffect):
        return "升级兵", _upgrade_lines(effect)
    if isinstance(effect, OpenReachEffect):
        scope = "下一列全部" if effect.scope == "all" else "下一列随机一个"
        return f"开放可达：{scope}", ()
    if isinstance(effect, CloseNodeEffect):
        return f"关闭节点：{_node_name(library, run, effect.node)}", ()
    if isinstance(effect, OpenConvertEffect):
        return "打开转化台", ()
    if isinstance(effect, StartBattleEffect):
        return f"进入战斗：{_room_name(library, effect.battle)}", ()
    if isinstance(effect, TroopCountEffect):
        return f"兵 {_signed(effect.delta)}", ()
    if isinstance(effect, PickSkillEffect):
        prefix = ""
        if effect.rarity is not None:
            label = RARITY_TEXT.get(str(getattr(effect.rarity, "value", effect.rarity)), "")
            prefix = f"（{label}）" if label else ""
        return f"{prefix}技能 {effect.count} 选一", ()
    if isinstance(effect, RandomTagEffect):
        verb = "随机获得" if effect.mode == "grant" else "随机失去"
        return f"{verb} {effect.count} 个标签", ()
    if isinstance(effect, SetBaguaSlotEffect):
        return f"开辟兵法槽 {_signed(effect.count)}", ()
    return f"未知后果（{getattr(effect, 'kind', '')}）", ()

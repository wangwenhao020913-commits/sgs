"""技能目录（M7 票 01）：编辑器技能选择器与浮层第二来源的**唯一**拼装处。

``GET /api/skill-catalog`` 只回答一件事：**编辑器里能填哪些技能、每一条怎么显示**。
本模块把这份清单从数据面拼出来，``serve.py`` 只留一条 GET 路由（与 ``/api/heroes`` 同段）。

收录判据是**载体**（``SkillDef.carrier``）而不是 id 前缀：

- ``CarrierKind.HERO``：把武将表里**已实现**的 238 条技能按「武将表顺序 → 表内技能顺序」
  摊平，名字走 :func:`sgs.data.hero_skill_names`，拥有者 / 势力取那名武将；
- ``CarrierKind.NPC``：``CATALOG`` 里的 4 条 NPC 技能，按 ``CATALOG`` 顺序接在最后；
  名字走 :func:`sgs_web.display.catalog_skill_name`（= ``SkillDef.requirement`` 效果句，
  **不另造短名映射**），拥有者固定为 :data:`NPC_OWNER`、势力为 ``None``。

装备（22）/ 遗物（6）/ 标记（3）/ 牌标签（1）**不进**：它们的载体都不是 HERO / NPC。
``desc`` 一律走 :func:`sgs_web.descriptions.display_skill_description`——服务端在这里就裁掉
「本仓实现 / 本仓裁定…」注记，前端因此**零正则、零截断**。

**非武将技能的显示名**（M8 票 07 的定义 / 票 13 的下发）住在回包的第二栏
``non_hero_skill_names``：6 条遗物 + 全部副本全局技能，由
:func:`sgs_web.display.script_skill_names` 拼；**遗物不进这 238 行**（载体不是 HERO / NPC）。

只读、无参数、无副作用：每次调用现拼一份（238 + 4 条），不缓存到文件 / 模块级可变状态。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

from sgs.data import GlobalSkill, hero_skill_names, load_hero_tables
from sgs.skills import CATALOG, CarrierKind

from .descriptions import display_skill_description
from .display import catalog_skill_name, script_skill_names

__all__ = ["NPC_OWNER", "skill_catalog", "skill_catalog_payload"]

NPC_OWNER: Final[str] = "副本 NPC"
"""NPC 技能行的拥有者显示名（四条 NPC 技能没有武将拥有者）。"""


def _hero_rows() -> list[dict[str, Any]]:
    """238 条武将技能行：顺序 = 武将表顺序 → 表内技能顺序（与数据文件同源）。"""
    rows: list[dict[str, Any]] = []
    for table in load_hero_tables():
        for hero in table.heroes:
            for skill_id, name in hero_skill_names(hero).items():
                definition = CATALOG.get(skill_id)
                if definition is None or definition.carrier is not CarrierKind.HERO:
                    # 判据是载体：武将表里将来若引用非 HERO 载体（标记 / 牌标签…）的技能，
                    # 它不能混进这份「技能目录」。
                    continue
                rows.append(
                    {
                        "id": skill_id,
                        "name": name,
                        "owner": hero.name,
                        "owner_id": hero.id,
                        "kingdom": hero.kingdom.value,
                        "carrier": definition.carrier.value.lower(),
                        "desc": display_skill_description(skill_id),
                    }
                )
    return rows


def _npc_rows() -> list[dict[str, Any]]:
    """4 条 NPC 技能行：按 ``CATALOG`` 顺序接在武将技能之后。"""
    rows: list[dict[str, Any]] = []
    for skill_id, definition in CATALOG.items():
        if definition.carrier is not CarrierKind.NPC:
            continue
        rows.append(
            {
                "id": skill_id,
                "name": catalog_skill_name(skill_id) or skill_id,
                "owner": NPC_OWNER,
                "owner_id": None,
                "kingdom": None,
                "carrier": definition.carrier.value.lower(),
                "desc": display_skill_description(skill_id),
            }
        )
    return rows


def skill_catalog() -> list[dict[str, Any]]:
    """``GET /api/skill-catalog`` 的 ``skills`` 数组：238 条武将技能 + 4 条 NPC 技能。"""
    return [*_hero_rows(), *_npc_rows()]


def skill_catalog_payload(global_skills: Iterable[GlobalSkill] = ()) -> dict[str, Any]:
    """``GET /api/skill-catalog`` 的整份载荷（M8 票 13 加了第二栏）。

    ``{"skills": <242 行>, "non_hero_skill_names": {id: 显示名}}``。第二栏 = 6 条遗物 +
    **全部**副本全局技能的显示名，真源是 :func:`sgs_web.display.script_skill_names`
    （遗物短名住 ``descriptions.json`` 的 ``skill_names`` 段；全局技能名是库实体自己的
    ``GlobalSkill.name``）。**遗物 / 全局技能都不进 ``skills``**：那 242 行的形状被既有
    前端与 ``tests/test_web_skill_catalog.py`` 钉住，这条契约不变。
    """
    return {
        "skills": skill_catalog(),
        "non_hero_skill_names": script_skill_names(global_skills),
    }

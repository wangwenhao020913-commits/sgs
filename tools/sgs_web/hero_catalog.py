"""武将目录（M7 打磨批后续）：剧本编辑器「初始角色」选择器的**唯一**拼装处。

``GET /api/hero-catalog`` 只回答一件事：**剧本 ``roster`` 里能点名哪些武将、每一条怎么显示**。
收录判据是**全部武将表里的每一名武将**（:func:`sgs.data.load_hero_tables`），**不看**
``enabled``——剧本校验（``scripts.py`` 的 ``script_library.unknown_hero``）判的就是
「跨全部武将表、**不看** enabled」，编辑器不能比校验更窄：内置剧本「讨伐黄巾军」的
``roster`` 里就有未启用的 ``nengren``（能人志士），开局页的 ``/api/heroes``（启用并集）
取不到它。

与 ``/api/skill-catalog`` 同姿态：只读、无参数、无副作用，每次调用现拼一份（122 行），
不缓存到文件 / 模块级可变状态。名字 / 真名 / 势力 / 版本全部来自武将表，前端不抄第二份。
"""

from __future__ import annotations

from typing import Any

from sgs.data import load_hero_tables

__all__ = ["hero_catalog_rows"]


def hero_catalog_rows() -> list[dict[str, Any]]:
    """``GET /api/hero-catalog`` 的 ``heroes`` 数组：全部武将表的顺序摊平。

    一行 = 编辑器选择器要显示 / 检索的那几个字段：

    - ``id``：剧本 ``roster`` 里写的那个稳定引用名（检索键之一）；
    - ``name``：中文显示名（检索键之一）；同一个中文名的标准 / 界两版各占一行；
    - ``true_name``：真名（同一真名的版本共用；检索键之一，界面用它说明"这是哪一版"）；
    - ``kingdom`` / ``version`` / ``enabled``：势力、版本标记、启用门控（**只展示**——
      选择器不按 ``enabled`` 过滤，见模块文档）；
    - ``hp`` / ``hp_max``：开局体力读数（``hp`` 缺省补成上限，与 ``/api/heroes`` 同口径）。
    """
    rows: list[dict[str, Any]] = []
    for table in load_hero_tables():
        for hero in table.heroes:
            rows.append(
                {
                    "id": hero.id,
                    "name": hero.name,
                    "true_name": hero.true_name,
                    "kingdom": hero.kingdom.value,
                    "version": hero.version,
                    "enabled": hero.enabled,
                    "hp": hero.hp if hero.hp is not None else hero.hp_max,
                    "hp_max": hero.hp_max,
                }
            )
    return rows

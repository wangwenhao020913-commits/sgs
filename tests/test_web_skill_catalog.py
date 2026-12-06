"""技能目录端点（M7 票 01）：``GET /api/skill-catalog`` 的 282 条与只读保证。

判据全部落在**数据面的真实产出**上（``load_hero_tables`` / ``CATALOG`` / ``npc_skill_ids``），
不抄一份 278 条名单：

- 282 = 278 条**武将牌上已实现**的技能 + 4 条 NPC 技能（载体判据，不是 id 前缀）；
  数字随每一票加武将往后长（huangfusong 票 01 的 3 条、zhujun 票 01 的 3 条各进一格；
  神马超 3 条；背水批 4 条——陈武董袭 2 + 谋田豫 2（震袭 / 扬师）。这个文件**不在任何
  门禁票档里**，故它的数字要手工跟——别以它为真源，真源是 `tests/test_hero_catalog.py`
  的规模；神姜维四条 2026-12-04 起计入，陆抗【谦节】2026-12-05 起计入；
  势钟会四条（挟志 / 迂难 / 克昌 / 肆恣）2026-12-07 起计入）；
- M8 票 13：回包多一栏 ``non_hero_skill_names``（6 条遗物 + 全部副本全局技能的显示名），
  **这 278 行的形状不变**（遗物 / 全局技能不进武将目录）；
- 每条的 ``id`` 在 ``CATALOG`` 里，``name`` / ``owner`` 非空；
- ``desc`` 逐字等于 :func:`sgs_web.descriptions.display_skill_description`（服务端裁过的那份），
  且不含「本仓」；装备 / 遗物 / 标记 / 牌标签一个都不进；
- NPC 四条：``owner == "副本 NPC"``、``kingdom is None``、名字取 ``requirement`` 效果句；
- 顺序稳定（连续两次调用逐项相同，武将段在 NPC 段之前）；
- 端点只读：GET 之后 ``runs/`` 里一个文件都不多、不少。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import hero_skill_names, load_hero_tables  # noqa: E402
from sgs.skills import CATALOG, npc_skill_ids  # noqa: E402
from sgs_web.descriptions import display_skill_description  # noqa: E402
from sgs_web.skill_catalog import NPC_OWNER, skill_catalog  # noqa: E402


def _implemented_hero_skill_ids() -> frozenset[str]:
    """「武将牌上已实现的技能」——测试侧独立从武将表派生（不复用被测模块的私有集合）。

    与 ``sgs.data.values`` 的语义门同一条：武将表里出现、且 ``CATALOG`` 里有定义的技能。
    今天恰好 278 条；若哪天有武将引用未实现的 id，这条派生会跟着变、目录断言因此会红
    （不是抄一份 278 的固定名单）。
    """
    found: set[str] = set()
    for table in load_hero_tables():
        for hero in table.heroes:
            for skill_id in hero_skill_names(hero):
                if skill_id in CATALOG:
                    found.add(skill_id)
    return frozenset(found)


def test_the_catalog_is_the_242_implemented_hero_skills_plus_the_npc_skills() -> None:
    rows = skill_catalog()
    hero_ids = _implemented_hero_skill_ids()
    npc = npc_skill_ids()
    expected = hero_ids | npc

    # shiji-yan-shenjiangwei 票 01：神姜维四条（星魂 / 天涛 / 神霈 / 回天）⇒ 238 → **242**，
    # 目录 242 → **246**。上一轮只跑了 content / engine 档，web 档的这两条没跑到。
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】⇒ 246 → **247**（目录 250 → **251**）。
    # zhugejin-sp-mou 票 01：诸葛瑾【弘援】/【明哲】⇒ 259 → **261**（目录 263 → **265**）；
    # 票 05：诸葛瑾【缓释】⇒ 261 → **262**（目录 265 → **266**）。
    # mou-gong-zhi-mouliubei 票 01：谋刘备【仁德】/【激将】⇒ 262 → **264**（目录 266 → **268**）；
    # 票 03：【章武】收编 ⇒ 264 → **265**（目录 268 → **269**）——**本行上一轮漏同步**：
    # 那两条谋技能是 content / engine 档跑的，web 档没跑到（与上面两段同型）。
    # bingshi-shi-zhonghui 票 12：势钟会四条（挟志 / 迂难 / 克昌 / 肆恣）⇒ +4；
    # 本文件记的 268 在 base 上已比真值（274）少 6 条（早期合并从未同步：它不在任何门禁
    # 票档里，只有全量档才跑到）⇒ 当前真值 **278**（目录 **282**）。closeout 轮一次对齐。
    assert len(hero_ids) == 278, f"武将牌上已实现的技能条数不对：{len(hero_ids)}"
    assert len(npc) == 4, f"NPC 技能应为 4 条：{sorted(npc)}"
    assert len(rows) == 282, f"技能目录条数不对：{len(rows)}"
    assert {row["id"] for row in rows} == expected, (
        "目录 id 集合必须等于「武将牌上已实现的技能」∪ npc_skill_ids()："
        f"多 {sorted({row['id'] for row in rows} - expected)} / "
        f"少 {sorted(expected - {row['id'] for row in rows})}"
    )
    assert all(row["id"] in CATALOG for row in rows), "每条的 id 都必须在 CATALOG 里"


def test_the_catalog_excludes_equipment_relics_markers_and_card_tags() -> None:
    ids = [row["id"] for row in skill_catalog()]

    assert not [skill_id for skill_id in ids if skill_id.startswith("equip.")], "装备技能不进目录"
    assert not [skill_id for skill_id in ids if skill_id.startswith("relic.")], "遗物不进目录"
    assert not [skill_id for skill_id in ids if skill_id.endswith("_mark")], "标记不进目录"
    # 判据是载体：那四类（装备 22 / 遗物 6 / 标记 3 / 牌标签 1）的 carrier 都不是 HERO / NPC。
    assert {CATALOG[skill_id].carrier.value.lower() for skill_id in ids} == {"hero", "npc"}


def test_every_catalog_row_has_a_name_owner_and_the_server_trimmed_description() -> None:
    for row in skill_catalog():
        assert isinstance(row["id"], str) and row["id"], f"目录行缺 id：{row}"
        assert isinstance(row["name"], str) and row["name"].strip(), f"目录行缺 name：{row}"
        assert isinstance(row["owner"], str) and row["owner"].strip(), f"目录行缺 owner：{row}"
        assert row["desc"] == display_skill_description(row["id"]), (
            f"{row['id']} 的 desc 必须逐字等于 display_skill_description："
            f"{row['desc']!r} != {display_skill_description(row['id'])!r}"
        )
        assert "本仓" not in row["desc"], f"{row['id']} 的 desc 里还留着实现注记：{row['desc']!r}"


def test_npc_rows_show_the_requirement_sentence_without_a_hero_owner() -> None:
    npc_rows = [row for row in skill_catalog() if row["id"] in npc_skill_ids()]
    assert len(npc_rows) == 4
    for row in npc_rows:
        definition = CATALOG[row["id"]]
        assert row["owner"] == NPC_OWNER == "副本 NPC", f"NPC 行的拥有者：{row}"
        assert row["kingdom"] is None, f"NPC 行没有势力：{row}"
        assert row["name"] == definition.requirement, (
            f"NPC 名字必须取 requirement 效果句（不另造短名映射）：{row}"
        )
        assert row["carrier"] == "npc"
        assert row["owner_id"] is None, "NPC 没有武将拥有者 id"


def test_the_catalog_order_is_stable_and_heroes_come_before_npcs() -> None:
    first = skill_catalog()
    second = skill_catalog()
    assert [row["id"] for row in first] == [row["id"] for row in second], "目录顺序必须稳定"

    carriers = [row["carrier"] for row in first]
    assert carriers.index("npc") == carriers.count("hero"), "NPC 四条接在武将段之后"

    hero_ids_in_table_order: list[str] = []
    for table in load_hero_tables():
        for hero in table.heroes:
            for skill_id in hero_skill_names(hero):
                if skill_id in CATALOG:
                    hero_ids_in_table_order.append(skill_id)
    assert [row["id"] for row in first[: len(hero_ids_in_table_order)]] == hero_ids_in_table_order, (
        "武将段按「武将表顺序 → 表内技能顺序」摊平"
    )


def _handler_socket(raw: bytes):
    import io as _io

    class _Buffer(_io.BytesIO):
        def close(self):  # handler.finish() 会关流；响应还要读，故忽略关闭
            pass

    class _Socket:
        def __init__(self, payload: bytes) -> None:
            self._reader = _Buffer(payload)
            self._writer = _Buffer()

        def makefile(self, mode, *args, **kwargs):  # noqa: ANN002, ANN003 - 基类签名
            return self._reader if "r" in mode else self._writer

        def sendall(self, data: bytes) -> None:
            self._writer.write(data)

    return _Socket(raw)


def _get(registry, path: str) -> tuple[int, dict]:
    """把一条 GET 交给**真的** ``serve._Handler``（与 ``test_web_script`` 同一条缝）。"""
    from sgs_web.serve import _Handler

    raw = (f"GET {path} HTTP/1.1\r\nHost: test\r\n\r\n").encode("ascii")
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry})
    socket = _handler_socket(raw)
    handler_cls(socket, ("127.0.0.1", 0), None)
    response = socket._writer.getvalue()
    header, _, body = response.partition(b"\r\n\r\n")
    status = int(header.split(b" ", 2)[1])
    return status, json.loads(body.decode("utf-8"))


def test_the_non_hero_display_names_ride_along_outside_the_246_rows(tmp_path: Path) -> None:
    """M8 票 07 的真源 + 票 13 的下发：6 条遗物 + 全部副本全局技能各给**显示名**。

    位置约定：``skills`` 仍是 278 行武将 / NPC 技能（**遗物一条都不进**）；非武将技能的
    显示名另放 ``non_hero_skill_names`` 一栏（``{id: 显示名}``），由
    :func:`sgs_web.display.script_skill_names` 拼（遗物短名 = ``descriptions.json`` 的
    ``skill_names`` 段；全局技能名 = 库实体自己的 ``GlobalSkill.name``，**不读价值表**）。
    """
    from sgs.data import load_builtin_script_library
    from sgs_web import display
    from sgs_web.serve import GameRegistry

    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    registry = GameRegistry(runs_dir=runs_dir)
    library = load_builtin_script_library()

    status, body = _get(registry, "/api/skill-catalog")

    assert status == 200
    assert body["skills"] == skill_catalog(), "这几行的形状一个字节都不动"
    # bug-batch-2026q5 票 08：陆抗移动版【谦节】⇒ 250 → 251。
    # zhugejin-sp-mou 票 01：诸葛瑾两条 ⇒ 263 → 265；票 05：缓释 ⇒ 265 → 266；
    # 票 02：谋诸葛瑾三条 ⇒ 266 → 269。
    # mou-gong-zhi-mouliubei 票 01：谋刘备两条 ⇒ 269 → 271；票 03：【章武】⇒ 271 → **272**。
    # bingshi-shi-zhonghui 票 12：势钟会四条 ⇒ +4；另 6 条早期合并漏同步（同上一条测试）
    # ⇒ 当前真值 **282**。
    assert len(body["skills"]) == 282
    names = body["non_hero_skill_names"]
    assert names == display.script_skill_names(library.global_skills), (
        "下发的那一栏就是 display.script_skill_names 原样（端点是薄壳，不另拼一份）"
    )
    assert set(display.NON_HERO_SKILL_NAMES) <= set(names), "六条遗物都有显示名"
    assert set(library.global_skills) and {
        skill.id for skill in library.global_skills
    } <= set(names), "全部副本全局技能也在这一栏"
    for global_skill in library.global_skills:
        assert names[global_skill.id] == global_skill.name, (
            "全局技能名是作者内容（GlobalSkill.name），显示层不另编一份"
        )
    assert not set(names) & {row["id"] for row in body["skills"]}, (
        "遗物 / 全局技能**不进**武将技能目录（278 行仍是那 278 条）"
    )


def test_the_catalog_endpoint_is_a_read_only_get(tmp_path: Path) -> None:
    from sgs_web.serve import GameRegistry

    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    registry = GameRegistry(runs_dir=runs_dir)
    before = sorted(path.name for path in runs_dir.iterdir())

    status, body = _get(registry, "/api/skill-catalog")
    assert status == 200
    assert body["skills"] == skill_catalog(), "端点下发的就是 skill_catalog() 原样（不另拼一份）"

    after = sorted(path.name for path in runs_dir.iterdir())
    assert after == before, f"GET 不许写盘：{before} → {after}"
    assert not list(runs_dir.rglob("*.tmp")), "GET 不许留下临时文件"

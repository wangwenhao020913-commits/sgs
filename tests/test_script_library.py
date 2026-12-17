"""剧本库的加载接缝、内置库与内容指纹（M7 票 14；spec §2 / §7，票 03 §1、§6、§7）。

M7 三段门的**逐条判据**落在 ``tests/data/test_script_library_validation.py``；本文件只钉
"数据面能经 ``sgs.data`` 公开接缝进来"这一层：

- 内置库 ``scripts.huangjin.json`` 走**同一份** ``validate_script_library`` 加载通过
  （票 14 落的是 schema 合法的空壳，票 28 起换成了最小可玩内容；这里的接缝断言不变）；
- ``script_digest`` 是**规范化 dump 的 sha256**：键序 / 空白不同 ⇒ 同一指纹，内容变了 ⇒ 变；
- 新增的公开名进 ``sgs.data.__all__``（深导扫描由 ``tests/test_scaffold.py`` 兜）。

M8 票 01 的新词表（``elite`` / 11 种事件效果 / 条件扩展 / 问号池 / 剧本级全局技能 /
``Event.columns`` / schema 2）不另开文件——票面 ``Touches:`` 指定本文件，判据用一份**最小
但合法**的 schema 2 库（:func:`_v2_library`）作地基，走公开接缝 ``validate_script_library`` /
``load_script_library``。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from sgs.data import (
    KNOWN_SCRIPT_SCHEMA_VERSIONS,
    PICK_SKILL_COUNT_MAX,
    RANDOM_TAG_COUNT_MAX,
    SCRIPT_SCHEMA_VERSION,
    GrantRelicEffect,
    PickSkillEffect,
    RandomTagEffect,
    RoomKind,
    ScriptLibrary,
    TagRule,
    library_digest,
    load_builtin_script_library,
    load_script_library,
    script_digest,
    script_library_warnings,
    validate_script_library,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
"""仓根（``tools/sgs_web`` 的 sys.path 引导与内置库路径都以它为起点）。"""

BUILTIN_FILE = REPO_ROOT / "src" / "sgs" / "data" / "files" / "scripts.huangjin.json"
"""内置剧本库的仓内路径（单层 glob 随包：``pyproject.toml:27`` 不用改）。"""

DIGEST_SHAPE = re.compile(r"sha256:[0-9a-f]{64}")
"""``script_digest`` 的形状：``sha256:`` + 64 位小写十六进制。"""


def _reversed_keys(value: Any) -> Any:
    """递归把每个对象的键序**倒过来**（JSON / dict 的键序不该影响指纹）。"""
    if isinstance(value, dict):
        return {key: _reversed_keys(value[key]) for key in reversed(list(value))}
    if isinstance(value, list):
        return [_reversed_keys(item) for item in value]
    return value


def test_the_builtin_shell_loads_through_the_same_validator() -> None:
    """内置库：1 剧本 / 2 大节 / 网格 + 节点边；过整份校验器，清单为空。

    票 14 落的是空壳，票 28 起是**最小可玩内容**——本断言只核接缝与库头，不核内容
    （内容契约在 ``tests/test_script_content.py``）；函数名保留票 14 的引用名。
    """
    library = load_builtin_script_library()

    assert isinstance(library, ScriptLibrary)
    assert library.script_schema_version == SCRIPT_SCHEMA_VERSION == 2, (
        "内置库按 schema 2 重写（M8 票 08）；版本门只收 2"
    )
    assert [script.id for script in library.scripts] == ["huangjin"]
    script = library.scripts[0]
    assert len(script.layers) == 2, "1 剧本 / 2 大节（票 14 的空壳形状沿用）"
    assert all(layer.nodes and layer.edges for layer in script.layers), (
        "每个大节都要有网格与节点边（票 28 的内容契约另核数量与可达性）"
    )
    # 同一份文件走同一个校验函数：内置库是 schema 合法的。
    assert validate_script_library(BUILTIN_FILE.read_text(encoding="utf-8"),
                                   file="files/scripts.huangjin.json") == ()
    # 两条加载路（打包文件 / 给定 JSON）得到同一份库。
    assert library.model_dump(by_alias=True) == load_script_library(
        BUILTIN_FILE.read_text(encoding="utf-8"), file="files/scripts.huangjin.json"
    ).model_dump(by_alias=True)


def test_the_new_loader_seam_is_exported_from_the_data_package() -> None:
    """``sgs.data.__all__`` 更新：新接缝只从这里拿，外部不 import 深层模块。"""
    import sgs.data as data

    for name in (
        "KNOWN_SCRIPT_SCHEMA_VERSIONS",
        "SCRIPT_LIBRARY_FILENAME",
        "SCRIPT_SCHEMA_VERSION",
        "Script",
        "ScriptLibrary",
        "validate_script_library",
        "load_script_library",
        "load_builtin_script_library",
        "script_digest",
        "library_digest",
        "canonical_json",
    ):
        assert name in data.__all__, f"sgs.data.__all__ 少了 {name}"
        assert hasattr(data, name), f"sgs.data 没有导出 {name}"


def test_the_digest_is_the_sha256_of_a_canonical_dump() -> None:
    """规范化 dump 的 sha256：键序 / 缩进不改变指纹，内容一变就变。"""
    library = load_builtin_script_library()
    script = library.scripts[0]
    digest = script_digest(script)

    assert DIGEST_SHAPE.fullmatch(digest), f"指纹形状：{digest!r}"

    # 同一份内容的另一种写法：键序全倒过来 + 重新序列化 ⇒ 同一个指纹。
    reordered = _reversed_keys(json.loads(json.dumps(library.model_dump(by_alias=True))))
    reloaded = load_script_library(reordered, file="reordered.json")
    assert script_digest(reloaded.scripts[0]) == digest
    assert library_digest(reloaded) == library_digest(library)

    # 内容不同 ⇒ 指纹不同（不是空转：版本号 +1 也算语义变更）。
    bumped = script.model_copy(update={"version": script.version + 1})
    assert script_digest(bumped) != digest
    assert script_digest(library.scripts[0]) == digest, "指纹计算不改原对象"


def test_the_library_digest_covers_the_shared_tables_too() -> None:
    """库指纹涵盖共享表：改一个房间 ⇒ 库指纹变，但那一份剧本的指纹不变。"""
    library = load_builtin_script_library()
    rooms = list(library.rooms)
    rooms[0] = rooms[0].model_copy(update={"name": rooms[0].name + "改"})
    changed = library.model_copy(update={"rooms": tuple(rooms)})

    assert library_digest(changed) != library_digest(library)
    assert script_digest(changed.scripts[0]) == script_digest(library.scripts[0])


def test_the_script_version_is_audit_only_and_never_a_gate() -> None:
    """``script.version`` / ``script_digest`` 只做审计：loader 里没有拿它们拒绝的路径。"""
    library = load_builtin_script_library()
    bumped = library.scripts[0].model_copy(update={"version": 99})
    raw = library.model_copy(update={"scripts": (bumped,)}).model_dump(by_alias=True)

    assert validate_script_library(raw) == (), "语义版本 +1 不拒（票 03 §7）"
    assert script_digest(bumped) != script_digest(library.scripts[0]), (
        "版本是内容的一部分：它变 ⇒ 指纹变（审计用途）"
    )


# ---------------------------------------------------------------------------
# M8 票 01：schema 2 的数据面（房间种类 / 事件效果 / 条件 / 问号池 / 剧本级全局技能）
# ---------------------------------------------------------------------------


def _battle() -> dict[str, Any]:
    """一份最小的合法战斗编排（1 名敌人、``rout``）：房间载荷的共用底座。"""
    return {
        "enemies": [{"role": "enemy", "template": "tpl.grunt"}],
        "victory": {"kind": "rout"},
    }


LIBRARY_FILE = "script-library.json"
"""断言里的 ``file`` 恒为这一份（``_errors`` 与警告清单同源）。"""


def _v2_library() -> dict[str, Any]:
    """一份**最小但合法**的 schema 2 库：新实体 / 新效果 / 新种类各出现一次。

    地基不读内置文件（它的内容票 08 才重写）：每条判据只改坏这里的一处，好让"恰好一条新
    错误"成为可读的断言。
    """
    return {
        "script_schema_version": 2,
        "skill_pools": [
            {
                "id": "pool.mix",
                "name": "混合池",
                "skills": ["hero.jie_guanyu.wusheng", "hero.zhaoyun.longdan"],
            }
        ],
        "templates": [
            {
                "id": "tpl.grunt",
                "name": "黄巾喽啰",
                "band": "early",
                "hp": 2,
                "hp_max": 2,
                "initial_skills": [],
                "random": {"pool": "pool.mix", "count": [0, 0]},
            }
        ],
        "events": [
            {
                "id": "ev.a",
                "name": "事件甲",
                "options": [
                    {"text": "收下", "effects": [{"kind": "coins", "amount": 2}]}
                ],
            }
        ],
        "event_pools": [{"id": "ep.a", "name": "事件池甲", "events": ["ev.a"]}],
        "question_pools": [
            {
                "id": "qp.a",
                "name": "问号池甲",
                "entries": [
                    {"source": "event_pool", "event_pool": "ep.a", "weight": 70},
                    {
                        "source": "battle_pool",
                        "battle_rooms": ["room.ambush"],
                        "weight": 20,
                    },
                    {"source": "room", "room": "room.shop", "weight": 10},
                ],
            }
        ],
        "global_skills": [
            {
                "id": "gs.a",
                "name": "全局甲",
                "side": "enemy",
                "scale": {"hp": [0, 1], "draw": [0, 0], "slash": [0, 0]},
            }
        ],
        "rooms": [
            {"id": "room.story", "name": "剧情战", "kind": "story", "battle": _battle()},
            {"id": "room.elite", "name": "精英战", "kind": "elite", "battle": _battle()},
            {
                "id": "room.ambush",
                "name": "遭遇战",
                "kind": "battle",
                "battle": _battle(),
            },
            {"id": "room.event", "name": "村口", "kind": "event", "event_pool": "ep.a"},
            {"id": "room.shop", "name": "集市", "kind": "shop"},
            {
                "id": "room.unknown",
                "name": "岔路",
                "kind": "unknown",
                "pool": [{"source": "room", "room": "room.shop", "weight": 1}],
            },
        ],
        "scripts": [
            {
                "id": "s.a",
                "name": "剧本甲",
                "version": 1,
                "roster": ["nengren", "jie_guanyu", "jie_liubei"],
                "global_skills": [{"skill": "gs.a"}],
                "layers": [
                    {
                        "id": "l.a",
                        "name": "大节甲",
                        "grid": {"rows": 2, "cols": 3},
                        "nodes": [
                            {"id": "n1", "row": 0, "col": 0, "room": "room.story"},
                            {"id": "n2", "row": 1, "col": 2, "room": "room.shop"},
                        ],
                        "edges": [{"from": "n1", "to": "n2"}],
                        "question_pool": "qp.a",
                        "default_scaling": [
                            {
                                "from_col": 0,
                                "hp": [0, 0],
                                "draw": [0, 0],
                                "slash": [0, 0],
                            },
                            {
                                "from_col": 2,
                                "hp": [1, 1],
                                "draw": [0, 0],
                                "slash": [0, 0],
                            },
                        ],
                    }
                ],
            }
        ],
    }


def _errors(raw: Any) -> tuple[Any, ...]:
    """注册给运行期 / 编辑器的**那一个**纯校验函数。"""
    return validate_script_library(raw, file=LIBRARY_FILE)


def _assert_only_error(raw: Any, loc: str, rule_id: str) -> None:
    """改坏一处 ⇒ 恰好一条错误（loc + rule_id）：底座本身是合法的。"""
    errors = _errors(raw)

    assert [(error.loc, error.rule_id) for error in errors] == [(loc, rule_id)]


def test_the_loader_accepts_schema_two_only() -> None:
    """版本门**只收 2**（M8 票 08）：内置库已按 2 重写，v1 文档拒绝且不迁移。

    票 01 曾两个都收（内置库到票 08 才重写）；重写落地后 1 是**已知旧档**，留着它等于让一份
    v1 库按旧语义通过校验、进游戏按新语义炸。
    """
    assert SCRIPT_SCHEMA_VERSION == 2
    assert KNOWN_SCRIPT_SCHEMA_VERSIONS == frozenset({2})
    assert _errors(_v2_library()) == ()
    v1 = _v2_library()
    v1["script_schema_version"] = 1
    assert [(e.loc, e.rule_id) for e in _errors(v1)] == [
        ("/script_schema_version", "version.unknown")
    ]


def test_a_schema_one_document_is_refused_before_its_old_semantics_are_read() -> None:
    """v1 文档连模型都不建：``battle`` 挂节点 / 标 ``is_boss`` 的旧语义没有第二条代码路径。

    （票 01 让 v1 按 v1 语义校验，是为了内置库在重写前照常加载；重写之后那条分岔只会在
    "拿旧库当真"时骗人，故 M8 票 08 连同版本门一起删掉。）
    """
    raw = _v2_library()
    raw["script_schema_version"] = 1
    raw["scripts"][0]["layers"][0]["nodes"][0]["room"] = "room.ambush"
    raw["rooms"][2]["is_boss"] = True

    assert [error.rule_id for error in _errors(raw)] == ["version.unknown"]


def test_a_node_that_points_at_a_battle_room_is_rejected() -> None:
    """``battle``（意外战斗）不许挂节点：只有问号池 / 战斗池（与 ``start_battle``）能引用它。"""
    raw = _v2_library()
    raw["scripts"][0]["layers"][0]["nodes"][0]["room"] = "room.ambush"

    _assert_only_error(
        raw,
        "/scripts/0/layers/0/nodes/0/room",
        "script_library.battle_room_not_a_node",
    )


def test_is_boss_on_an_event_room_is_rejected() -> None:
    """``is_boss`` 的合法载体是剧情战 / 精英战；事件房标 Boss 判红。"""
    raw = _v2_library()
    raw["rooms"][3]["is_boss"] = True

    _assert_only_error(raw, "/rooms/3/is_boss", "script_library.boss_room_not_a_battle")


def test_is_boss_on_an_elite_room_passes() -> None:
    """``elite`` 是新种类，也是 ``is_boss`` 的新合法载体。"""
    raw = _v2_library()
    raw["rooms"][1]["is_boss"] = True

    assert _errors(raw) == ()


def test_an_event_room_may_carry_a_single_event_instead_of_a_pool() -> None:
    """事件房的两形态（M8 票 19）：``event``（固定剧情事件）与 ``event_pool``（池）二选一。

    用户报的是"固定剧情事件没地方挂"：一条神秘商人 / 人妖乱象不该为它造一个只装一条的池，
    "这一格是哪一个事件"应当能从数据里直接读出来。
    """
    raw = _v2_library()
    raw["rooms"][3] = {
        "id": "room.event",
        "name": "村口",
        "kind": "event",
        "event": "ev.a",
    }

    assert _errors(raw) == (), _errors(raw)
    library = load_script_library(raw, file=LIBRARY_FILE)
    room = library.rooms[3]
    assert (room.event, room.event_pool) == ("ev.a", None), (
        f"单个事件的房间：event 是那一条、event_pool 为 null：{room!r}"
    )


def test_an_event_room_with_both_or_neither_payload_is_rejected() -> None:
    """``event`` 与 ``event_pool`` **恰好一个**：都写 / 都不写都判红，``loc`` 指到房间。"""
    both = _v2_library()
    both["rooms"][3]["event"] = "ev.a"
    _assert_only_error(both, "/rooms/3", "script_library.event_room_payload")

    neither = _v2_library()
    del neither["rooms"][3]["event_pool"]
    _assert_only_error(neither, "/rooms/3", "script_library.event_room_payload")


def test_an_event_room_pointing_at_an_unknown_event_is_rejected() -> None:
    """单个事件照事件池的同一套查引用完整性：不在 ``events`` 表里 ⇒ 断链指向引用方。"""
    raw = _v2_library()
    raw["rooms"][3] = {
        "id": "room.event",
        "name": "村口",
        "kind": "event",
        "event": "ev.nowhere",
    }

    _assert_only_error(raw, "/rooms/3/event", "script_library.unknown_event")


EVENT_EFFECTS: dict[str, dict[str, Any]] = {
    "coins": {"kind": "coins", "amount": 3},
    "set_flags": {"kind": "set_flags", "flags": ["paid"]},
    "grant_skill": {"kind": "grant_skill", "skill": "hero.jie_guanyu.wusheng"},
    "grant_relic": {"kind": "grant_relic", "relic": "relic.hand_limit"},
    "morale": {"kind": "morale", "delta": 1},
    "morale_max": {"kind": "morale_max", "delta": 1},
    "upgrade_troop": {
        "kind": "upgrade_troop",
        "d_hp_max": 1,
        "skills": ["hero.zhaoyun.longdan"],
        "d_armor": 1,
        "d_start_hand": 1,
    },
    "open_reach": {"kind": "open_reach", "scope": "all"},
    "close_node": {"kind": "close_node", "node": "n2"},
    "open_convert": {"kind": "open_convert"},
    "start_battle": {"kind": "start_battle", "battle": "room.ambush"},
    "troop_count": {"kind": "troop_count", "delta": 1},
    "pick_skill": {
        "kind": "pick_skill",
        "count": 5,
        "pool": "pool.mix",
        "rarity": "rare",
    },
    "random_tag": {"kind": "random_tag", "mode": "grant", "count": 3},
    "set_bagua_slot": {"kind": "set_bagua_slot", "count": 1},
}
"""15 种事件效果各一条样例（M8 spec §4 的**封闭集**；加新种必须同时改这里）。

票 30 从 11 种加到 13 种：``troop_count{delta}``（兵数量增减）与 ``pick_skill``（X 选一；
票 33 起样例写非缺省的 ``count = 5``，让"候选张数进落盘形状"也在往返里过一遍）。
票 34 加第 14 种 ``random_tag{mode, count}``（用户 2026-12-01「随机授予 / 失去 X 个标签」）。
script-batch-2 票 02 加第 15 种 ``set_bagua_slot{count}``（ADR-041），并让 ``pick_skill``
样例同时带上具名技能池与稀有度 exact（``pool.mix`` 是 ``_v2_library`` 里唯一的技能池）。
函数名沿用票 01 的 11 种锚点：``check_acceptance`` 按名字引用它，改名的代价大于留一个
历史名字（数字由本文件的两条断言钉住）。
"""


def test_the_event_effect_vocabulary_has_eleven_kinds() -> None:
    """效果词表恰好 15 种（票 01 时 11 种，票 30 加两种，票 34 + script-batch-2 各一种）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = list(EVENT_EFFECTS.values())

    library = load_script_library(raw, file=LIBRARY_FILE)
    kinds = [effect.kind for effect in library.events[0].options[0].effects]

    assert kinds == list(EVENT_EFFECTS)
    assert len(EVENT_EFFECTS) == len(kinds) == 15


@pytest.mark.parametrize("kind", sorted(EVENT_EFFECTS))
def test_every_event_effect_round_trips(kind: str) -> None:
    """每种效果都能 load → dump → load 且形状不变（判别联合按 ``kind`` 收口）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [EVENT_EFFECTS[kind]]

    first = load_script_library(raw, file=LIBRARY_FILE).model_dump(
        mode="json", by_alias=True
    )
    effect = first["events"][0]["options"][0]["effects"][0]
    assert effect["kind"] == kind
    assert effect == _expected_effect_dump(kind)
    second = load_script_library(first, file="script-library.json").model_dump(
        mode="json", by_alias=True
    )
    assert second == first


def _expected_effect_dump(kind: str) -> dict[str, Any]:
    """样例的**落盘形状**：``open_reach`` 的 ``column`` 有默认值 ``"next"``，dump 也要带上。"""
    if kind == "open_reach":
        return {"kind": "open_reach", "scope": "all", "column": "next"}
    return dict(EVENT_EFFECTS[kind])


def test_upgrade_troop_without_any_increment_is_rejected() -> None:
    """``upgrade_troop`` 的四个增量字段都可选，但**全都不写**等于空效果 ⇒ 判红。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "upgrade_troop"}]

    _assert_only_error(
        raw,
        "/events/0/options/0/effects/0",
        "script_library.upgrade_troop_empty",
    )


def test_a_troop_count_delta_of_zero_is_rejected() -> None:
    """``troop_count`` 是"补兵 / 掉兵"，``delta == 0`` 是一条什么都不做的效果 ⇒ 判红。

    与 ``upgrade_troop_empty`` 同一口径（语义门、``loc`` 指到效果本身）：静默接受它会让
    "这条事件到底改了什么"变成第二份真相。
    """
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "troop_count", "delta": 0}]

    _assert_only_error(
        raw,
        "/events/0/options/0/effects/0",
        "script_library.troop_count_out_of_range",
    )


@pytest.mark.parametrize("delta", [4, -4, 99])
def test_a_troop_count_delta_beyond_three_is_rejected(delta: int) -> None:
    """``|delta| > 3`` 判红：夹取（0..3）是**显示语义**，指令本身越界说明数据写错了。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "troop_count", "delta": delta}]

    _assert_only_error(
        raw,
        "/events/0/options/0/effects/0",
        "script_library.troop_count_out_of_range",
    )


@pytest.mark.parametrize("delta", [3, -3])
def test_a_troop_count_delta_at_the_band_edge_is_valid(delta: int) -> None:
    """``±3`` 是合法边界（效果本身只表达增减；到 0 / 到 3 的夹取在结算侧）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "troop_count", "delta": delta}]

    assert _errors(raw) == ()


@pytest.mark.parametrize("count", [1, 3, 10])
def test_pick_skill_count_accepts_one_through_ten(count: int) -> None:
    """``pick_skill.count`` 是「X 选一」的 X（用户 2026-12-01：2 / 1 / 甚至 10 都要支持）。

    值域 ``1..10``（:data:`PICK_SKILL_COUNT_MAX`）：1 = 只有一张候选的卡、10 = 十张候选；
    落盘原样带回（构建候选 / 结算都读这一个数）。
    """
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "pick_skill", "count": count}]
    effect = load_script_library(raw, file=LIBRARY_FILE).events[0].options[0].effects[0]

    assert isinstance(effect, PickSkillEffect)
    assert effect.count == count
    assert effect.model_dump(mode="json", by_alias=True) == {
        "kind": "pick_skill",
        "count": count,
    }, "没写的 pool / rarity 不进 JSON（旧形状）"


def test_pick_skill_needs_no_fields() -> None:
    """字段集**恰好**是模型的那几个：不写 ``count`` ⇒ 缺省 3，多写一个键判红。

    函数名是**票 30 的历史锚点**（票 30 的 ``## Answer`` 按名字引用它，
    ``tools/check_acceptance.py`` 核在飞 / 已收口的票）：票 30 落地时 ``pick_skill`` 是
    "无参"的；票 33 给它加了 ``count``（X 选一），所以"无参"这条读法已经过期——本用例改成钉
    "没有**额外**字段"（``extra="forbid"``）与"不写就是既有的三选一"。
    """
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "pick_skill"}]
    effect = load_script_library(raw, file=LIBRARY_FILE).events[0].options[0].effects[0]

    assert effect.count == 3, "不写 count = 既有的三选一"
    assert PICK_SKILL_COUNT_MAX == 10, "值域上界 = 用户点名的「甚至 10 选 1」"
    assert effect.model_dump(mode="json", by_alias=True) == {
        "kind": "pick_skill",
        "count": 3,
    }, "没写的 pool / rarity 不进 JSON（旧形状）"

    bad = _v2_library()
    bad["events"][0]["options"][0]["effects"] = [
        {"kind": "pick_skill", "count": 3, "bonus": 1}
    ]
    assert [error.rule_id for error in _errors(bad)] == ["structure.extra_forbidden"]


@pytest.mark.parametrize(
    ("count", "rule_id"),
    [(0, "structure.greater_than_equal"), (11, "structure.less_than_equal")],
)
def test_pick_skill_count_outside_one_to_ten_is_rejected(
    count: int, rule_id: str
) -> None:
    """``count`` 越界是**加载器**的错误（0 / 11 都拒）：不静默夹到 1..10。

    ``loc`` 带判别联合的 tag（``…/effect/0/pick_skill/count``）——与 ``coins.amount`` 这类
    结构错同一形状（pydantic 的 tagged union 在 loc 里插标签），不是本票另立的读法。
    """
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "pick_skill", "count": count}]

    assert [(error.loc, error.rule_id) for error in _errors(raw)] == [
        (f"/events/0/options/0/effects/0/pick_skill/count", rule_id)
    ]


def test_grant_relic_without_a_written_relic_is_a_random_grant() -> None:
    """``grant_relic.relic`` 可缺省（``None``）：**不写** = 从未拥有的遗物里随机抽一件。

    落盘形状带上 ``relic: null``（与"指定"同一份模型，判别只在有没有值）——不是另立一种
    ``kind``，效果封闭集仍是 13 种。
    """
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [{"kind": "grant_relic"}]
    effect = load_script_library(raw, file=LIBRARY_FILE).events[0].options[0].effects[0]

    assert isinstance(effect, GrantRelicEffect)
    assert effect.relic is None
    assert effect.model_dump(mode="json", by_alias=True) == {
        "kind": "grant_relic",
        "relic": None,
    }


def test_a_written_grant_relic_must_exist_in_the_catalog() -> None:
    """写了 ``relic`` 就是**指定**：仍照旧必须在 ``CATALOG`` 里（断链指向引用方）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [
        {"kind": "grant_relic", "relic": "relic.not-implemented-yet"}
    ]

    _assert_only_error(
        raw, "/events/0/options/0/effects/0/relic", "script_library.unknown_relic"
    )


def test_a_global_skill_must_be_exactly_one_of_scale_or_grant() -> None:
    """``GlobalSkill`` 两形态互斥：``scale`` 与 ``grant`` **恰好一个**（都写 / 都不写判红）。"""
    both = _v2_library()
    both["global_skills"][0]["grant"] = {"skill": "hero.jie_guanyu.wusheng"}
    neither = _v2_library()
    del neither["global_skills"][0]["scale"]

    _assert_only_error(both, "/global_skills/0", "script_library.global_skill_form")
    _assert_only_error(neither, "/global_skills/0", "script_library.global_skill_form")


def test_a_grant_form_global_skill_loads_with_its_when_condition() -> None:
    """``grant{skill}`` + ``when`` 是第二形态：能加载、两个字段都落盘、往返一致。"""
    raw = _v2_library()
    raw["global_skills"][0] = {
        "id": "gs.a",
        "name": "授予甲",
        "side": "ally",
        "grant": {"skill": "hero.jie_guanyu.wusheng"},
        "when": {"morale_min": 3},
    }

    library = load_script_library(raw, file=LIBRARY_FILE)
    full = library.model_dump(mode="json", by_alias=True)
    dumped = full["global_skills"][0]

    assert dumped["grant"] == {"skill": "hero.jie_guanyu.wusheng"}
    assert dumped["when"]["morale_min"] == 3
    assert dumped["scale"] is None
    reloaded = load_script_library(full, file="script-library.json")
    assert reloaded.model_dump(mode="json", by_alias=True)["global_skills"][0] == dumped


def test_a_script_global_skill_reference_must_exist() -> None:
    """``Script.global_skills`` 是剧本级挂点：引用库里的 ``GlobalSkill``，断链判红。"""
    raw = _v2_library()
    raw["scripts"][0]["global_skills"][0]["skill"] = "gs.nowhere"

    _assert_only_error(
        raw,
        "/scripts/0/global_skills/0/skill",
        "script_library.unknown_global_skill",
    )


def test_a_reference_may_only_override_the_scale_of_a_scale_form_global_skill() -> None:
    """引用处的 ``scale`` 只对 ``scale`` 形态有意义：指着 ``grant`` 形态还写覆盖 ⇒ 判红。

    M8 票 07 起剧本级挂点让两形态都能被引用；``grant`` 形态**没有区间**可覆盖，静默忽略
    作者写的覆盖就是"写了不生效"。剧本级与房间级两条引用路径都要拦（同一个判据）。
    """
    grant_form = {
        "id": "gs.a",
        "name": "授予甲",
        "side": "ally",
        "grant": {"skill": "hero.jie_guanyu.wusheng"},
    }
    scripted = _v2_library()
    scripted["global_skills"][0] = grant_form
    scripted["scripts"][0]["global_skills"][0]["scale"] = {"hp": [1, 1]}

    _assert_only_error(
        scripted,
        "/scripts/0/global_skills/0/scale",
        "script_library.global_skill_scale_on_grant",
    )

    roomed = _v2_library()
    roomed["global_skills"][0] = grant_form
    roomed["rooms"][0]["battle"]["global_skills"] = [
        {"skill": "gs.a", "scale": {"hp": [1, 1]}}
    ]

    _assert_only_error(
        roomed,
        "/rooms/0/battle/global_skills/0/scale",
        "script_library.global_skill_scale_on_grant",
    )


def test_a_question_pool_entry_weight_below_one_is_rejected() -> None:
    """问号池条目的 ``weight`` 是正整数（与旧 ``QuestionEntry`` 同一结构判据）。"""
    raw = _v2_library()
    raw["question_pools"][0]["entries"][0]["weight"] = 0

    _assert_only_error(
        raw,
        "/question_pools/0/entries/0/weight",
        "structure.greater_than_equal",
    )


def test_a_question_pool_entry_that_names_an_unknown_event_pool_is_rejected() -> None:
    """事件源必须引用 ``event_pools`` 里存在的池（断链指向引用方）。"""
    raw = _v2_library()
    raw["question_pools"][0]["entries"][0]["event_pool"] = "ep.nowhere"

    _assert_only_error(
        raw,
        "/question_pools/0/entries/0/event_pool",
        "script_library.unknown_event_pool",
    )


def test_a_layer_question_pool_reference_must_exist() -> None:
    """``Layer.question_pool``（大节级默认池）引用不存在的问号池判红。"""
    raw = _v2_library()
    raw["scripts"][0]["layers"][0]["question_pool"] = "qp.nowhere"

    _assert_only_error(
        raw,
        "/scripts/0/layers/0/question_pool",
        "script_library.unknown_question_pool",
    )


def _first_column_question(raw: Any) -> dict[str, Any]:
    """在 ``_v2_library`` 的 col 0 摆一个问号房节点（``row 1``，不与 ``n1`` 撞格）。"""
    raw["scripts"][0]["layers"][0]["nodes"].insert(
        0, {"id": "q0", "row": 1, "col": 0, "room": "room.unknown"}
    )
    return raw


def _unknown_room(raw: Any) -> dict[str, Any]:
    return next(room for room in raw["rooms"] if room["id"] == "room.unknown")


def test_a_question_room_may_inherit_the_layer_default_pool() -> None:
    """问号房的 ``pool`` 是**可选覆盖**：不写就吃 ``Layer.question_pool`` 的默认池（票 08）。

    票 01 的载荷表把 ``pool`` 写成 unknown 的**必填**项，等于让 ``Layer.question_pool`` 永远
    没有生效路径（房间不写 pool 就判红）。spec §2 的"每大节一份默认池 + 房间覆盖"要求
    "不写就继承"，故 M8 票 08 把它改成可缺省，并把"两层都没有"挪到**节点**那一层判红。
    """
    raw = _v2_library()
    _unknown_room(raw).pop("pool")

    assert _errors(raw) == ()
    library = load_script_library(raw, file=LIBRARY_FILE)
    unknown = next(room for room in library.rooms if room.id == "room.unknown")
    assert unknown.pool is None
    assert library.scripts[0].layers[0].question_pool == "qp.a"


def test_a_question_room_with_neither_the_room_pool_nor_a_layer_default_is_rejected() -> None:
    """两层池都没有 ⇒ **红**，``loc`` 指向把它摆上棋盘的节点（不是库级房间）。"""
    raw = _first_column_question(_v2_library())
    _unknown_room(raw).pop("pool")
    del raw["scripts"][0]["layers"][0]["question_pool"]

    _assert_only_error(
        raw,
        "/scripts/0/layers/0/nodes/0/room",
        "script_library.question_pool_missing",
    )


def test_a_first_column_question_room_with_a_non_event_source_is_no_longer_warned() -> None:
    """第一列（``col == 0``）的问号房池里有非事件源 ⇒ **不再警告**（M8 票 25）。

    用户 2026-12-01 推翻 spec §2 原口径："不是作者自觉第一列只有事件，而是靠引擎自动去除
    非事件的权重，不是报错阻拦编辑"。过滤住在引擎（``compile._revealed_spec`` 在抽源前
    把池滤成事件条目），编辑期不再让作者为"池子写宽了"跑一遍。
    """
    raw = _first_column_question(_v2_library())
    _unknown_room(raw)["pool"] = [{"source": "room", "room": "room.shop", "weight": 1}]

    assert _errors(raw) == (), "这从来不是红：校验清单必须为空"
    assert script_library_warnings(raw, file=LIBRARY_FILE) == (), (
        "引擎已在抽取前过滤，加载器不再为此产提醒"
    )

    _unknown_room(raw).pop("pool")  # 不写覆盖 ⇒ 吃大节默认池（三源）
    assert script_library_warnings(raw, file=LIBRARY_FILE) == (), (
        "默认池的三源同样不再提醒"
    )


def test_warnings_are_empty_for_a_library_the_version_gate_refuses() -> None:
    """建不出模型的库不产提醒：版本 / 结构错由 ``validate_script_library`` 报，不重复。"""
    assert script_library_warnings({"script_schema_version": 1}, file=LIBRARY_FILE) == ()


def test_event_columns_round_trip() -> None:
    """``Event.columns`` 是事件自己的列范围（``{min, max}``）：能存库、能读回。"""
    raw = _v2_library()
    raw["events"][0]["columns"] = {"min": 1, "max": 2}

    library = load_script_library(raw, file=LIBRARY_FILE)
    dumped = library.model_dump(mode="json", by_alias=True)["events"][0]

    assert dumped["columns"] == {"min": 1, "max": 2}
    assert _errors(raw) == ()


def test_event_columns_with_min_above_max_is_rejected() -> None:
    """``Event.columns`` 也必须 ``min <= max``（与三档区间同一 ``bad_span`` 口径）。"""
    raw = _v2_library()
    raw["events"][0]["columns"] = {"min": 3, "max": 1}

    _assert_only_error(raw, "/events/0/columns", "script_library.bad_span")


def test_event_requires_round_trips() -> None:
    """``Event.requires`` 复用同一个 ``Requirement``（M8 票 29）：六个字段都能存库、读回。

    事件级前置条件今天只能限列（``Event.columns``）；本票把它扩成整份 ``RunState`` 的条件。
    形状与边 / 选项的 ``requires`` 一字不差，四个下限未设时不进 JSON。
    """
    requires = {
        "flags": ["flag.road_known"],
        "not_flags": ["flag.sealed"],
        "coins_min": 2,
        "morale_min": 1,
        "skills_min": 3,
        "troop_min": 1,
    }
    raw = _v2_library()
    raw["events"][0]["requires"] = requires

    library = load_script_library(raw, file=LIBRARY_FILE)
    full = library.model_dump(mode="json", by_alias=True)
    dumped = full["events"][0]

    assert dumped["requires"] == requires
    assert _errors(raw) == ()
    reloaded = load_script_library(full, file="script-library.json")
    assert reloaded.model_dump(mode="json", by_alias=True)["events"][0] == dumped


def test_event_requires_with_a_negative_threshold_is_rejected() -> None:
    """负的 ``coins_min`` 是坏阈值（``Requirement`` 的 ``ge=0`` 结构门），当场判红。"""
    raw = _v2_library()
    raw["events"][0]["requires"] = {"skills_min": 3, "coins_min": -1}

    _assert_only_error(
        raw, "/events/0/requires/coins_min", "structure.greater_than_equal"
    )


# ---------------------------------------------------------------------------
# M8 票 34：库级 ``TagRule``（ADR-037 的「另一个遗物」层）
#
# 一条规则 = 一个标签 + 若干触发器（进房间种类 / 条件 / 效果列表 / 是否消耗）。效果复用事件
# 那**同一套** ``EventEffect``：语义门因此只有一份（:func:`_effect_errors` 被事件选项与标签
# 触发共用），落盘形状也就是同一个判别联合。四条加载门：``tag`` 唯一、``triggers`` 非空、
# ``on`` 是房间种类、效果逐条过既有语义门；另有"进入节点时兑现不了的效果"一条
# （``tag_effect_not_allowed``，见测试里的说明）。
# ---------------------------------------------------------------------------


def _tag_rule(**overrides: Any) -> dict[str, Any]:
    """票面那条「宝券」：进商店消耗，随机给一件商品（``grant_relic`` 不写 id = 随机）。"""
    rule: dict[str, Any] = {
        "id": "tag.baoquan",
        "tag": "flag.baoquan",
        "name": "宝券",
        "text": "进入商店时消耗：随机获得一件商品",
        "triggers": [
            {
                "on": "shop",
                "requires": None,
                "effects": [{"kind": "grant_relic"}],
                "consume": True,
            }
        ],
    }
    rule.update(overrides)
    return rule


def _tag_library(*rules: dict[str, Any]) -> dict[str, Any]:
    """``_v2_library`` + 一张 ``tag_rules`` 共享表（缺省就放票面那条宝券）。"""
    raw = _v2_library()
    raw["tag_rules"] = list(rules or (_tag_rule(),))
    return raw


def test_a_tag_rule_round_trips_through_the_library() -> None:
    """``TagRule`` 走公开加载接缝进来：字段与触发器逐项可读，落盘 → 再读形状不变。"""
    raw = _tag_library()

    library = load_script_library(raw, file=LIBRARY_FILE)
    rule = library.tag_rules[0]
    trigger = rule.triggers[0]

    assert isinstance(rule, TagRule)
    assert (rule.id, rule.tag, rule.name, rule.text) == (
        "tag.baoquan",
        "flag.baoquan",
        "宝券",
        "进入商店时消耗：随机获得一件商品",
    )
    assert trigger.on is RoomKind.SHOP, "on 是房间种类枚举（与 Room.kind 同一个）"
    assert trigger.requires is None
    assert trigger.consume is True
    assert [effect.kind for effect in trigger.effects] == ["grant_relic"]

    dumped = library.model_dump(mode="json", by_alias=True)
    assert dumped["tag_rules"] == [
        {
            "id": "tag.baoquan",
            "tag": "flag.baoquan",
            "name": "宝券",
            "text": "进入商店时消耗：随机获得一件商品",
            "triggers": [
                {
                    "on": "shop",
                    "requires": None,
                    "effects": [{"kind": "grant_relic", "relic": None}],
                    "consume": True,
                }
            ],
        }
    ]
    reloaded = load_script_library(dumped, file="script-library.json")
    assert reloaded.model_dump(mode="json", by_alias=True) == dumped


def test_a_tag_rule_without_triggers_is_rejected() -> None:
    """空 ``triggers`` = 一条永不触发的规则：判红，``loc`` 指到那条规则。"""
    raw = _tag_library(_tag_rule(triggers=[]))

    _assert_only_error(
        raw, "/tag_rules/0/triggers", "script_library.tag_triggers_empty"
    )


def test_a_tag_trigger_on_an_unknown_room_kind_is_rejected() -> None:
    """``on`` 不在房间种类里 ⇒ **结构门**（``structure.enum``，与 ``rooms/0/kind`` 同一条）。

    这里不另写一条语义判据：``on`` 的类型就是 :class:`RoomKind`，"不是房间种类"连模型都
    建不出来，报错点名的是那个枚举。
    """
    raw = _tag_library(
        _tag_rule(triggers=[{"on": "inn", "effects": [], "consume": False}])
    )

    _assert_only_error(raw, "/tag_rules/0/triggers/0/on", "structure.enum")


def test_two_tag_rules_watching_the_same_tag_are_rejected() -> None:
    """同一个 ``tag`` 只许一条规则（``run.flags`` 里一个标签只能有一套奖惩）。"""
    raw = _tag_library(_tag_rule(), _tag_rule(id="tag.baoquan.again"))

    _assert_only_error(raw, "/tag_rules/1/tag", "script_library.duplicate_tag")


def test_a_tag_rule_effect_goes_through_the_event_effect_gate() -> None:
    """触发器效果与事件选项**同一个**语义门：断链的 ``grant_skill`` 在标签里照样判红。"""
    raw = _tag_library(
        _tag_rule(
            triggers=[
                {
                    "on": "shop",
                    "effects": [{"kind": "grant_skill", "skill": "hero.nope.nope"}],
                }
            ]
        )
    )

    _assert_only_error(
        raw,
        "/tag_rules/0/triggers/0/effects/0/skill",
        "script_library.unknown_skill",
    )


@pytest.mark.parametrize(
    "effect",
    [
        {"kind": "start_battle", "battle": "room.ambush"},
        {"kind": "pick_skill", "count": 3},
        {"kind": "open_convert"},
        {"kind": "open_reach", "scope": "all"},
    ],
)
def test_a_tag_trigger_cannot_use_an_effect_that_needs_the_settle_pass(
    effect: dict[str, Any],
) -> None:
    """进入节点时的求值兑现不了"节点内推进"与可达性覆盖 ⇒ 加载期就判红。

    理由（ADR-037 的边界）：这四种效果都要**换掉/打开**这个节点的 ``pending``、或写下一步的
    覆盖；标签求值发生在 ``pending`` 生成之前，写下去也会被结算清掉——静默接受等于让作者写的
    效果永远不生效。资源类效果（铜钱 / 士气 / 标签 / 背包 / 遗物 / 兵 / ``random_tag``）不受限。
    """
    raw = _tag_library(
        _tag_rule(triggers=[{"on": "shop", "effects": [effect], "consume": False}])
    )

    _assert_only_error(
        raw, "/tag_rules/0/triggers/0/effects/0", "script_library.tag_effect_not_allowed"
    )


def test_a_tag_trigger_may_use_every_resource_effect() -> None:
    """资源类效果全放行（这是"第二个遗物"的表达面）：一条规则里排满也不判红。"""
    raw = _tag_library(
        _tag_rule(
            triggers=[
                {
                    "on": "shop",
                    "effects": [
                        {"kind": "coins", "amount": 10},
                        {"kind": "set_flags", "flags": ["flag.paid"]},
                        {"kind": "grant_skill", "skill": "hero.jie_guanyu.wusheng"},
                        {"kind": "grant_relic", "relic": "relic.hand_limit"},
                        {"kind": "morale", "delta": 1},
                        {"kind": "morale_max", "delta": 1},
                        {"kind": "troop_count", "delta": 1},
                        {"kind": "random_tag", "mode": "grant", "count": 2},
                    ],
                    "consume": False,
                }
            ]
        )
    )

    assert _errors(raw) == ()


# ---------------------------------------------------------------------------
# M8 票 34：第 14 种事件效果 ``random_tag``（随机授予 / 失去 X 个标签）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["grant", "remove"])
def test_random_tag_round_trips_in_both_modes(mode: str) -> None:
    """``random_tag`` 两个模式各自往返，``count`` 原样落盘（1..10）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [
        {"kind": "random_tag", "mode": mode, "count": 4}
    ]

    effect = load_script_library(raw, file=LIBRARY_FILE).events[0].options[0].effects[0]

    assert isinstance(effect, RandomTagEffect)
    assert (effect.mode, effect.count) == (mode, 4)
    assert effect.model_dump(mode="json", by_alias=True) == {
        "kind": "random_tag",
        "mode": mode,
        "count": 4,
    }
    assert RANDOM_TAG_COUNT_MAX == 10, "值域上界 = 10（与 pick_skill 同档）"


def test_random_tag_defaults_to_one_tag() -> None:
    """不写 ``count`` ⇒ 1 个（"随机给 / 失去一个标签"是最短的写法）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [
        {"kind": "random_tag", "mode": "remove"}
    ]

    effect = load_script_library(raw, file=LIBRARY_FILE).events[0].options[0].effects[0]

    assert effect.count == 1


@pytest.mark.parametrize("count", [0, 11])
def test_random_tag_count_outside_one_through_ten_is_rejected(count: int) -> None:
    """``count`` 的值域是 ``1..10``：0 / 11 是结构门（``Field(ge=1, le=10)``）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [
        {"kind": "random_tag", "mode": "grant", "count": count}
    ]

    errors = _errors(raw)

    # 判别联合的 loc 带一段 union tag（``random_tag``）：与 `pick_skill` 越界时同形。
    assert [error.loc for error in errors] == [
        "/events/0/options/0/effects/0/random_tag/count"
    ]
    assert [error.rule_id for error in errors] == [
        "structure.greater_than_equal" if count < 1 else "structure.less_than_equal"
    ]


def test_random_tag_mode_is_grant_or_remove_only() -> None:
    """``mode`` 是封闭的两值枚举：``swap`` 这类写法当场判红。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [
        {"kind": "random_tag", "mode": "swap", "count": 1}
    ]

    # ``mode`` 是 ``Literal``（两个值），故报 ``structure.literal_error`` 而不是枚举门。
    _assert_only_error(
        raw,
        "/events/0/options/0/effects/0/random_tag/mode",
        "structure.literal_error",
    )


# ---------------------------------------------------------------------------
# M8 票 07：非武将技能的**显示名**表（遗物 6 条 + 模式技能 2 条 + 副本全局技能；spec §10）
#
# 真源住 `tools/sgs_web/descriptions.json` 的 `skill_names` 段（内容文件，与 `skills` 段同
# 一个文件），**不写进价值表**：价值表只管价格与启用，写进去就是第二份真相。副本全局技能
# 的名字不在这张静态表里——它是剧本库实体自己的 `GlobalSkill.name`（作者内容），
# `sgs_web.display.script_skill_names` 把两者并成**技能目录端点要下发的那一份**。
# ---------------------------------------------------------------------------


def _sgs_web():
    """``tools/sgs_web`` 的入口（与 ``tests/test_web*.py`` 同一段 sys.path 引导）。"""
    import sys

    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web import display

    return display


def test_the_non_hero_display_names_cover_every_non_hero_carrier() -> None:
    """非武将载体（标记 / 牌标签 / 遗物 / 魔境效果 / 模式技能）各有一个**显式短名**。

    键集 = 这些载体定义全体 + 鸷烈境的两个副作用键（`zhelie_enter` / `zhelie_exit`，
    进 / 退境播报也要短名）。缺 / 多都报——短名表不能悄悄长出没人认领的键。
    doudizhu 票 08：模式技能（``CarrierKind.MODE``，飞扬 / 跋扈）同属"非武将载体"。
    """
    from sgs.effects import CarrierKind
    from sgs.skills import CATALOG

    display = _sgs_web()
    expected = {
        definition.skill_id
        for definition in CATALOG.values()
        if definition.carrier
        in (
            CarrierKind.MARKER,
            CarrierKind.CARD_TAG,
            CarrierKind.RELIC,
            CarrierKind.REALM,
            CarrierKind.MODE,
        )
    } | {"hero.mo_guanyu.zhelie_enter", "hero.mo_guanyu.zhelie_exit"}

    assert set(display.NON_HERO_SKILL_NAMES) == expected, (
        "显示名表的键集必须恰好是非武将载体 + 鸷烈境进 / 退境副作用："
        f"缺 {sorted(expected - set(display.NON_HERO_SKILL_NAMES))} / "
        f"多 {sorted(set(display.NON_HERO_SKILL_NAMES) - expected)}"
    )
    for skill_id, name in display.NON_HERO_SKILL_NAMES.items():
        assert name.strip(), f"{skill_id} 的显示名是空串"
        assert name != skill_id, f"{skill_id} 的显示名退回了 id 原文"
        assert len(name) <= 8, f"{skill_id} 的显示名太长（棋盘右栏只显示名字）：{name!r}"


def test_the_catalog_name_table_is_the_relics_plus_every_global_skill() -> None:
    """技能目录要下发的那一份 = 6 条遗物名 + **全部**副本全局技能名（名字读库实体）。"""
    display = _sgs_web()
    library = load_builtin_script_library()

    names = display.script_skill_names(library.global_skills)

    assert library.global_skills, "内置库至少一条副本全局技能（否则这条断言是空转）"
    assert set(names) == set(display.NON_HERO_SKILL_NAMES) | {
        skill.id for skill in library.global_skills
    }
    for global_skill in library.global_skills:
        assert names[global_skill.id] == global_skill.name, (
            "副本全局技能的名字是作者内容（`GlobalSkill.name`），显示层不另编一份"
        )
    # 没有全局技能时只剩遗物那 6 条（语音：调用方给空表不报错）。
    assert set(display.script_skill_names(())) == set(display.NON_HERO_SKILL_NAMES)


def test_pick_skill_with_an_unknown_skill_pool_is_rejected() -> None:
    """``pick_skill.pool`` 指向库里没有的技能池 ⇒ 断链指向引用方（script-batch-2 票 02 §A）。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [
        {"kind": "pick_skill", "pool": "pool.nowhere"}
    ]

    assert [error.rule_id for error in _errors(raw)] == [
        "script_library.unknown_pool"
    ]


def test_pick_skill_rarity_is_a_four_tier_enum() -> None:
    """稀有度只收四档（``exact`` 过滤读价值表）；写别的字面量是结构错误。"""
    raw = _v2_library()
    raw["events"][0]["options"][0]["effects"] = [
        {"kind": "pick_skill", "pool": "pool.mix", "rarity": "mythic"}
    ]

    assert [error.rule_id for error in _errors(raw)] == ["structure.enum"]

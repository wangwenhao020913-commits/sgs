"""剧本编辑器的**库端点专测**（M7 票 24）：用户库读写 / 校验面板 / D30 删除 / 解除连线。

落点与口径（spec §4「删除与解除连线」、A8；票 03 §9 的 D30 追加段；票 14 的加载器）：

- 全部请求走**真的** ``sgs_web.serve._Handler``（进程内假 socket，与 ``tests/test_web.py``
  的同名帮手同一条缝）：解析、路由、状态码与 JSON 都是产品代码给出的；
- 进料是 ``tests/support/script_mode.py`` 里**过得了整份校验器**的那份库（``save_library``），
  不读内置剧本——内置内容随票 28 变，本票判的是接线与规则；
- 用户库文件是 ``runs/script-library.json``（票 03 §7 钉的名字）：本文件同时断言它的
  原子写（``.tmp`` + ``.bak``）、``revision`` 乐观锁与"允许保存坏库"（D30）。
- M8 票 15 起还在这条缝上钉**表单 → 收集 → 读回**：node 的 ``vm`` 载入真的
  ``script-editor.js``（DOM 只给垫片，不抄 JS），收集出的实体再交给真的 ``serve._Handler``
  落盘——精英战的 ``battle``、``global_skills`` 两形态、剧本级勾选与校验面板的两类提醒都
  因此有产品调用点驱动的断言。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import (  # noqa: E402
    DataLoadError,
    LoadError,
    Script,
    ScriptLibrary,
    library_digest,
    load_builtin_script_library,
    load_script_library,
    load_skill_values,
    script_digest,
)

from support import script_mode  # noqa: E402

LIBRARY_FILENAME = "script-library.json"
"""用户剧本库的文件名（票 03 §7 / 票 24 的落点）。"""


# ---------------------------------------------------------------------------
# 进料
# ---------------------------------------------------------------------------


def library() -> ScriptLibrary:
    """一份**过得了**票 14 整份校验器的库：剧本 ``save`` + 大节 ``s1`` + 全部共享表。"""
    return script_mode.save_library()


def dump(value) -> dict:
    """模型 → 磁盘形状（``by_alias=True``：``Edge.from`` 的键是 ``from``）。"""
    return value.model_dump(mode="json", by_alias=True)


def as_dict(error: LoadError) -> dict:
    return {
        "file": error.file,
        "loc": error.loc,
        "expected": error.expected,
        "got": error.got,
        "rule_id": error.rule_id,
    }


# ---------------------------------------------------------------------------
# 进程内的真处理器（与 tests/test_web_script.py 的同名帮手同一条缝）
# ---------------------------------------------------------------------------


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


def call(registry, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """把一条请求交给**真的** ``serve._Handler``；返回 ``(状态码, JSON)``。"""
    from sgs_web.serve import _Handler

    payload = b"" if body is None else json.dumps(body).encode("utf-8")
    head = f"{method} {path} HTTP/1.1\r\nHost: test\r\n"
    if payload:
        head += (
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n"
        )
    raw = (head + "\r\n").encode("ascii") + payload
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry})
    socket = _handler_socket(raw)
    handler_cls(socket, ("127.0.0.1", 0), None)
    response = socket._writer.getvalue()
    header, _, response_body = response.partition(b"\r\n\r\n")
    status = int(header.split(b" ", 2)[1])
    return status, json.loads(response_body.decode("utf-8"))


@pytest.fixture()
def runs_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "runs"
    directory.mkdir()
    return directory


@pytest.fixture()
def registry(runs_dir: Path):
    from sgs_web.serve import GameRegistry

    return GameRegistry(runs_dir=runs_dir)


def library_path(runs_dir: Path) -> Path:
    return runs_dir / LIBRARY_FILENAME


def write_user_library(runs_dir: Path, value: ScriptLibrary) -> bytes:
    """手写一份用户库（模拟"上次编辑器保存的"）；返回落盘字节。"""
    text = json.dumps(dump(value), ensure_ascii=False, sort_keys=True, indent=2)
    path = library_path(runs_dir)
    path.write_text(text, encoding="utf-8")
    return path.read_bytes()


def get_library(registry) -> tuple[int, dict]:
    return call(registry, "GET", "/api/script-library")


def put_library(registry, value: ScriptLibrary | dict, revision: str) -> tuple[int, dict]:
    library_body = dump(value) if isinstance(value, ScriptLibrary) else value
    return call(
        registry,
        "PUT",
        "/api/script-library",
        {"expected_revision": revision, "library": library_body},
    )


def layer_of(body: dict, index: int = 0) -> dict:
    """写端点返回体里的某一个大节（``library`` 是整库的磁盘形状）。"""
    return body["library"]["scripts"][0]["layers"][index]


def edge_pairs(body: dict, index: int = 0) -> set[tuple[str, str]]:
    return {(edge["from"], edge["to"]) for edge in layer_of(body, index)["edges"]}


def revision_of(registry) -> str:
    status, body = get_library(registry)
    assert status == 200, body
    return body["revision"]


# ---------------------------------------------------------------------------
# A. 库的读（GET）与校验面板的数据源
# ---------------------------------------------------------------------------


def test_the_library_endpoint_serves_the_builtin_library_until_the_first_write(
    registry, runs_dir: Path
) -> None:
    status, body = get_library(registry)

    assert status == 200, body
    builtin = load_builtin_script_library()
    assert body["source"] == "builtin"
    assert body["revision"] == library_digest(builtin)
    assert [script["id"] for script in body["library"]["scripts"]] == [
        script.id for script in builtin.scripts
    ]
    assert body["errors"] == []
    assert not library_path(runs_dir).exists(), "GET 不落盘（内置只是只读进料）"


def test_the_library_endpoint_reads_the_user_file_and_reports_no_errors(
    registry, runs_dir: Path
) -> None:
    value = library()
    write_user_library(runs_dir, value)

    status, body = get_library(registry)

    assert status == 200, body
    assert body["source"] == "user"
    assert body["revision"] == library_digest(value)
    assert [script["id"] for script in body["library"]["scripts"]] == ["save"]
    assert body["errors"] == []


def test_the_validate_endpoint_uses_the_loaders_own_rule_lists(
    registry, runs_dir: Path
) -> None:
    """校验面板与加载器**同源**：同一份坏库两边报完全相同的 ``loc/expected/rule_id``。"""
    from sgs.data.scripts import validate_script_library as loader_validator
    from sgs_web import script_library as editor

    assert editor.validate_script_library is loader_validator, (
        "编辑器的校验必须是加载器那一个函数对象——第二份实现会漂移"
    )
    broken = dump(library())
    broken["rooms"] = [room for room in broken["rooms"] if room["id"] != "room.story"]
    expected = loader_validator(broken, file=str(library_path(runs_dir)))

    status, body = call(registry, "POST", "/api/script-library/validate", {"library": broken})

    assert status == 200, body
    assert body["ok"] is False
    assert body["errors"] == [as_dict(error) for error in expected]
    assert [error["loc"] for error in body["errors"]] == ["/scripts/0/layers/0/nodes/0/room"]
    assert body["errors"][0]["rule_id"] == "script_library.unknown_room"


def test_the_validate_endpoint_on_a_healthy_library_is_empty(
    registry, runs_dir: Path
) -> None:
    value = library()
    status, body = call(
        registry, "POST", "/api/script-library/validate", {"library": dump(value)}
    )

    assert status == 200, body
    assert body["ok"] is True
    assert body["errors"] == []


# ---------------------------------------------------------------------------
# B. 库的写（PUT）：原子写 + .bak、坏值拒绝且文件不变、revision 409
# ---------------------------------------------------------------------------


def test_the_first_library_write_is_atomic_and_the_second_keeps_a_backup(
    registry, runs_dir: Path
) -> None:
    value = library()
    status, body = put_library(registry, value, revision_of(registry))

    assert status == 200, body
    path = library_path(runs_dir)
    assert path.exists()
    assert not path.with_name(f"{path.name}.tmp").exists(), "写盘不留 .tmp"
    first = path.read_bytes()
    assert json.loads(first)["scripts"][0]["id"] == "save"
    assert body["revision"] == library_digest(value)
    assert body["errors"] == []
    assert not path.with_name(f"{path.name}.bak").exists(), "第一次写没有旧档可轮换"

    status, body = put_library(registry, value, body["revision"])

    assert status == 200, body
    assert path.read_bytes() == first
    assert path.with_name(f"{path.name}.bak").read_bytes() == first
    assert not path.with_name(f"{path.name}.tmp").exists()


def test_a_library_that_cannot_be_modelled_is_refused_and_the_file_is_untouched(
    registry, runs_dir: Path
) -> None:
    value = library()
    status, body = put_library(registry, value, revision_of(registry))
    assert status == 200, body
    before = library_path(runs_dir).read_bytes()
    revision = body["revision"]
    good = dump(value)

    missing_version = dict(good)
    del missing_version["script_schema_version"]
    unknown_version = {**good, "script_schema_version": 99}
    structural = {**good, "scripts": [{"id": "save", "name": 3}]}
    extra_key = {**good, "unknown_table": []}

    for bad in (missing_version, unknown_version, structural, extra_key):
        status, body = put_library(registry, bad, revision)
        assert status == 400, (bad, status, body)
        assert library_path(runs_dir).read_bytes() == before, "坏值不落盘"


def test_a_stale_library_revision_is_a_409_and_the_file_stays_untouched(
    registry, runs_dir: Path
) -> None:
    first = library()
    stale = revision_of(registry)
    status, body = put_library(registry, first, stale)
    assert status == 200, body
    current = body["revision"]
    before = library_path(runs_dir).read_bytes()

    second = dump(first)
    second["scripts"][0]["name"] = "改过的名字"
    status, body = put_library(registry, second, stale)

    assert status == 409, body
    assert body["revision"] == current
    assert library_path(runs_dir).read_bytes() == before


def test_a_write_without_a_revision_is_a_409_once_the_user_library_exists(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    current = revision_of(registry)
    status, body = call(
        registry, "PUT", "/api/script-library", {"library": dump(library())}
    )

    assert status == 409, body
    assert body["revision"] == current


# ---------------------------------------------------------------------------
# C. D30：允许保存坏库；编辑器宽松 / 运行期严格，同一条错误
# ---------------------------------------------------------------------------


def test_a_broken_library_is_saved_and_the_runtime_refuses_the_same_error(
    registry, runs_dir: Path
) -> None:
    """D30：删完被引用体之后**仍能保存**；面板立刻标红，运行期按同一条拒绝启动。"""
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/rooms/room.story?expected_revision={body['revision']}",
    )
    assert status == 200, body
    panel = body["errors"]
    assert [error["loc"] for error in panel] == ["/scripts/0/layers/0/nodes/0/room"]
    assert [error["rule_id"] for error in panel] == ["script_library.unknown_room"]
    assert body["warnings"] == panel, "被引用点列出来只警告"
    assert library_path(runs_dir).exists()

    # 编辑器读同一份库：宽松档（不因为断链拒绝打开），面板照旧红。
    status, body = get_library(registry)
    assert status == 200, body
    assert body["errors"] == panel

    # 运行期读同一份库：严格档，报**完全相同**的一条（file/loc/expected/got/rule_id）。
    path = library_path(runs_dir)
    with pytest.raises(DataLoadError) as caught:
        load_script_library(path.read_bytes(), file=str(path))
    runtime_errors = [as_dict(error) for error in caught.value.errors]
    assert runtime_errors == panel

    status, body = call(
        registry,
        "POST",
        "/api/script-runs",
        {"script_id": "save", "chosen_hero": "jie_liubei", "seed": 7},
    )
    assert status == 400, body
    assert "unknown_room" in body["error"]


def test_the_references_query_lists_the_sites_a_delete_would_dangle(
    registry, runs_dir: Path
) -> None:
    """D30 的确认框要**删之前**拿到引用点：``references`` 与删除后的 ``warnings`` 同一条。"""
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    status, body = call(
        registry, "GET", "/api/script-library/rooms/room.story/references"
    )
    assert status == 200, body
    references = body["references"]
    assert [error["loc"] for error in references] == ["/scripts/0/layers/0/nodes/0/room"]
    assert [error["rule_id"] for error in references] == ["script_library.unknown_room"]
    assert references[0]["got"] == "room.story"

    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/rooms/room.story?expected_revision={body['revision']}",
    )
    assert status == 200, body
    assert body["warnings"] == references, "同一个判据：引用点列表 == 删除后的警告"


def test_an_unreferenced_shared_entity_has_no_references(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    status, body = call(
        registry, "GET", "/api/script-library/skill_pools/pool.extra/references"
    )

    assert status == 200, body
    assert body["references"] == []


# ---------------------------------------------------------------------------
# D. D30 归属删除：级联、永不拒绝
# ---------------------------------------------------------------------------


def test_deleting_a_layer_cascades_from_the_script_and_is_never_refused(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    revision = body["revision"]

    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/scripts/save/layers/s1?expected_revision={revision}",
    )

    assert status == 200, body
    script = body["library"]["scripts"][0]
    assert script["layers"] == [], "删大节 = 从剧本 layers 里摘掉（归属，不是引用）"
    assert script["version"] == 2, "剧本语义变了 ⇒ version +1"
    assert body["warnings"] == [] and body["errors"] == []


def test_deleting_a_node_takes_its_incident_edges_and_no_others(
    registry, runs_dir: Path
) -> None:
    value = library()
    status, body = put_library(registry, value, revision_of(registry))
    assert status == 200, body
    edges_before = {
        (edge["from"], edge["to"])
        for edge in dump(value)["scripts"][0]["layers"][0]["edges"]
    }
    assert ("entry", "shop") in edges_before and ("shop", "exit") in edges_before

    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/scripts/save/layers/s1/nodes/shop"
        f"?expected_revision={body['revision']}",
    )

    assert status == 200, body
    layer = layer_of(body)
    assert [node["id"] for node in layer["nodes"]] == [
        "entry",
        "event",
        "unknown",
        "exit",
    ]
    remaining = edge_pairs(body)
    assert remaining == edges_before - {("entry", "shop"), ("shop", "exit")}
    assert body["errors"] == []


# ---------------------------------------------------------------------------
# E. 解除连线：删一条 = 只影响这一条；重复边明确禁止
# ---------------------------------------------------------------------------


def test_unlinking_an_edge_touches_only_that_edge_and_can_be_redrawn(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    base = "/api/script-library/scripts/save/layers/s1"

    status, body = call(
        registry,
        "DELETE",
        f"{base}/edges/entry/event?expected_revision={body['revision']}",
    )
    assert status == 200, body
    edges = edge_pairs(body)
    assert ("entry", "event") not in edges
    assert len(edges) == 5, "只摘掉被解的那一条，别的边一条不动"

    status, body = call(
        registry,
        "POST",
        f"{base}/edges",
        {"expected_revision": body["revision"], "entity": {"from": "entry", "to": "event"}},
    )
    assert status == 200, body
    assert body["entity"] == {
        "from": "entry",
        "to": "event",
        "requires": {"flags": [], "not_flags": []},
    }
    edges = edge_pairs(body)
    assert ("entry", "event") in edges and len(edges) == 6

    status, body = call(
        registry,
        "POST",
        f"{base}/edges",
        {"expected_revision": body["revision"], "entity": {"from": "entry", "to": "event"}},
    )
    assert status == 409, ("重复边明确禁止（边身份 = from/to）", body)
    status, body = call(registry, "GET", f"{base}/edges")
    pairs = [(edge["from"], edge["to"]) for edge in body["items"]]
    assert pairs.count(("entry", "event")) == 1


def test_unlinking_an_edge_that_is_not_there_is_a_404(registry, runs_dir: Path) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/scripts/save/layers/s1/edges/exit/entry"
        f"?expected_revision={body['revision']}",
    )

    assert status == 404, body


# ---------------------------------------------------------------------------
# F. 另存为副本 / 重命名保引用
# ---------------------------------------------------------------------------


def test_cloning_a_script_rewrites_the_id_and_the_copies_are_independent(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, original = call(registry, "GET", "/api/script-library/scripts/save")
    assert status == 200, original

    status, body = call(
        registry,
        "POST",
        "/api/script-library/scripts/save/clone",
        {"expected_revision": body["revision"]},
    )

    assert status == 200, body
    assert body["entity"]["id"] == "save-copy"
    assert [script["id"] for script in body["library"]["scripts"]] == ["save", "save-copy"]
    assert body["errors"] == []

    copy = body["entity"]
    status, body = call(
        registry,
        "PUT",
        "/api/script-library/scripts/save-copy",
        {"expected_revision": body["revision"], "entity": {**copy, "name": "副本改名"}},
    )
    assert status == 200, body
    scripts = {script["id"]: script for script in body["library"]["scripts"]}
    assert scripts["save-copy"]["name"] == "副本改名"
    assert scripts["save-copy"]["version"] == 2
    assert scripts["save"]["name"] == "存档剧本"
    status, original_after = call(registry, "GET", "/api/script-library/scripts/save")
    assert original_after["digest"] == original["digest"], "改副本不改原件"
    assert original_after["entity"]["version"] == 1


SHARED_RENAMES = (
    ("rooms", "room.story"),
    ("templates", "tpl.grunt"),
    ("skill_pools", "pool.grunts"),
    ("events", "ev.village"),
    ("event_pools", "ep.village"),
    ("global_skills", "gs.enemy"),
)


def test_renaming_each_shared_entity_keeps_every_reference_resolved(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    revision = body["revision"]

    for kind, ident in SHARED_RENAMES:
        new_id = f"{ident}.renamed"
        status, body = call(
            registry,
            "POST",
            f"/api/script-library/{kind}/{ident}/rename",
            {"expected_revision": revision, "new_id": new_id},
        )
        assert status == 200, (kind, body)
        assert body["errors"] == [], (kind, body["errors"])
        text = json.dumps(body["library"], ensure_ascii=False)
        assert f'"{new_id}"' in text, kind
        assert f'"{ident}"' not in text, f"{kind}: 旧 id 仍有引用点"
        revision = body["revision"]


def test_renaming_an_event_rewrites_a_fixed_event_room(registry, runs_dir: Path) -> None:
    """单个事件是**房间的直接引用**（M8 票 19）：重命名事件必须把它一起改，否则房间悬空。

    事件池的引用由 ``_rename_event`` 早就改写；``Room.event`` 是本票新增的第二个引用点，
    不一起改就会留下一条 ``script_library.unknown_event`` 的断链。
    """
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    fixed = {
        "id": "room.fixed",
        "name": "神秘商人",
        "kind": "event",
        "event": "ev.ambush",
    }
    status, body = call(
        registry,
        "POST",
        "/api/script-library/rooms",
        {"expected_revision": body["revision"], "entity": fixed},
    )
    assert status == 200, body
    assert body["errors"] == [], f"单个事件的事件房必须过加载器：{body['errors']}"

    status, body = call(
        registry,
        "POST",
        "/api/script-library/events/ev.ambush/rename",
        {"expected_revision": body["revision"], "new_id": "ev.ambush.renamed"},
    )

    assert status == 200, body
    assert body["errors"] == [], f"重命名后库里不许有断链：{body['errors']}"
    saved = next(room for room in body["library"]["rooms"] if room["id"] == "room.fixed")
    assert saved["event"] == "ev.ambush.renamed", (
        f"重命名后房间仍指新 id：{saved}"
    )


def test_renaming_a_node_rewrites_its_edge_endpoints(registry, runs_dir: Path) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    status, body = call(
        registry,
        "POST",
        "/api/script-library/scripts/save/layers/s1/nodes/entry/rename",
        {"expected_revision": body["revision"], "new_id": "entry2"},
    )

    assert status == 200, body
    layer = body["library"]["scripts"][0]["layers"][0]
    assert "entry" not in [node["id"] for node in layer["nodes"]]
    assert [edge["from"] for edge in layer["edges"] if edge["from"] == "entry"] == []
    assert len([edge for edge in layer["edges"] if edge["from"] == "entry2"]) == 3
    assert body["errors"] == []


# ---------------------------------------------------------------------------
# G. 导入内置：克隆可编辑 / 原件只读 / id 不冲突
# ---------------------------------------------------------------------------


def test_importing_the_builtin_library_makes_an_editable_copy(
    registry, runs_dir: Path
) -> None:
    builtin_file = (
        REPO_ROOT / "src" / "sgs" / "data" / "files" / "scripts.huangjin.json"
    )
    builtin_before = builtin_file.read_bytes()
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    status, body = call(
        registry,
        "POST",
        "/api/script-library/import-builtin",
        {"expected_revision": body["revision"]},
    )

    assert status == 200, body
    assert [script["id"] for script in body["library"]["scripts"]] == [
        "save",
        "huangjin",
    ]
    assert body["imported"] == [{"id": "huangjin", "name": "讨伐黄巾军"}]
    assert body["errors"] == []

    imported = next(
        script for script in body["library"]["scripts"] if script["id"] == "huangjin"
    )
    status, body = call(
        registry,
        "PUT",
        "/api/script-library/scripts/huangjin",
        {"expected_revision": body["revision"], "entity": {**imported, "name": "我的黄巾军"}},
    )
    assert status == 200, body
    assert next(
        script for script in body["library"]["scripts"] if script["id"] == "huangjin"
    )["name"] == "我的黄巾军"
    assert builtin_file.read_bytes() == builtin_before, "内置库原件只读"

    status, body = call(
        registry,
        "POST",
        "/api/script-library/import-builtin",
        {"expected_revision": body["revision"]},
    )
    assert status == 200, body
    assert [script["id"] for script in body["library"]["scripts"]] == [
        "save",
        "huangjin",
        "huangjin-imported",
    ], "再导一次不撞 id"
    assert body["errors"] == []
    assert {pool["id"] for pool in body["library"]["question_pools"]} >= {
        "qp.yingchuan",
        "qp.guangzong",
    }, "导入内置库要连问号池一起带过来（否则 Layer.question_pool 断链）"


def test_a_v1_user_library_is_a_located_version_error_not_a_silent_empty_library(
    registry, runs_dir: Path
) -> None:
    """旧用户库（schema 1）⇒ 三段门第一道就拒：400 + ``loc`` + 稳定 ``rule_id``（spec §11）。

    "不静默"的判据是**读库端点仍回 400 并点名库头那一格**——不是"换成空库照开"。
    出口是 ``POST /api/script-library/import-builtin``（把内置库克隆一份重来）；按钮与红字
    的版式归票 09 的编辑器界面，本票先把**端点能真的救回来**钉住（下一条）。
    """
    write_user_library(
        runs_dir, library().model_copy(update={"script_schema_version": 1})
    )

    status, body = get_library(registry)

    assert status == 400, body
    report = body["error"]
    assert "/script_schema_version" in report, "红字要指到库头版本那一格（loc）"
    assert "version.unknown" in report, "稳定 rule_id：对日志 / 报 issue 用"
    assert "剧本库结构版本之一：[2]" in report, "原因可读：当前只收 2"


def test_importing_the_builtin_recovers_from_a_v1_user_library(
    registry, runs_dir: Path
) -> None:
    """旧库读不动时，"从内置剧本克隆一份重来"仍要真的能写（spec §11 的出口）。

    正常写入必须先读现库（增量 + revision 冲突检测）；旧库连模型都建不出来，那条路走不通。
    这条端点因此允许"现库读不动 ⇒ 从空库开始、不要 expected_revision"，写出来的就是一份
    干净的内置库副本（``script_schema_version = 2``、校验清单为空）。
    """
    write_user_library(
        runs_dir, library().model_copy(update={"script_schema_version": 1})
    )
    status, body = get_library(registry)
    assert status == 400, "前置：旧库确实读不动"

    status, body = call(
        registry, "POST", "/api/script-library/import-builtin", {}
    )

    assert status == 200, body
    assert body["library"]["script_schema_version"] == 2
    assert [script["id"] for script in body["library"]["scripts"]] == ["huangjin"]
    assert body["errors"] == []
    status, body = get_library(registry)
    assert status == 200 and body["source"] == "user"
    assert body["library"]["scripts"][0]["id"] == "huangjin"


# ---------------------------------------------------------------------------
# H. 每张表都是 CRUD；战斗 / 座位是房间归属；版本与指纹现算
# ---------------------------------------------------------------------------


NEW_ENTITIES = {
    "rooms": {"id": "room.new", "name": "新房间", "kind": "shop"},
    "templates": {
        "id": "tpl.new",
        "name": "新模板",
        "band": "early",
        "hp": 3,
        "hp_max": 3,
        "random": {"pool": "pool.empty", "count": [0, 0]},
    },
    "skill_pools": {"id": "pool.new", "name": "新技能池", "skills": ["hero.guanyu.wusheng"]},
    "events": {"id": "ev.new", "name": "新事件", "text": "一段文案"},
    "event_pools": {"id": "ep.new", "name": "新事件池", "events": ["ev.village"]},
    "question_pools": {
        "id": "qp.new",
        "name": "新问号池",
        "entries": [{"source": "room", "room": "room.shop", "weight": 1}],
    },
    "global_skills": {
        "id": "gs.new",
        "name": "新全局技能",
        "side": "ally",
        "scale": {"hp": [0, 0], "draw": [0, 0], "slash": [1, 1]},
    },
    "scripts": {
        "id": "newscript",
        "name": "新剧本",
        "roster": ["nengren", "jie_liubei", "jie_guanyu"],
        "layers": [],
    },
}


@pytest.mark.parametrize("kind", sorted(NEW_ENTITIES))
def test_every_library_table_supports_create_read_update_delete(
    registry, runs_dir: Path, kind: str
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    entity = NEW_ENTITIES[kind]
    base = f"/api/script-library/{kind}"

    status, body = call(
        registry, "POST", base, {"expected_revision": body["revision"], "entity": entity}
    )
    assert status == 200, (kind, body)
    assert body["entity"]["id"] == entity["id"]
    assert body["errors"] == []
    created = body["entity"]
    revision = body["revision"]

    status, body = call(registry, "GET", base)
    assert entity["id"] in [item["id"] for item in body["items"]]

    status, body = call(registry, "GET", f"{base}/{entity['id']}")
    assert status == 200 and body["entity"]["id"] == entity["id"]

    status, body = call(
        registry,
        "PUT",
        f"{base}/{entity['id']}",
        {"expected_revision": revision, "entity": {**created, "name": "改过名字"}},
    )
    assert status == 200, (kind, body)
    assert body["entity"]["name"] == "改过名字"

    status, body = call(
        registry,
        "DELETE",
        f"{base}/{entity['id']}?expected_revision={body['revision']}",
    )
    assert status == 200, (kind, body)
    status, body = call(registry, "GET", base)
    assert entity["id"] not in [item["id"] for item in body["items"]]


def test_battle_and_seats_are_edited_through_their_room(registry, runs_dir: Path) -> None:
    value = library()
    status, body = put_library(registry, value, revision_of(registry))
    assert status == 200, body
    base = "/api/script-library/rooms/room.story/battle"

    status, body = call(registry, "GET", base)
    assert status == 200
    assert body["entity"]["allies"] == dump(value)["rooms"][0]["battle"]["allies"]
    revision = body["revision"]

    status, body = call(
        registry,
        "POST",
        f"{base}/allies",
        {
            "expected_revision": revision,
            "entity": {"role": "ally", "template": "tpl.ally", "protected": False},
        },
    )
    assert status == 200, body
    assert body["entity"] == {
        "role": "ally",
        "template": "tpl.ally",
        "protected": False,
        "boss": False,
    }
    assert body["errors"] == []
    status, body = call(registry, "GET", base)
    assert [seat["protected"] for seat in body["entity"]["allies"]] == [True, False]

    status, body = call(
        registry,
        "PUT",
        f"{base}/allies/1",
        {
            "expected_revision": body["revision"],
            "entity": {"role": "ally", "template": "tpl.ally", "protected": True},
        },
    )
    assert status == 200, body
    assert body["entity"]["protected"] is True

    status, body = call(
        registry,
        "DELETE",
        f"{base}/allies/1?expected_revision={body['revision']}",
    )
    assert status == 200, body
    status, body = call(registry, "GET", base)
    assert len(body["entity"]["allies"]) == 1

    status, body = call(
        registry,
        "DELETE",
        f"{base}?expected_revision={body['revision']}",
    )
    assert status == 200, body
    assert body["entity"] is None
    assert [error["loc"] for error in body["errors"]] == ["/rooms/0/battle"]
    assert [error["rule_id"] for error in body["errors"]] == [
        "script_library.room_payload_missing"
    ]
    assert body["warnings"] == body["errors"], "删战斗是归属删除：留下的窟窿立刻标红"

    status, body = call(
        registry,
        "PUT",
        base,
        {
            "expected_revision": body["revision"],
            "entity": dump(value)["rooms"][0]["battle"],
        },
    )
    assert status == 200, body
    assert body["errors"] == []


def test_saving_a_script_bumps_its_version_and_the_digest_is_recomputed(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, before = call(registry, "GET", "/api/script-library/scripts/save")
    assert before["entity"]["version"] == 1
    assert before["digest"].startswith("sha256:")

    script = before["entity"]
    status, body = call(
        registry,
        "PUT",
        "/api/script-library/scripts/save",
        {"expected_revision": body["revision"], "entity": {**script, "name": "改过"}},
    )
    assert status == 200, body
    assert body["entity"]["version"] == 2
    status, after = call(registry, "GET", "/api/script-library/scripts/save")
    assert after["digest"] != before["digest"]
    assert after["digest"] == script_digest(Script.model_validate(after["entity"]))

    status, body = call(
        registry,
        "PUT",
        "/api/script-library/scripts/save",
        {"expected_revision": body["revision"], "entity": {**after["entity"]}},
    )
    assert status == 200, body
    assert body["entity"]["version"] == 2, "内容没变不白涨版本"


def test_a_stale_revision_on_an_entity_endpoint_is_a_409(registry, runs_dir: Path) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    stale = body["revision"]
    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/rooms/room.shop?expected_revision={stale}",
    )
    assert status == 200, body
    before = library_path(runs_dir).read_bytes()

    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/rooms/room.draw?expected_revision={stale}",
    )

    assert status == 409, body
    assert library_path(runs_dir).read_bytes() == before


def test_a_whole_library_write_bumps_only_the_scripts_that_changed(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    changed = dump(library())
    changed["scripts"][0]["name"] = "整库改过"
    changed["scripts"][0]["version"] = 1  # 客户端送来的版本号不作数（服务端管）

    status, body = put_library(registry, changed, body["revision"])

    assert status == 200, body
    assert body["library"]["scripts"][0]["version"] == 2, "语义变了 ⇒ version +1"
    status, body = put_library(registry, changed, body["revision"])
    assert status == 200, body
    assert body["library"]["scripts"][0]["version"] == 2, "内容没变不白涨版本"


def test_layers_nodes_and_edges_are_created_read_updated_and_deleted(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    base = "/api/script-library/scripts/save/layers"

    status, body = call(
        registry,
        "POST",
        base,
        {
            "expected_revision": body["revision"],
            "entity": {"id": "s2", "name": "新大节", "grid": {"rows": 1, "cols": 2}},
        },
    )
    assert status == 200, body
    assert body["errors"] == []
    status, body = call(registry, "GET", base)
    assert [layer["id"] for layer in body["items"]] == ["s1", "s2"]

    status, body = call(registry, "GET", f"{base}/s2")
    assert status == 200 and body["entity"]["name"] == "新大节"

    for node_id, col in (("a", 0), ("b", 1)):
        status, body = call(
            registry,
            "POST",
            f"{base}/s2/nodes",
            {
                "expected_revision": body["revision"],
                "entity": {"id": node_id, "row": 0, "col": col, "room": "room.shop"},
            },
        )
        assert status == 200, body
        assert body["errors"] == []

    status, body = call(registry, "PUT", f"{base}/s2/nodes/b", {
        "expected_revision": body["revision"],
        "entity": {"id": "b", "row": 0, "col": 1, "room": "room.story"},
    })
    assert status == 200, body
    assert body["entity"]["room"] == "room.story"

    status, body = call(
        registry,
        "POST",
        f"{base}/s2/edges",
        {"expected_revision": body["revision"], "entity": {"from": "a", "to": "b"}},
    )
    assert status == 200, body
    assert body["errors"] == []

    status, body = call(registry, "GET", f"{base}/s2/edges/a/b")
    assert status == 200 and body["entity"]["requires"] == {"flags": [], "not_flags": []}

    status, body = call(
        registry,
        "PUT",
        f"{base}/s2/edges/a/b",
        {
            "expected_revision": body["revision"],
            "entity": {"requires": {"flags": ["flag.x"], "not_flags": []}},
        },
    )
    assert status == 200, body
    assert body["entity"]["requires"] == {"flags": ["flag.x"], "not_flags": []}

    status, body = call(
        registry,
        "POST",
        f"{base}/s2/clone",
        {"expected_revision": body["revision"]},
    )
    assert status == 200, body
    assert body["entity"]["id"] == "s2-copy"
    assert body["errors"] == []
    status, body = call(
        registry,
        "POST",
        f"{base}/s2/rename",
        {"expected_revision": body["revision"], "new_id": "s2-renamed"},
    )
    assert status == 200, body
    assert body["entity"]["id"] == "s2-renamed"

    status, body = call(
        registry,
        "DELETE",
        f"{base}/s2-renamed?expected_revision={body['revision']}",
    )
    assert status == 200, body
    status, body = call(registry, "GET", base)
    assert [layer["id"] for layer in body["items"]] == ["s1", "s2-copy"]


CLONE_CASES = (
    ("scripts", "save"),
    ("rooms", "room.story"),
    ("templates", "tpl.grunt"),
    ("skill_pools", "pool.grunts"),
    ("events", "ev.village"),
    ("event_pools", "ep.village"),
    ("global_skills", "gs.enemy"),
)


@pytest.mark.parametrize("kind,ident", CLONE_CASES)
def test_cloning_any_entity_rewrites_the_id_and_leaves_the_original_alone(
    registry, runs_dir: Path, kind: str, ident: str
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, before = call(registry, "GET", f"/api/script-library/{kind}/{ident}")
    assert status == 200, before

    status, body = call(
        registry,
        "POST",
        f"/api/script-library/{kind}/{ident}/clone",
        {"expected_revision": before["revision"]},
    )

    assert status == 200, (kind, body)
    assert body["entity"]["id"] == f"{ident}-copy"
    assert body["errors"] == [], (kind, body["errors"])
    status, original = call(registry, "GET", f"/api/script-library/{kind}/{ident}")
    assert original["entity"] == before["entity"], "副本不共享身份：原件逐字段不变"


def test_the_first_write_may_create_an_empty_library_without_a_revision(
    registry, runs_dir: Path
) -> None:
    """票 14 的"空库合法"：编辑器把剧本删光之后，第一次落盘没有旧 revision 可对。"""
    status, body = put_library(
        registry, {"script_schema_version": 2, "scripts": []}, None
    )

    assert status == 200, body
    assert body["library"]["scripts"] == []
    assert body["library"]["rooms"] == []
    assert body["errors"] == []
    status, body = get_library(registry)
    assert body["source"] == "user"
    assert body["library"]["scripts"] == []


def test_create_collisions_and_unknown_ids_follow_the_endpoint_semantics(
    registry, runs_dir: Path
) -> None:
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    entity = NEW_ENTITIES["rooms"]
    base = "/api/script-library/rooms"

    status, body = call(
        registry, "POST", base, {"expected_revision": body["revision"], "entity": entity}
    )
    assert status == 200, body
    status, body = call(
        registry, "POST", base, {"expected_revision": body["revision"], "entity": entity}
    )
    assert status == 409, (body, "同 id 再建一次是冲突，不是覆盖")

    status, body = call(registry, "GET", f"{base}/room.missing")
    assert status == 404, body
    status, body = call(
        registry,
        "DELETE",
        f"{base}/room.missing?expected_revision={revision_of(registry)}",
    )
    assert status == 404, body


# ---------------------------------------------------------------------------
# I. 编辑器表单 → 收集 → 真端点 → 读回（M8 票 15 / spec §2 §3 §9）
# ---------------------------------------------------------------------------
#
# `scriptEditorCollect` 把表单 / 草稿收成一条库实体。它的判据（哪些房间种类带 `battle`
# 载荷、`Script.global_skills` 能不能勾选、`global_skills` 收哪一种形态）只有**真的跑那段
# 产品 JS** 才能证明——在 Python 里写一份等价的收集逻辑就是第二份实现（评审 Standards §1）。
# 故这里用 node 的 `vm` 载入**真的** `script-editor.js`（与 `tests/test_web_static.py` 的
# 探针同一个姿态：只造 DOM 垫片，不抄 JS），收集出来的实体再走**真的** `serve._Handler`
# 落盘，最后读回断往返。红落在断言上：收集口坏了是断言失败，不是加载期 ReferenceError。

_EDITOR_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* 垫片元素：产品脚本只碰这一个小面（`className` / `classList` / `children` / `value` /
 * `checked` / `setAttribute`）——渲染与收集口都走它，别的一概不实现（缺了就红在断言上）。 */
function makeElement(tag) {
  const node = {
    tagName: String(tag).toUpperCase(),
    id: "",
    type: "",
    className: "",
    textContent: "",
    value: "",
    checked: false,
    disabled: false,
    hidden: false,
    min: "",
    max: "",
    style: {},
    children: [],
    attrs: {},
    /* 监听登记表（M8 票 22）：网格格子的点击 / 拖放由**产品自己的处理器**接，探针按 DOM 冒泡
     * 顺序调用它们（`__dispatch`）——不在测试里抄第二份点击判据。真 DOM 的其它行为不实现。 */
    listeners: {},
    appendChild(child) {
      node.children.push(child);
      child.parent = node;
      return child;
    },
    /* 真 DOM 有 `insertBefore`：产品脚本用它把「自动生成的 id」插到名称字段之后（票 21）。 */
    insertBefore(child, ref) {
      const at = ref === null || ref === undefined ? -1 : node.children.indexOf(ref);
      if (at < 0) node.children.push(child);
      else node.children.splice(at, 0, child);
      child.parent = node;
      return child;
    },
    /* 产品脚本重铺容器时一律 `innerHTML = ""`（真 DOM 会清空子节点）。垫片原来只当普通属性
     * 赋值，重绘于是**叠加**出第二个同名输入框，`$()` 读回旧的那个——票 21 的「再建一条」
     * 正是这个形状。这里只实现清空这一档（不解析别的字符串）。 */
    set innerHTML(value) {
      if (!value) node.children.length = 0;
    },
    setAttribute(key, value) { node.attrs[String(key)] = String(value); },
    getAttribute(key) {
      return Object.prototype.hasOwnProperty.call(node.attrs, key) ? node.attrs[key] : null;
    },
    removeAttribute(key) { delete node.attrs[String(key)]; },
    addEventListener(type, handler) {
      const key = String(type);
      const list = node.listeners[key] || (node.listeners[key] = []);
      if (!list.includes(handler)) list.push(handler);
    },
    removeEventListener(type, handler) {
      const list = node.listeners[String(type)] || [];
      const at = list.indexOf(handler);
      if (at >= 0) list.splice(at, 1);
    },
    /* `Element.closest` 的最小面：只认产品代码用到的三种选择器（类 / 属性 / 带值属性）。 */
    closest(selector) {
      let current = node;
      while (current) {
        if (matchesSelector(current, selector)) return current;
        current = current.parent || null;
      }
      return null;
    },
    focus() {},
    scrollIntoView() {},
    classList: {
      add(name) {
        const parts = String(node.className || "").split(/\s+/).filter(Boolean);
        if (!parts.includes(name)) parts.push(name);
        node.className = parts.join(" ");
      },
      remove(name) {
        node.className = String(node.className || "").split(/\s+/)
          .filter((part) => part && part !== name).join(" ");
      },
      contains(name) { return String(node.className || "").split(/\s+/).includes(name); },
      toggle(name, on) {
        const want = on === undefined ? !node.classList.contains(name) : Boolean(on);
        if (want) node.classList.add(name); else node.classList.remove(name);
        return want;
      },
    },
  };
  return node;
}

function findById(root, id) {
  if (!root) return null;
  if (root.id === id) return root;
  for (const child of root.children || []) {
    const found = findById(child, id);
    if (found) return found;
  }
  return null;
}

/* `Element.matches` 的最小面（配合垫片的 `closest`）：只认产品代码用到的三种选择器。 */
function matchesSelector(node, selector) {
  const text = String(selector || "");
  if (text.startsWith(".")) return node.classList.contains(text.slice(1));
  if (text.startsWith("[")) {
    const inner = text.slice(1, -1);
    const eq = inner.indexOf("=");
    if (eq < 0) return node.getAttribute(inner) !== null;
    const key = inner.slice(0, eq);
    const want = inner.slice(eq + 1).replace(/^["']|["']$/g, "");
    return node.getAttribute(key) === want;
  }
  if (text.startsWith("#")) return node.id === text.slice(1);
  return String(node.tagName || "").toLowerCase() === text.toLowerCase();
}

/* 按 DOM 冒泡顺序（目标 → 祖先）把一条事件交给产品登记的处理器：没有捕获阶段。
 * 处理器可以是 async（拖放落格那条会发 PUT），一律 await。 */
async function dispatchEvent(node, type) {
  const event = {
    type,
    target: node,
    defaultPrevented: false,
    preventDefault() { event.defaultPrevented = true; },
    stopPropagation() {},
  };
  const running = [];
  for (let current = node; current; current = current.parent || null) {
    for (const handler of (current.listeners && current.listeners[type]) || []) {
      running.push(Promise.resolve(handler(event)));
    }
  }
  await Promise.all(running);
  return event;
}

const bundle = JSON.parse(readFileSync(process.argv[2], "utf8"));
const editorPath = process.argv[3];
const library = bundle.library;
const catalog = bundle.catalog || null;
const relics = bundle.relics || null;
const cases = bundle.cases || {};

function makeSandbox() {
  const context = vm.createContext({
    console,
    document: { createElement: (tag) => makeElement(tag), addEventListener() {} },
  });
  context.globalThis = context;
  context.window = context;
  context.state = { script: { catalog } };
  /* core.js 的共享纯函数：本探针只走编辑器的表单 / 收集口，不渲染武将名 / 浮层。
   * 技能检索的判据住 core.js（真页面会加载它）；探针按同一口径给一个最小实现：中文名 /
   * 拥有者 / id 子串（`grant_skill` 的检索选择器要真的能搜到人）。 */
  context.KINGDOM_LABELS = {};
  context.kingdomLabel = (kingdom) => String(kingdom || "");
  context.skillRowMatchesQuery = (row, needle) => {
    const text = `${(row || {}).name || ""} ${(row || {}).owner || ""} ${(row || {}).id || ""}`
      .toLowerCase();
    return text.includes(String(needle || "").trim().toLowerCase());
  };
  context.heroRowMatchesQuery = () => false;
  context.api = async () => ({});
  context.show = () => {};
  /* 文档层根 + 表单根分开：真页面里 `#script-editor-form` 之外还有静态壳（大节页的下拉 /
   * 网格 / 边列表），表单重铺（`innerHTML = ""`）不许把它们一起清掉。 */
  const doc = makeElement("div");
  const root = makeElement("div");
  root.id = "script-editor-form";
  doc.appendChild(root);
  context.__doc = doc;
  context.__root = root;
  context.$ = (id) => findById(context.__doc, id);
  /* 网格点击 / 拖放：探针把事件派给**产品自己登记的处理器**（按 DOM 冒泡，目标 → 祖先）。 */
  context.__dispatch = (node, type) => dispatchEvent(node, type);
  vm.runInContext(readFileSync(editorPath, "utf8"), context, {
    filename: "script-editor.js",
  });
  return context;
}

/* 一条编辑器用例的初始态（与 `scriptEditorState()` 的形状同键：探针只覆盖用到的那些）。 */
function editorState(spec) {
  return {
    library,
    revision: "probe-revision",
    source: "user",
    errors: [],
    warnings: [],
    advisories: [],
    mode: "edit",
    kind: spec.kind,
    scriptId: spec.scriptId || "save",
    layerId: spec.layerId || null,
    selected: (spec.draft || {}).id || null,
    draft: spec.draft || null,
    tab: "detail",
    heroes: null,
    catalog,
    relics,
    skillSearch: {},
    heroSearch: { query: "", rows: [] },
  };
}

function runCase(name, spec) {
  const context = makeSandbox();
  context.state.script.editor = editorState(spec);
  const payload = JSON.stringify(spec);
  return JSON.parse(vm.runInContext(`((spec) => {
    /* useDefault：草稿由**产品**的「新建」缺省值函数给出（不把缺省值抄进用例 JSON）。 */
    const draft = spec.useDefault
      ? scriptEditorDefaultDraft(spec.kind)
      : state.script.editor.draft;
    state.script.editor.draft = draft;
    const root = $("script-editor-form");
    if (spec.kind === "rooms") scriptEditorFillRoomForm(root, draft);
    else scriptEditorFillForm(root, spec.kind, draft);
    const checked = spec.checked || [];
    for (const node of scriptEditorWalk(root, [])) {
      if (node.classList.contains("script-editor-global-check")) {
        node.checked = checked.includes(node.getAttribute("data-ref"));
      }
    }
    return JSON.stringify(scriptEditorCollect(spec.kind, draft));
  })(${payload})`, context, { filename: `case-${name}.js` }));
}

/* 一条实体的「新建」缺省值：直接问**产品**函数（不把缺省形状抄进用例 JSON）。 */
function runDefaultCase(kind) {
  const context = makeSandbox();
  context.state.script.editor = editorState({ kind });
  return JSON.parse(vm.runInContext(
    `JSON.stringify(scriptEditorDefaultDraft(${JSON.stringify(kind)}))`,
    context, { filename: "case-default.js" }));
}

/* 问号池条目行（三源编辑器，房间级覆盖池与 `question_pools` 表共用）：
 * `before` = 未动过控件的收集结果；`rows` = 每行的源 / 取值 / 权重 / 取值选择器的选项；
 * `entity` = 按 `picks`（[[行号, 值], …]）改过之后的收集结果。 */
function runPoolCase(spec) {
  const context = makeSandbox();
  context.state.script.editor = editorState({ kind: spec.kind, draft: spec.draft });
  const payload = JSON.stringify(spec);
  return JSON.parse(vm.runInContext(`((spec) => {
    const draft = state.script.editor.draft;
    const root = $("script-editor-form");
    if (spec.kind === "rooms") scriptEditorFillRoomForm(root, draft);
    else scriptEditorFillForm(root, spec.kind, draft);
    const rowNodes = scriptEditorByClass(root, "script-editor-pool-row");
    const rows = rowNodes.map((row) => {
      const source = scriptEditorByClass(row, "script-editor-pool-source")[0] || null;
      const value = scriptEditorByClass(row, "script-editor-pool-value")[0] || null;
      const weight = scriptEditorByClass(row, "script-editor-pool-weight")[0] || null;
      return {
        source: source ? String(source.value) : null,
        value: value ? String(value.value) : null,
        weight: weight ? String(weight.value) : null,
        options: value
          ? value.children.map((node) => ({
            value: String(node.value), label: String(node.textContent) }))
          : [],
      };
    });
    const before = scriptEditorCollect(spec.kind, draft);
    for (const [index, value] of spec.picks || []) {
      const row = rowNodes[index];
      const select = row ? scriptEditorByClass(row, "script-editor-pool-value")[0] : null;
      if (select) select.value = String(value);
    }
    return JSON.stringify({
      before, entity: scriptEditorCollect(spec.kind, draft), rows,
    });
  })(${payload})`, context, { filename: "case-pool.js" }));
}

/* 事件池的 `events` 行（引用选择器）：`rows` = 每行的当前值与选项，`before` / `entity` 同
 * `runPoolCase`（`picks` 也可以改行里的引用选择器）。 */
function runEventPoolCase(spec) {
  const context = makeSandbox();
  context.state.script.editor = editorState({ kind: "event_pools", draft: spec.draft });
  const payload = JSON.stringify(spec);
  return JSON.parse(vm.runInContext(`((spec) => {
    const draft = state.script.editor.draft;
    const root = $("script-editor-form");
    scriptEditorFillForm(root, "event_pools", draft);
    const rowNodes = scriptEditorByClass(root, "script-editor-ref-row");
    const selectOf = (row) =>
      row.children.find((node) => node.tagName === "SELECT") || null;
    const before = scriptEditorCollect("event_pools", draft);
    const rows = rowNodes.map((row) => {
      const select = selectOf(row);
      return {
        ref: row.getAttribute("data-ref"),
        value: select ? String(select.value) : null,
        options: select
          ? select.children.map((node) => ({
            value: String(node.value), label: String(node.textContent) }))
          : [],
      };
    });
    for (const [index, value] of spec.picks || []) {
      const select = rowNodes[index] ? selectOf(rowNodes[index]) : null;
      if (select) select.value = String(value);
    }
    return JSON.stringify({
      before, entity: scriptEditorCollect("event_pools", draft), rows,
    });
  })(${payload})`, context, { filename: "case-event-pool.js" }));
}

/* 事件房的**载荷切换**（M8 票 19）：单个事件 / 事件池恰好一个。
 * 每步都是产品的真实路径：改载荷下拉 → `scriptEditorCollect`（= 下拉 change 处理器那一下，
 * 另一份载荷随之落 null）→ 按产品重铺表单（`scriptEditorRender` 后半段的 `FillRoomForm`）→
 * 选该形态的引用 → 再收集（= 保存那一下）。`forms` = 每次重铺后的表单读数，`steps` = 每步的
 * 表单读数 + 收集结果。 */
function runEventPayloadCase(spec) {
  const context = makeSandbox();
  context.state.script.editor = editorState({ kind: "rooms", draft: spec.draft });
  const payload = JSON.stringify(spec);
  return JSON.parse(vm.runInContext(`((spec) => {
    const root = $("script-editor-form");
    const refill = () => {
      root.children = [];
      scriptEditorFillRoomForm(root, state.script.editor.draft);
    };
    const snapshot = () => {
      const event = $("script-editor-field-event");
      const pool = $("script-editor-field-event-pool");
      const form = $("script-editor-field-event-payload");
      const options = (select) => select
        ? select.children.map((node) => ({
          value: String(node.value), label: String(node.textContent) }))
        : [];
      return {
        payload: form ? String(form.value) : null,
        event: event ? String(event.value) : null,
        pool: pool ? String(pool.value) : null,
        eventOptions: options(event),
        poolOptions: options(pool),
      };
    };
    refill();
    const forms = [snapshot()];
    const steps = [];
    for (const step of spec.steps || []) {
      const select = $("script-editor-field-event-payload");
      if (select) select.value = String(step.payload);
      state.script.editor.draft = scriptEditorCollect("rooms", state.script.editor.draft);
      refill();
      if (step.event) {
        const pick = $("script-editor-field-event");
        if (pick) pick.value = String(step.event);
      }
      if (step.pool) {
        const pick = $("script-editor-field-event-pool");
        if (pick) pick.value = String(step.pool);
      }
      forms.push(snapshot());
      steps.push({
        form: snapshot(),
        entity: scriptEditorCollect("rooms", state.script.editor.draft),
      });
    }
    return JSON.stringify({ forms, steps });
  })(${payload})`, context, { filename: "case-event-payload.js" }));
}

/* 事件级前置条件（M8 票 29）：事件表单的「前置条件」= 与边 / 选项**同一套** `Requirement`
 * 编辑器（六个字段同名）。`fields` = 表单回填的控件读数；`hint` = 列范围提示（只读）；
 * `untouched` = 未动任何控件的收集结果（往返）；`entity` = 把 `skills_min` 改成 4 之后的
 * 收集结果（证明收集口读的是**表单**，不是草稿）。 */
function runEventRequiresCase(spec) {
  const context = makeSandbox();
  context.state.script.editor = editorState({
    kind: "events", draft: spec.draft, layerId: spec.layerId,
  });
  const payload = JSON.stringify(spec);
  return JSON.parse(vm.runInContext(`((spec) => {
    const draft = state.script.editor.draft;
    const root = $("script-editor-form");
    scriptEditorFillForm(root, "events", draft);
    const read = (id) => {
      const node = $(id);
      return node ? String(node.value) : null;
    };
    const fields = {};
    for (const field of [
      "flags", "not_flags", "morale_min", "coins_min", "skills_min", "troop_min",
    ]) {
      fields[field] = read("script-editor-field-requires-" + field);
    }
    const hint = $("script-editor-event-columns-hint");
    const untouched = scriptEditorCollect("events", draft);
    const skills = $("script-editor-field-requires-skills_min");
    if (skills && spec.editSkillsMin !== undefined) {
      skills.value = String(spec.editSkillsMin);
    }
    return JSON.stringify({
      fields,
      hint: hint ? String(hint.textContent) : null,
      untouched,
      entity: scriptEditorCollect("events", draft),
    });
  })(${payload})`, context, { filename: "case-event-requires.js" }));
}

/* 事件选项的**奖惩列表**（M8 票 31）：14 种效果逐条「加入 → 改字段 → 收集 → 回填 → 再收集」。
 *
 * 每一步都走产品的真实路径：「加一条奖惩 / 改种类 / 上移下移 / 删」按 DOM 冒泡派给**产品
 * 自己登记的处理器**（`__dispatch`），字段只动表单控件（与作者手输同一条读取口），技能选择器
 * 走「输入检索 → 点结果」两下。`before` / `edited` / `refilled` = 每次重铺后的表单读数；
 * `collected` / `again` = 两次 `scriptEditorCollect`（回填后的第二次必须与第一次相同）；
 * `errors` = 收集口判红的可读清单；`save` = 未知种类 / 兵数量越界时保存被挡住（一条请求都不发）。 */
async function runEventEffectsCase(spec) {
  const context = makeSandbox();
  const calls = [];
  context.__calls = calls;
  context.api = async (path, options) => {
    calls.push({ path, method: (options || {}).method || "GET" });
    return {};
  };
  context.state.script.editor = editorState({
    kind: "events", draft: spec.draft, layerId: spec.layerId,
  });
  const payload = JSON.stringify(spec);
  return JSON.parse(await vm.runInContext(`(async (spec) => {
    const ed = state.script.editor;
    const rowsOf = (option) => {
      const box = $("script-editor-effects-" + option);
      return box ? scriptEditorByClass(box, "script-editor-effect") : [];
    };
    const controlOf = (row, key) => scriptEditorWalk(row, [])
      .find((node) => node.getAttribute("data-effect-field") === key) || null;
    const readRow = (row) => {
      const kindSelect = scriptEditorByClass(row, "script-editor-effect-kind")[0] || null;
      const fields = {};
      const selects = {};
      for (const node of scriptEditorWalk(row, [])) {
        const key = node.getAttribute("data-effect-field");
        if (!key) continue;
        const value = node.value === undefined || node.value === null ? "" : String(node.value);
        if (node.tagName === "SELECT") {
          selects[key] = {
            value,
            options: node.children.map((option) => ({
              value: String(option.value), label: String(option.textContent),
            })),
          };
        } else if (node.tagName === "INPUT" || node.tagName === "TEXTAREA") {
          fields[key] = value;
        }
      }
      /* 每个字段的标签文案（script-editor-effect-field 包装里的那个 span.dim）：
       * 作者看到的说明是需求的一部分（票 32 的「初始体力同步」/「中文名检索」）。 */
      const labels = {};
      for (const wrap of scriptEditorByClass(row, "script-editor-effect-field")) {
        const labelNode = (wrap.children || [])
          .find((child) => child.classList.contains("dim"));
        if (!labelNode) continue;
        const tagged = wrap.getAttribute("data-effect-field") !== null
          ? wrap
          : scriptEditorWalk(wrap, [])
            .find((node) => node.getAttribute("data-effect-field") !== null);
        const key = tagged
          ? tagged.getAttribute("data-effect-field")
          : (wrap.classList.contains("script-editor-effect-skill") ? "skill" : null);
        if (key) labels[key] = String(labelNode.textContent);
      }
      const holder = scriptEditorByClass(row, "script-editor-effect-skill")[0] || null;
      const current = scriptEditorByClass(row, "script-editor-effect-skill-current")[0] || null;
      /* 多选技能选择器（票 32）：已加列表每行 = data-skill + 中文名文案 +（重复时的）×N。 */
      const skillsHolder = scriptEditorByClass(row, "script-editor-effect-skills")[0] || null;
      const skillRows = skillsHolder
        ? scriptEditorByClass(skillsHolder, "script-editor-effect-skill-row").map((node) => ({
          id: node.getAttribute("data-skill"),
          label: String((scriptEditorByClass(node, "script-editor-skill-label")[0] || {})
            .textContent || ""),
          count: String((scriptEditorByClass(node, "script-editor-skill-count")[0] || {})
            .textContent || ""),
        }))
        : [];
      const error = scriptEditorByClass(row, "script-editor-effect-error")[0] || null;
      const hint = scriptEditorByClass(row, "script-editor-effect-hint")[0] || null;
      return {
        kind: kindSelect ? String(kindSelect.value) : null,
        fields,
        selects,
        labels,
        skill: holder ? holder.getAttribute("data-effect-skill-id") : null,
        skillLabel: current ? String(current.textContent) : null,
        skillRows,
        error: error ? String(error.textContent) : null,
        hint: hint ? String(hint.textContent) : null,
      };
    };
    const snapshot = () => (spec.draft.options || []).map((option, optionIndex) => {
      const add = $("script-editor-effect-add-" + optionIndex);
      return {
        effects: rowsOf(optionIndex).map(readRow),
        add: add ? String(add.textContent) : null,
      };
    });
    const kindSelectOf = () => $("script-editor-effect-kind-0-0")
      || scriptEditorByClass($("script-editor-form"), "script-editor-effect-kind")[0] || null;
    const kindOptions = () => {
      const select = kindSelectOf();
      return select ? select.children.map((option) => ({
        value: String(option.value), label: String(option.textContent) })) : [];
    };

    scriptEditorRenderForm();
    const before = snapshot();
    for (const op of spec.ops || []) {
      if (op.op === "add") {
        const button = $("script-editor-effect-add-" + op.option);
        if (button) await __dispatch(button, "click");
      } else if (op.op === "kind") {
        const select = $("script-editor-effect-kind-" + op.option + "-" + op.effect);
        if (select) {
          select.value = String(op.value);
          await __dispatch(select, "change");
        }
      } else if (op.op === "form") {
        /* 两形态切换（票 33 的 grant_relic）：select 改值 + 派 change（产品自己重铺表单）。 */
        const row = rowsOf(op.option === undefined ? 0 : op.option)[
          op.effect === undefined ? 0 : op.effect
        ];
        const select = row ? controlOf(row, "form") : null;
        if (select) {
          select.value = String(op.value);
          await __dispatch(select, "change");
        }
      } else if (op.op === "set") {
        const row = rowsOf(op.option === undefined ? 0 : op.option)[
          op.effect === undefined ? 0 : op.effect
        ];
        const control = row ? controlOf(row, op.field) : null;
        if (control) control.value = String(op.value);
      } else if (op.op === "pickSkill") {
        const row = rowsOf(op.option === undefined ? 0 : op.option)[
          op.effect === undefined ? 0 : op.effect
        ];
        const holder = row ? scriptEditorByClass(row, "script-editor-effect-skill")[0] : null;
        const input = holder
          ? scriptEditorByClass(holder, "script-editor-effect-skill-search")[0] : null;
        if (input) {
          input.value = String(op.query || "");
          await __dispatch(input, "input");
          const results = scriptEditorByClass(holder, "script-editor-effect-skill-results")[0];
          const button = results
            ? scriptEditorWalk(results, [])
              .find((node) => node.getAttribute("data-skill") === String(op.value)) : null;
          if (button) await __dispatch(button, "click");
        }
      } else if (op.op === "pickSkills") {
        /* 多选技能选择器（票 32）：输入检索 → 点结果加入列表。 */
        const row = rowsOf(op.option === undefined ? 0 : op.option)[
          op.effect === undefined ? 0 : op.effect
        ];
        const holder = row ? scriptEditorByClass(row, "script-editor-effect-skills")[0] : null;
        const input = holder
          ? scriptEditorByClass(holder, "script-editor-effect-skills-search")[0] : null;
        if (input) {
          input.value = String(op.query || "");
          await __dispatch(input, "input");
          const results = scriptEditorByClass(holder, "script-editor-effect-skills-results")[0];
          const button = results
            ? scriptEditorWalk(results, [])
              .find((node) => node.getAttribute("data-skill") === String(op.value)) : null;
          if (button) await __dispatch(button, "click");
        }
      } else if (op.op === "removeSkill") {
        /* 多选技能列表的行尾「删」：只删这一条（同一 id 的重复条目也只少一个）。 */
        const row = rowsOf(op.option === undefined ? 0 : op.option)[
          op.effect === undefined ? 0 : op.effect
        ];
        const holder = row ? scriptEditorByClass(row, "script-editor-effect-skills")[0] : null;
        const skillRows = holder
          ? scriptEditorByClass(holder, "script-editor-effect-skill-row") : [];
        const target = skillRows[op.index === undefined ? 0 : op.index];
        const button = target
          ? scriptEditorByClass(target, "script-editor-effect-skill-remove")[0] : null;
        if (button) await __dispatch(button, "click");
      } else if (op.op === "move") {
        const button = $("script-editor-effect-" + op.direction + "-" + op.option + "-" + op.effect);
        if (button) await __dispatch(button, "click");
      } else if (op.op === "remove") {
        const button = $("script-editor-effect-remove-" + op.option + "-" + op.effect);
        if (button) await __dispatch(button, "click");
      }
    }
    const edited = snapshot();
    const kinds = kindOptions();
    const collected = scriptEditorCollect("events", ed.draft);
    const collectErrors = (ed.effectErrors || []).slice();
    /* 收集那一下会把行内红字写上（不重铺表单）——先按同一份 DOM 读一遍再回填。 */
    const collectedRows = snapshot();
    ed.draft = collected;
    scriptEditorRenderForm();
    const refilled = snapshot();
    const again = scriptEditorCollect("events", ed.draft);
    let save = null;
    if (spec.save) {
      ed.draft = collected;
      scriptEditorRenderForm();
      const callsBefore = __calls.length;
      const returned = await scriptEditorSave();
      save = {
        returned: returned === null ? null : Boolean(returned),
        calls: __calls.length - callsBefore,
        error: String(ed.error || ""),
      };
    }
    return JSON.stringify({
      before, edited, collected, collectedRows, refilled, again,
      errors: collectErrors,
      kindOptions: kinds,
      save,
      calls: __calls.map((call) => call.path),
    });
  })(${payload})`, context, { filename: "case-event-effects.js" }));
}

/* 标签规则的**表单**（M8 票 35 / ADR-037）：tag / name / text + 触发列表。
 *
 * 每一步都是产品的真实路径：「加一条效果 / 换种类 / 上移下移 / 删 / 加一条触发器」
 * 按 DOM 冒泡派给**产品自己登记的处理器**（`__dispatch`）；字段只动表单控件（= 作者手输）。
 * `before` / `refilled` = 重铺后的表单读数（读的是产品铺出来的控件与类名）；
 * `collected` / `again` = 两次 `scriptEditorCollect`（回填后的第二次必须与第一次相同）；
 * `errors` = `ed.effectErrors`；`save` = 保存走的是哪条端点（通用实体接口）。
 */
async function runTagRuleCase(spec) {
  const context = makeSandbox();
  const calls = [];
  context.__calls = calls;
  context.api = async (path, options) => {
    calls.push({ path, method: (options || {}).method || "GET" });
    return {};
  };
  context.state.script.editor = editorState({
    kind: "tag_rules", draft: spec.draft, layerId: spec.layerId,
  });
  const payload = JSON.stringify(spec);
  return JSON.parse(await vm.runInContext(`(async (spec) => {
    const ed = state.script.editor;
    const triggerRows = () => {
      const box = $("script-editor-triggers");
      return box ? scriptEditorByClass(box, "script-editor-trigger") : [];
    };
    const effectRows = (triggerIndex) => {
      const box = $("script-editor-effects-trigger-" + triggerIndex);
      return box ? scriptEditorByClass(box, "script-editor-effect") : [];
    };
    const controlOf = (row, key) => scriptEditorWalk(row, [])
      .find((node) => node.getAttribute("data-effect-field") === key) || null;
    const readEffect = (row) => ({
      kind: (scriptEditorByClass(row, "script-editor-effect-kind")[0] || {}).value || null,
      rowClass: String(row.className || ""),
      fields: scriptEditorWalk(row, [])
        .filter((node) => node.getAttribute("data-effect-field") !== null)
        .map((node) => ({
          key: node.getAttribute("data-effect-field"),
          value: String(node.value === undefined || node.value === null ? "" : node.value),
          path: node.getAttribute("data-field-path"),
        })),
      fieldPath: (() => {
        const select = scriptEditorByClass(row, "script-editor-effect-kind")[0];
        return select ? select.getAttribute("data-field-path") : null;
      })(),
    });
    const readTriggers = () => triggerRows().map((row, index) => {
      const select = $("script-editor-trigger-" + index + "-on");
      const requires = {};
      for (const key of [
        "flags", "not_flags", "morale_min", "coins_min", "skills_min", "troop_min",
      ]) {
        const input = $("script-editor-trigger-" + index + "-requires-" + key);
        requires[key] = input ? String(input.value) : null;
      }
      const consume = $("script-editor-trigger-" + index + "-consume");
      const effectsBox = $("script-editor-effects-trigger-" + index);
      return {
        index: Number(row.getAttribute("data-trigger-index")),
        on: select ? String(select.value) : null,
        onOptions: select
          ? select.children.map((node) => ({
            value: String(node.value), label: String(node.textContent) }))
          : [],
        requires,
        consume: Boolean(consume && consume.checked),
        effectsBoxClass: effectsBox ? String(effectsBox.className || "") : null,
        effects: effectRows(index).map(readEffect),
      };
    });
    const rowOf = (triggerIndex, effectIndex) => effectRows(triggerIndex)[effectIndex] || null;

    scriptEditorRenderForm();
    const before = readTriggers();
    for (const op of spec.ops || []) {
      if (op.op === "setRule") {
        const input = $("script-editor-field-" + op.field);
        if (input) input.value = String(op.value);
      } else if (op.op === "setTrigger") {
        const select = $("script-editor-trigger-" + op.trigger + "-on");
        if (select) {
          select.value = String(op.value);
          await __dispatch(select, "change");
        }
      } else if (op.op === "setRequires") {
        const input = $("script-editor-trigger-" + op.trigger + "-requires-" + op.field);
        if (input) input.value = String(op.value);
      } else if (op.op === "setConsume") {
        const box = $("script-editor-trigger-" + op.trigger + "-consume");
        if (box) {
          box.checked = Boolean(op.value);
          await __dispatch(box, "change");
        }
      } else if (op.op === "addEffect") {
        const button = $("script-editor-effect-add-trigger-" + op.trigger);
        if (button) await __dispatch(button, "click");
      } else if (op.op === "kind") {
        const select = $("script-editor-effect-kind-trigger-" + op.trigger + "-" + op.effect);
        if (select) {
          select.value = String(op.value);
          await __dispatch(select, "change");
        }
      } else if (op.op === "setEffect") {
        const target = rowOf(op.trigger, op.effect);
        const control = target ? controlOf(target, op.field) : null;
        if (control) control.value = String(op.value);
      } else if (op.op === "moveEffect") {
        const button = $("script-editor-effect-" + op.direction + "-trigger-"
          + op.trigger + "-" + op.effect);
        if (button) await __dispatch(button, "click");
      } else if (op.op === "removeEffect") {
        const button = $("script-editor-effect-remove-trigger-" + op.trigger + "-" + op.effect);
        if (button) await __dispatch(button, "click");
      } else if (op.op === "addTrigger") {
        const button = $("btn-script-editor-trigger-add");
        if (button) await __dispatch(button, "click");
      } else if (op.op === "moveTrigger") {
        const button = $("script-editor-trigger-" + op.direction + "-" + op.trigger);
        if (button) await __dispatch(button, "click");
      } else if (op.op === "removeTrigger") {
        const button = $("script-editor-trigger-remove-" + op.trigger);
        if (button) await __dispatch(button, "click");
      }
    }
    const edited = readTriggers();
    const collected = scriptEditorCollect("tag_rules", ed.draft);
    const collectErrors = (ed.effectErrors || []).slice();
    ed.draft = collected;
    scriptEditorRenderForm();
    const refilled = readTriggers();
    const again = scriptEditorCollect("tag_rules", ed.draft);
    let save = null;
    if (spec.save) {
      ed.draft = collected;
      scriptEditorRenderForm();
      const beforeCalls = __calls.length;
      const returned = await scriptEditorSave();
      save = {
        returned: returned === null ? null : Boolean(returned),
        calls: __calls.slice(beforeCalls),
        error: String(ed.error || ""),
      };
    }
    const effectKindOptions = (() => {
      const select = $("script-editor-effect-kind-trigger-0-0");
      return select
        ? select.children.map((node) => ({
          value: String(node.value), label: String(node.textContent) }))
        : [];
    })();
    return JSON.stringify({
      before, edited, collected, refilled, again,
      errors: collectErrors,
      effectKindOptions,
      calls: __calls.map((call) => call.path),
      save,
    });
  })(${payload})`, context, { filename: "case-tag-rule.js" }));
}

/* 新建实体的**自动 id / 同名确认**（M8 票 21）：整条走产品路径 —— `scriptEditorNew`
 * （缺省草稿 + 表单）→ 改名称输入 → `scriptEditorSave` → 确认条
 * （`scriptEditorConfirmDuplicate` / `scriptEditorCancelDuplicate`）→ POST。
 * `api` 桩只做两件事：记账（每次请求一条）、把落盘后的库交回去（与 `scriptEditorAdopt`
 * 认得的回包同形，新建的那条随之进库，于是「再建一条」拿到的是下一个空号）。 */

/* 一张表的库里实体住哪儿（归属表住在剧本 / 大节里，其余是库级表）。 */
function tablePathOf(kind) {
  if (kind === "scripts") return ["scripts"];
  if (kind === "layers") return ["scripts", 0, "layers"];
  if (kind === "nodes") return ["scripts", 0, "layers", 0, "nodes"];
  return [kind];
}

function libraryTable(lib, path) {
  let node = lib;
  for (const key of path) node = node[key];
  return node;
}

/* 库里全部 `id` 字面量（含归属表里的节点 / 大节）：自动 id 不许撞到**任何**一个。 */
function collectIds(value, out) {
  if (Array.isArray(value)) {
    for (const item of value) collectIds(item, out);
  } else if (value && typeof value === "object") {
    if (typeof value.id === "string") out.add(value.id);
    for (const item of Object.values(value)) collectIds(item, out);
  }
  return out;
}

function newEntitySandbox(spec) {
  const lib = JSON.parse(JSON.stringify(library));
  for (const add of spec.add || []) libraryTable(lib, add.path).push(add.entity);
  const context = makeSandbox();
  const calls = [];
  context.__calls = calls;
  context.api = async (path, options) => {
    const method = (options || {}).method || "GET";
    const body = (options || {}).body ? JSON.parse(options.body) : null;
    calls.push({ path, method, body });
    if (method === "POST" && body && body.entity) {
      libraryTable(lib, tablePathOf(spec.kind)).push(body.entity);
    }
    return {
      library: lib, revision: "probe-revision", source: "user",
      errors: [], warnings: [], advisories: [],
    };
  };
  context.state.script.editor = {
    ...editorState({ kind: spec.kind, scriptId: spec.scriptId, layerId: spec.layerId }),
    library: lib,
    mode: null, draft: null, selected: null,
  };
  return { context, calls };
}

/* 建一次：读草稿 id / 表单里的 id 输入框 / 该字段的标签 / 表单控件的次序。 */
function readNewId(made, kind) {
  return JSON.parse(vm.runInContext(`(() => {
    scriptEditorNew();
    const body = $("script-editor-form").children[0] || null;
    const input = $("script-editor-field-id");
    const wrap = input ? input.parent : null;
    const controls = body
      ? body.children.map((node) => (node.children[1] && node.children[1].id) || "")
      : [];
    return JSON.stringify({
      draftId: String((state.script.editor.draft || {}).id || ""),
      inputId: input ? String(input.value) : null,
      label: wrap && wrap.children[0] ? String(wrap.children[0].textContent) : "",
      controls,
    });
  })()`, made.context, { filename: `case-new-id-${kind}.js` }));
}

/* 每张表各两轮：第一轮 = 空表的第一个自动 id；第二轮 = 把第一条放回该表（模拟它已存在）之后
 * 再新建一次 —— 得到「下一个空号」。 */
function runNewIdsCase(spec) {
  const rows = [];
  for (const kind of spec.kinds) {
    const libraryIds = [...collectIds(JSON.parse(JSON.stringify(library)), new Set())];
    const first = readNewId(newEntitySandbox({ kind, scriptId: "save", layerId: "s1" }), kind);
    const second = readNewId(newEntitySandbox({
      kind, scriptId: "save", layerId: "s1",
      add: [{ path: tablePathOf(kind), entity: { id: first.draftId, name: "占位实体" } }],
    }), kind);
    rows.push({ kind, first, second, libraryIds });
  }
  return rows;
}

/* 新建 → 改名 → 保存（可能弹确认条）→（确认 / 取消 / 直接发）→ 再新建一次。 */
async function runNewSaveCase(spec) {
  const made = newEntitySandbox(spec);
  const payload = JSON.stringify(spec);
  const result = await vm.runInContext(`(async (spec) => {
    const snap = () => {
      const bar = $("script-editor-confirm");
      const name = $("script-editor-field-name");
      return {
        mode: state.script.editor.mode,
        id: String((state.script.editor.draft || {}).id || ""),
        error: state.script.editor.error,
        name: name ? String(name.value) : null,
        calls: __calls.length,
        confirm: bar
          ? {
            message: bar.children[0] ? String(bar.children[0].textContent) : "",
            buttons: scriptEditorWalk(bar, [])
              .filter((node) => node.tagName === "BUTTON")
              .map((node) => String(node.textContent)),
          }
          : null,
      };
    };
    const steps = [];
    scriptEditorNew();
    steps.push(snap());
    const nameInput = $("script-editor-field-name");
    if (nameInput) nameInput.value = spec.name;
    await scriptEditorSave();
    steps.push(snap());
    if (spec.cancel) {
      scriptEditorCancelDuplicate();
      steps.push(snap());
    }
    if (spec.confirm) {
      await scriptEditorConfirmDuplicate();
      steps.push(snap());
    }
    if (spec.thenNew) {
      scriptEditorNew();
      steps.push(snap());
    }
    return JSON.stringify({ steps });
  })(${payload})`, made.context, { filename: "case-new-save.js" });
  return { steps: JSON.parse(result).steps, calls: made.calls };
}

/* 大节页：默认问号池下拉（来源 = 库里的 `question_pools`，可空）+ 「保存默认池」。
 * 该页的静态壳（`index.html` 的网格 / 图 / 边列表）按 id 铺一份最小件；图渲染器与边标签
 * 是 `script-board.js` 的，本探针只加载编辑器，故按同一签名打桩。 */
async function runLayerCase(spec) {
  const context = makeSandbox();
  const root = context.__doc;
  const shell = {
    "script-editor-layer": "div",
    "script-editor-layer-title": "h3",
    "script-editor-layer-hint": "span",
    "script-editor-graph": "div",
    "script-editor-grid-rows": "input",
    "script-editor-grid-cols": "input",
    "script-editor-layer-question-pool": "select",
    "btn-script-editor-layer-pool-save": "button",
    "script-editor-edges": "div",
    "script-editor-edge-from": "select",
    "script-editor-edge-to": "select",
  };
  for (const [id, tag] of Object.entries(shell)) {
    const node = makeElement(tag);
    node.id = id;
    root.appendChild(node);
  }
  context.scriptGraphRender = () => ({ layout: null, edges: [] });
  context.scriptGraphWidth = () => 0;
  context.scriptGraphEdgeLabel = () => "";
  context.state.script.editor = {
    ...editorState({ kind: "layers" }),
    mode: null,
    selected: spec.layerId,
    layerId: spec.layerId,
    tab: "layer",
  };
  const calls = [];
  context.api = async (path, options) => {
    calls.push({
      path,
      method: (options || {}).method || "GET",
      body: (options || {}).body ? JSON.parse(options.body) : null,
    });
    return {
      library, revision: "probe-revision", source: "user",
      errors: [], warnings: [], advisories: [],
    };
  };
  const payload = JSON.stringify(spec);
  const result = await vm.runInContext(`(async (spec) => {
    scriptEditorRenderLayerPage();
    const select = $("script-editor-layer-question-pool");
    const options = select
      ? select.children.map(
        (node) => ({ value: String(node.value), label: String(node.textContent) }))
      : [];
    const initial = select ? String(select.value) : null;
    const saves = [];
    for (const choose of spec.choose || []) {
      /* 每次保存前重新读库里的那一份（保存后产品会重绘，下拉按落盘值复位）。 */
      if (select) select.value = String(choose);
      const picked = select ? String(select.value) : null;
      await scriptEditorSaveLayerPool();
      saves.push({ choose, picked });
    }
    return JSON.stringify({ options, initial, saves });
  })(${payload})`, context, { filename: "case-layer.js" });
  return { ...JSON.parse(result), calls };
}

/* 网格空格子点一下（M8 票 22）：格子在渲染期由**产品**铺出来（`scriptEditorRenderLayerPage` →
 * `scriptEditorWireGraph`），点击 / 拖放由探针按 DOM 冒泡派给产品登记的处理器。`api` 桩记账、
 * 按表追加实体；`failNode` 让**节点 POST** 抛一个服务端形状的 400（房间那条照常成功）。 */
async function runGridCase(spec) {
  const lib = JSON.parse(JSON.stringify(library));
  const context = makeSandbox();
  const root = context.__doc;
  const shell = {
    "script-editor-layer": "div",
    "script-editor-layer-title": "h3",
    "script-editor-layer-hint": "span",
    "script-editor-graph": "div",
    "script-editor-grid-rows": "input",
    "script-editor-grid-cols": "input",
    "script-editor-layer-question-pool": "select",
    "btn-script-editor-layer-pool-save": "button",
    "script-editor-edges": "div",
    "script-editor-edge-from": "select",
    "script-editor-edge-to": "select",
    "script-editor-error": "div",
    "script-editor-hint": "div",
  };
  for (const [id, tag] of Object.entries(shell)) {
    const node = makeElement(tag);
    node.id = id;
    root.appendChild(node);
  }
  context.scriptGraphRender = () => ({
    layout: { rows: spec.rows, cols: spec.cols, cellW: 40, cellH: 40, left: 0, top: 0 },
    edges: [],
  });
  context.scriptGraphWidth = () => 0;
  context.scriptGraphEdgeLabel = () => "";
  const calls = [];
  context.__calls = calls;
  context.api = async (path, options) => {
    const method = (options || {}).method || "GET";
    const body = (options || {}).body ? JSON.parse(options.body) : null;
    calls.push({ path, method, body });
    if (method === "POST" && spec.failNode && path.endsWith("/nodes")) {
      const error = new Error(spec.failNode);
      error.status = 400;
      error.body = { error: spec.failNode, rule_id: "script_library.node_out_of_grid", loc: "" };
      throw error;
    }
    if (method === "POST" && body && body.entity) {
      libraryTable(lib, tablePathOf(path.endsWith("/nodes") ? "nodes" : "rooms")).push(body.entity);
    }
    return {
      library: lib, revision: "probe-revision", source: "user",
      errors: [], warnings: [], advisories: [],
      entity: body && body.entity ? body.entity : undefined,
    };
  };
  context.state.script.editor = {
    ...editorState({ kind: "layers", layerId: spec.layerId || "s1" }),
    library: lib,
    mode: null,
    selected: spec.layerId || "s1",
    tab: "layer",
  };
  const payload = JSON.stringify(spec);
  const result = await vm.runInContext(`(async (spec) => {
    const layerOf = () => (state.script.editor.library.scripts[0].layers || [])[0];
    const valueOf = (id) => { const node = $(id); return node ? String(node.value) : null; };
    /* 一个 select 的全部选项（下拉文案的判据：种类 · 中文名（id））。 */
    const optionsOf = (id) => {
      const select = $(id);
      return select
        ? scriptEditorWalk(select, [])
          .filter((node) => node.tagName === "OPTION")
          .map((node) => ({ value: String(node.value), label: String(node.textContent) }))
        : [];
    };
    /* 表单里全部文字节点（读提示行，不反查产品内部态）。 */
    const formTextOf = () => scriptEditorWalk($("script-editor-form"), [])
      .map((node) => String(node.textContent)).filter(Boolean).join("  ");
    const snap = () => {
      const title = $("script-editor-pending-node-title");
      const errorBox = $("script-editor-error");
      const bar = $("script-editor-confirm");
      return {
        kind: state.script.editor.kind,
        mode: state.script.editor.mode,
        tab: state.script.editor.tab,
        selected: state.script.editor.selected,
        pending: state.script.editor.pendingNode || null,
        edgePick: state.script.editor.edgePick || null,
        calls: __calls.length,
        error: String(state.script.editor.error || ""),
        errorText: errorBox ? String(errorBox.textContent) : null,
        errorHidden: errorBox ? Boolean(errorBox.hidden) : null,
        hint: String(state.script.editor.hint || ""),
        title: title ? String(title.textContent) : null,
        name: valueOf("script-editor-field-name"),
        id: valueOf("script-editor-field-id"),
        row: valueOf("script-editor-field-row"),
        col: valueOf("script-editor-field-col"),
        room: valueOf("script-editor-field-room"),
        roomOptions: optionsOf("script-editor-field-room"),
        formText: formTextOf(),
        nodeRow: valueOf("script-editor-field-node-row"),
        nodeCol: valueOf("script-editor-field-node-col"),
        rooms: (state.script.editor.library.rooms || []).map((item) => item.id),
        nodes: layerOf().nodes.map((item) => ({
          id: item.id, row: item.row, col: item.col, room: item.room })),
        confirm: bar
          ? {
            message: bar.children[0] ? String(bar.children[0].textContent) : "",
            buttons: scriptEditorWalk(bar, [])
              .filter((node) => node.tagName === "BUTTON")
              .map((node) => String(node.textContent)),
          }
          : null,
      };
    };
    scriptEditorRenderLayerPage();
    const graph = $("script-editor-graph");
    const cells = scriptEditorByClass(graph, "script-editor-cell");
    const cellAt = (row, col) => cells.find((node) =>
      Number(node.getAttribute("data-row")) === Number(row)
      && Number(node.getAttribute("data-col")) === Number(col)) || null;
    const marks = cells.map((node) => ({
      row: Number(node.getAttribute("data-row")),
      col: Number(node.getAttribute("data-col")),
      empty: node.getAttribute("data-empty-cell") === "1",
      drop: ((node.listeners || {}).drop || []).length,
    }));
    const steps = [];
    const setValue = async (id, value) => {
      const input = $(id);
      if (!input) return false;
      input.value = String(value);
      await __dispatch(input, "input");
      return true;
    };
    if (spec.action === "click") {
      await __dispatch(cellAt(spec.row, spec.col), "click");
      steps.push(snap());
      /* 节点表单里改行列 / 选一条**已有**房间（保存读的就是改过的值）。 */
      if (spec.edit) {
        if (spec.edit.row !== undefined) await setValue("script-editor-field-row", spec.edit.row);
        if (spec.edit.col !== undefined) await setValue("script-editor-field-col", spec.edit.col);
        steps.push(snap());
      }
      if (spec.room) {
        const select = $("script-editor-field-room");
        if (select) select.value = String(spec.room);
        steps.push(snap());
      }
      /* 票 23 的出口：切到「新建房间」表单，位置沿用这一格（ed.pendingNode）。 */
      if (spec.switchToRoom) {
        await __dispatch($("btn-script-editor-new-room"), "click");
        steps.push(snap());
      }
      if (spec.editPending) {
        if (spec.editPending.row !== undefined) {
          await setValue("script-editor-field-node-row", spec.editPending.row);
        }
        if (spec.editPending.col !== undefined) {
          await setValue("script-editor-field-node-col", spec.editPending.col);
        }
        steps.push(snap());
      }
      if (spec.save === false) return JSON.stringify({ marks, steps });
      const nameInput = $("script-editor-field-name");
      if (nameInput && spec.name) nameInput.value = spec.name;
      await scriptEditorSave();
      steps.push(snap());
      if (spec.confirm) {
        await scriptEditorConfirmDuplicate();
        steps.push(snap());
      }
    } else if (spec.action === "edgePick") {
      state.script.editor.edgePick = spec.pick;
      await __dispatch(cellAt(spec.row, spec.col), "click");
      steps.push(snap());
    } else if (spec.action === "node") {
      /* 节点格子由 \`script-board.js\` 画成 \`.script-node\` 子树（本探针只加载编辑器）：这里放一个
       * 同形的块 + 它自己的 click 处理器（= 产品的「选中节点」那一路），验证网格不抢它。 */
      const node = document.createElement("div");
      node.className = "script-node";
      node.setAttribute("data-node-id", String(spec.id));
      node.addEventListener("click", () => {
        state.script.editor.kind = "nodes";
        state.script.editor.selected = spec.id;
        state.script.editor.mode = null;
        state.script.editor.draft = null;
      });
      graph.appendChild(node);
      await __dispatch(node, "click");
      steps.push(snap());
    } else if (spec.action === "drop") {
      state.script.editor.drag = spec.drag;
      await __dispatch(cellAt(spec.row, spec.col), "drop");
      steps.push(snap());
    }
    return JSON.stringify({ marks, steps });
  })(${payload})`, context, { filename: `case-grid-${spec.action}.js` });
  return { ...JSON.parse(result), calls };
}

/* 两圈轨道（script-batch-2 票 01 §A）：点一颗轨道按钮 = 产品自己的处理器 → 一条 PUT 整份大节。
 *
 * 几何来自桩 `scriptGraphRender`（真布局函数住在 `script-board.js`，本探针不加载它）——
 * 判的是**变换与接线**，几何只用来摆按钮，不参与断言。
 * `spec.layer` 换掉本节（造空列 / 空行用）；`spec.plan` 直接问纯函数（拒绝路径不走按钮——
 * 置灰的键没有监听器，这正是"点不动也发不出请求"）。 */
async function runGridTrackCase(spec) {
  const lib = JSON.parse(JSON.stringify(library));
  lib.scripts[0].layers[0] = spec.layer || bundle.gridTrackLayer;
  const context = makeSandbox();
  const root = context.__doc;
  const shell = {
    "script-editor-layer": "div",
    "script-editor-layer-title": "h3",
    "script-editor-layer-hint": "span",
    "script-editor-col-track": "div",
    "script-editor-row-track": "div",
    "script-editor-graph": "div",
    "script-editor-grid-rows": "input",
    "script-editor-grid-cols": "input",
    "script-editor-layer-question-pool": "select",
    "script-editor-edges": "div",
    "script-editor-edge-from": "select",
    "script-editor-edge-to": "select",
    "script-editor-error": "div",
    "script-editor-hint": "div",
  };
  for (const [id, tag] of Object.entries(shell)) {
    const node = makeElement(tag);
    node.id = id;
    root.appendChild(node);
  }
  context.scriptGraphRender = () => ({
    layout: {
      rows: spec.rows, cols: spec.cols, cellW: 40, cellH: 40,
      left: 8, top: 12, height: 24 + spec.rows * 40,
    },
    edges: [],
  });
  context.scriptGraphWidth = () => 0;
  context.scriptGraphEdgeLabel = () => "";
  const calls = [];
  context.__calls = calls;
  context.api = async (path, options) => {
    const method = (options || {}).method || "GET";
    const body = (options || {}).body ? JSON.parse(options.body) : null;
    calls.push({ path, method, body });
    return {
      library: lib, revision: "probe-revision", source: "user",
      errors: [], warnings: [], advisories: [],
      entity: body && body.entity ? body.entity : undefined,
    };
  };
  context.state.script.editor = {
    ...editorState({ kind: "layers", layerId: spec.layerId || "s1" }),
    library: lib,
    mode: null,
    selected: spec.layerId || "s1",
    tab: "layer",
  };
  const payload = JSON.stringify(spec);
  return JSON.parse(await vm.runInContext(`(async (spec) => {
    scriptEditorRenderLayerPage();
    const readTrack = (id) => {
      const track = $(id);
      return scriptEditorWalk(track, [])
        .filter((node) => node.tagName === "BUTTON")
        .map((node) => ({
          id: node.id,
          title: String(node.title || ""),
          disabled: Boolean(node.disabled),
          left: node.style.left === undefined ? null : String(node.style.left),
          top: node.style.top === undefined ? null : String(node.style.top),
        }));
    };
    const before = {
      cols: readTrack("script-editor-col-track"),
      rows: readTrack("script-editor-row-track"),
    };
    let plan = null;
    if (spec.plan) {
      const layer = state.script.editor.library.scripts[0].layers[0];
      const result = scriptEditorGridShift(layer, spec.plan);
      plan = {
        ok: result.ok,
        reason: String(result.reason || ""),
        advisory: String(result.advisory || ""),
        hint: String(result.hint || ""),
        entity: result.entity || null,
      };
    }
    if (spec.buttonId) {
      const button = $(spec.buttonId);
      if (button) await __dispatch(button, "click");
    }
    const puts = __calls.filter((call) => call.method === "PUT").map((call) => call.body);
    return JSON.stringify({
      before,
      plan,
      puts,
      entity: puts.length ? puts[puts.length - 1].entity : null,
      hint: String(state.script.editor.hint || ""),
      after: {
        cols: readTrack("script-editor-col-track"),
        rows: readTrack("script-editor-row-track"),
      },
    });
  })(${payload})`, context, { filename: `case-grid-track-${spec.name || "x"}.js` }));
}

/* 节点表单的静态读数（M8 票 23）：新建时铺「新建一个房间」那颗键、编辑既有节点时不铺
 * （那一格已经有节点，再走一次会建出第二个节点）。 */
function runNodeFormCase(spec) {
  const context = makeSandbox();
  context.state.script.editor = editorState({ kind: "nodes", draft: spec.draft });
  context.state.script.editor.mode = spec.mode;
  const payload = JSON.stringify(spec);
  return JSON.parse(vm.runInContext(`((spec) => {
    const root = $("script-editor-form");
    scriptEditorFillForm(root, "nodes", state.script.editor.draft);
    const nodes = scriptEditorWalk(root, []);
    return JSON.stringify({
      ids: nodes.map((node) => node.id).filter(Boolean),
      text: nodes.map((node) => String(node.textContent)).filter(Boolean).join("  "),
    });
  })(${payload})`, context, { filename: `case-node-form-${spec.mode}.js` }));
}

const out = {};
for (const [name, spec] of Object.entries(cases)) out[name] = runCase(name, spec);

out.defaults = {};
for (const kind of bundle.defaults || []) out.defaults[kind] = runDefaultCase(kind);

out.pools = {};
for (const [name, spec] of Object.entries(bundle.pools || {})) {
  out.pools[name] = runPoolCase(spec);
}

out.eventPools = {};
for (const [name, spec] of Object.entries(bundle.eventPools || {})) {
  out.eventPools[name] = runEventPoolCase(spec);
}

out.eventPayloads = {};
for (const [name, spec] of Object.entries(bundle.eventPayloads || {})) {
  out.eventPayloads[name] = runEventPayloadCase(spec);
}

out.eventRequires = {};
for (const [name, spec] of Object.entries(bundle.eventRequires || {})) {
  out.eventRequires[name] = runEventRequiresCase(spec);
}

/* 事件选项的奖惩（M8 票 31）：每个 kind 一条往返 + 删 / 上移下移 / 未知种类 / 越界。 */
out.eventEffects = {};
for (const [name, spec] of Object.entries(bundle.eventEffects || {})) {
  out.eventEffects[name] = await runEventEffectsCase(spec);
}

/* 标签规则的表单（M8 票 35）：tag / name / text + 触发列表（on / requires / 效果 / consume）。 */
out.tagRules = {};
for (const [name, spec] of Object.entries(bundle.tagRules || {})) {
  out.tagRules[name] = await runTagRuleCase(spec);
}

if (bundle.layer) out.layer = await runLayerCase(bundle.layer);

/* 网格空格子（M8 票 22）：点一下 / 半条边 / 已有节点 / 拖放四种入口各一条。 */
out.grid = {};
for (const [name, spec] of Object.entries(bundle.grid || {})) {
  out.grid[name] = await runGridCase(spec);
}

/* 两圈轨道（script-batch-2 票 01 §A）：插列 / 插行 / 删空列 / 删空行 / 删非空被拒。 */
out.gridTrack = {};
for (const [name, spec] of Object.entries(bundle.gridTrack || {})) {
  out.gridTrack[name] = await runGridTrackCase({ ...spec, name });
}

/* 节点表单（M8 票 23）：新建 / 编辑两种模式的静态读数（「新建一个房间」这颗键的露面判据）。 */
out.nodeForm = {};
for (const [name, spec] of Object.entries(bundle.nodeForm || {})) {
  out.nodeForm[name] = runNodeFormCase(spec);
}

out.newIds = runNewIdsCase(bundle.newIds || { kinds: [] });
out.newSaves = {};
for (const [name, spec] of Object.entries(bundle.newSaves || {})) {
  out.newSaves[name] = await runNewSaveCase(spec);
}

/* 校验面板的渲染：`errors` 与 `advisories` 两块分区、逐条带 `loc`；提醒条目**不许**是红字类。 */
function runValidationCase(spec) {
  const context = makeSandbox();
  for (const id of ["script-editor-errors", "script-editor-warnings"]) {
    const node = makeElement("div");
    node.id = id;
    context.__root.appendChild(node);
  }
  context.state.script.editor = {
    library, errors: spec.errors || [], advisories: spec.advisories || [],
  };
  const payload = JSON.stringify(spec);
  return JSON.parse(vm.runInContext(`((spec) => {
    scriptEditorRenderValidation();
    const rows = (id) => $(id).children.map((node) => ({
      className: String(node.className),
      text: String(node.textContent),
      loc: node.getAttribute("data-loc"),
      ruleId: node.getAttribute("data-rule-id"),
    }));
    return JSON.stringify({
      errors: rows("script-editor-errors"),
      warnings: rows("script-editor-warnings"),
    });
  })(${payload})`, context, { filename: "case-validation.js" }));
}

out.validation = runValidationCase(bundle.validation || {});
process.stdout.write(JSON.stringify(out));
"""

_ELITE_BATTLE = {
    "allies": [{"role": "ally", "template": "tpl.ally", "protected": True, "boss": False}],
    "enemies": {"draw": {"band": "early", "count": [1, 2]}},
    "victory": {"kind": "survive_rounds", "rounds": 3},
    "global_skills": [{"skill": "gs.enemy", "scale": None}],
    "extra_reward": {"coins": 5, "pick1": 1, "pick2": 0, "pick3": 0},
}
"""精英战房间的战斗编排：三个「只有表单渲染得出来」的量都在（胜利条件带轮数、按档抽敌人、
带区间覆盖的全局技能引用 + 额外奖励），保存后被清空一眼可见。"""


def _probe_catalog() -> dict:
    """`GET /api/skill-catalog` 的 229 行裁成探针够用的三列（名字 / 拥有者来自服务端目录）。"""
    from sgs_web.skill_catalog import skill_catalog

    return {
        row["id"]: {"id": row["id"], "name": row["name"], "owner": row["owner"]}
        for row in skill_catalog()
        if row.get("id")
    }


def _probe_relics() -> list[dict]:
    """`GET /api/script-values` 的 `relics` 段（6 条遗物：id + 显示名）。

    遗物选择器按**显示名**列（用户口径），名字的真源与价值表同一处
    （`display.non_hero_skill_name`）；探针只下发 id + name，不把 6 个名字抄进用例。
    """
    from sgs_web.display import non_hero_skill_name

    return [
        {"id": relic_id, "name": non_hero_skill_name(relic_id) or relic_id}
        for relic_id in load_skill_values().relics
    ]


EFFECT_SKILL = "hero.guanyu.wusheng"
EFFECT_SKILL_NAME = "武圣"
EFFECT_SKILL_OWNER = "关羽"
"""技能选择器按中文名 / 拥有者检索的进料（期望值 = 目录行的原样值，不另抄名字）。"""

EFFECT_SKILL2 = "hero.liubei.rende"
EFFECT_SKILL2_NAME = "仁德"
EFFECT_SKILL2_OWNER = "刘备"
"""第二条技能（票 32：追加列表按中文名检索可以加入多条互不相同的技能）。"""

EFFECT_RELIC = "relic.extra_draw"
EFFECT_RELIC_NAME = "太平要术"
"""遗物选择器的进料：id 属于六条 `relic.*`，下拉里印显示名。"""

EFFECT_NODE = "exit"
"""`close_node` 的进料：存档大节 `s1` 的出口节点（col 2，比事件 `columns.max = 1` 大）。"""

EFFECT_BATTLE = "room.draw"
"""`start_battle` 的进料：库里 `kind == battle` 的第一间房。"""

EFFECT_LABELS = {
    "coins": "铜钱",
    "set_flags": "设置标签",
    "grant_skill": "授予技能",
    "grant_relic": "授予遗物",
    "morale": "士气",
    "morale_max": "士气上限",
    "upgrade_troop": "升级兵",
    "open_reach": "开放可达",
    "close_node": "关闭节点",
    "open_convert": "打开转化台",
    "start_battle": "进入战斗（选战斗房）",
    "troop_count": "兵数量",
    "pick_skill": "技能选择（X 选一）",
    "random_tag": "随机标签（授予 / 失去 X 个）",
    "set_bagua_slot": "开辟兵法槽",
}
"""15 种效果在下拉里的中文名（顺序 = `EventEffect` 联合的顺序，也是下拉的顺序）。

第 14 种 `random_tag` 是票 34 的后端效果，票 35 把它补进编辑面（否则作者写不出
「随机授予 / 失去 X 个标签」）；第 15 种 `set_bagua_slot`（script-batch-2 票 02 / ADR-040）
由票 02 补进编辑面（否则作者写不出兵法槽的奖惩）。"""

_EFFECT_OPS = {
    "coins": [{"op": "set", "field": "amount", "value": "-4"}],
    "set_flags": [
        {"op": "set", "field": "flags", "value": "flag.helped,flag.boss"},
    ],
    "grant_skill": [
        {"op": "pickSkill", "query": EFFECT_SKILL_OWNER, "value": EFFECT_SKILL},
    ],
    "grant_relic": [{"op": "set", "field": "relic", "value": EFFECT_RELIC}],
    "morale": [{"op": "set", "field": "delta", "value": "-2"}],
    "morale_max": [{"op": "set", "field": "delta", "value": "1"}],
    "upgrade_troop": [
        {"op": "set", "field": "d_hp_max", "value": "2"},
        {"op": "set", "field": "d_armor", "value": "1"},
        {"op": "set", "field": "d_start_hand", "value": "-1"},
        # 票 32：`skills` 换成与技能池同一套的检索选择器（中文名 / 拥有者 / id），
        # 检索串用**中文名**，证明作者记不住 id 也能加。
        {"op": "pickSkills", "query": EFFECT_SKILL_NAME, "value": EFFECT_SKILL},
        {"op": "pickSkills", "query": EFFECT_SKILL2_NAME, "value": EFFECT_SKILL2},
    ],
    "open_reach": [{"op": "set", "field": "scope", "value": "random_one"}],
    "close_node": [{"op": "set", "field": "node", "value": EFFECT_NODE}],
    "open_convert": [],
    "start_battle": [{"op": "set", "field": "battle", "value": EFFECT_BATTLE}],
    # 票 33：「X 选一」的 X 是数字输入框（缺省 3；这里填一个非缺省值，往返才证明真读了）。
    # script-batch-2 票 02：候选来源（具名技能池）与稀有度都是下拉；非缺省值往返。
    "pick_skill": [
        {"op": "set", "field": "count", "value": "6"},
        {"op": "set", "field": "pool", "value": "pool.grunts"},
        {"op": "set", "field": "rarity", "value": "rare"},
    ],
    "troop_count": [{"op": "set", "field": "delta", "value": "2"}],
    # 票 35（第 14 种）：随机标签的**方向**是下拉、X 是数字输入框（两个字段都真读）。
    "random_tag": [
        {"op": "set", "field": "mode", "value": "remove"},
        {"op": "set", "field": "count", "value": "4"},
    ],
    # script-batch-2 票 02（第 15 种）：兵法槽的槽数。
    "set_bagua_slot": [{"op": "set", "field": "count", "value": "2"}],
}
"""每种效果「加进来之后怎么填」：只动表单控件（技能走检索 + 点结果）。"""


def _effect_event_draft(effects: list[dict] | None = None, columns=None) -> dict:
    """一条单选项事件：奖惩列表就是被编辑的那一条（效果可为空 / 已有 / 未知种类）。"""
    return {
        "id": "ev.village",
        "name": "奖惩编辑",
        "text": "每个选项的后果逐条写。",
        "columns": columns,
        "requires": None,
        "options": [
            {
                "text": "选项一",
                "requires": {"flags": [], "not_flags": []},
                "effects": list(effects or []),
            }
        ],
    }


def _event_effect_cases() -> dict:
    """探针的奖惩进料：14 种往返 + 删 / 上移下移 / 未知种类 / 兵数量越界 / 换种类清字段。"""
    cases = {}
    for kind, ops in _EFFECT_OPS.items():
        cases[kind] = {
            "layerId": "s1",
            "draft": _effect_event_draft(columns={"min": 0, "max": 1}),
            "ops": [
                {"op": "add", "option": 0},
                {"op": "kind", "option": 0, "effect": 0, "value": kind},
                *ops,
            ],
        }
    cases["reorder"] = {
        "layerId": "s1",
        "draft": _effect_event_draft(
            effects=[
                {"kind": "coins", "amount": 1},
                {"kind": "morale", "delta": 1},
                {"kind": "open_convert"},
            ],
            columns={"min": 0, "max": 1},
        ),
        "ops": [
            {"op": "remove", "option": 0, "effect": 1},
            {"op": "add", "option": 0},
            {"op": "kind", "option": 0, "effect": 2, "value": "troop_count"},
            {"op": "set", "option": 0, "effect": 2, "field": "delta", "value": "3"},
            {"op": "move", "direction": "up", "option": 0, "effect": 2},
            {"op": "move", "direction": "up", "option": 0, "effect": 1},
            {"op": "move", "direction": "down", "option": 0, "effect": 0},
        ],
    }
    cases["unknown"] = {
        "layerId": "s1",
        "draft": _effect_event_draft(
            effects=[{"kind": "evil", "amount": 7}],
            columns={"min": 0, "max": 1},
        ),
        "ops": [],
        "save": True,
    }
    for name, delta in (("troop_zero", 0), ("troop_out_of_range", 4)):
        cases[name] = {
            "layerId": "s1",
            "draft": _effect_event_draft(columns={"min": 0, "max": 1}),
            "ops": [
                {"op": "add", "option": 0},
                {"op": "kind", "option": 0, "effect": 0, "value": "troop_count"},
                {"op": "set", "option": 0, "effect": 0, "field": "delta", "value": str(delta)},
            ],
            "save": True,
        }
    # 票 32：已有 `skills` 回填（同一 id 两条按条数各占一行）+ 行尾删一条 + 再按中文名加一条。
    cases["upgrade_troop_skills"] = {
        "layerId": "s1",
        "draft": _effect_event_draft(
            effects=[{"kind": "upgrade_troop", "skills": [EFFECT_SKILL, EFFECT_SKILL]}],
            columns={"min": 0, "max": 1},
        ),
        "ops": [
            {"op": "removeSkill", "index": 0},
            {"op": "pickSkills", "query": EFFECT_SKILL2_OWNER, "value": EFFECT_SKILL2},
        ],
    }
    cases["switch_kind"] = {
        "layerId": "s1",
        "draft": _effect_event_draft(
            effects=[{"kind": "coins", "amount": 5}],
            columns={"min": 0, "max": 1},
        ),
        "ops": [{"op": "kind", "option": 0, "effect": 0, "value": "morale"}],
    }
    cases["close_node_empty"] = {
        "layerId": "s1",
        "draft": _effect_event_draft(
            effects=[{"kind": "close_node", "node": ""}],
            columns={"min": 0, "max": 2},
        ),
        "ops": [],
    }
    # 票 33：「X 选一」的 X 越界 / 非数字 ⇒ 收集口判红、保存一条请求都不发。
    for name, raw in (
        ("pick_count_zero", "0"),
        ("pick_count_eleven", "11"),
        ("pick_count_not_a_number", "abc"),
    ):
        cases[name] = {
            "layerId": "s1",
            "draft": _effect_event_draft(columns={"min": 0, "max": 1}),
            "ops": [
                {"op": "add", "option": 0},
                {"op": "kind", "option": 0, "effect": 0, "value": "pick_skill"},
                {"op": "set", "option": 0, "effect": 0, "field": "count", "value": raw},
            ],
            "save": True,
        }
    # 票 33：授予遗物的两形态切换——指定 → 随机（清掉那一件）→ 再回到指定。
    cases["grant_relic_random"] = {
        "layerId": "s1",
        "draft": _effect_event_draft(columns={"min": 0, "max": 1}),
        "ops": [
            {"op": "add", "option": 0},
            {"op": "kind", "option": 0, "effect": 0, "value": "grant_relic"},
            {"op": "set", "option": 0, "effect": 0, "field": "relic", "value": EFFECT_RELIC},
            {"op": "form", "option": 0, "effect": 0, "value": "random"},
        ],
    }
    cases["grant_relic_back_to_specific"] = {
        "layerId": "s1",
        "draft": _effect_event_draft(columns={"min": 0, "max": 1}),
        "ops": [
            {"op": "add", "option": 0},
            {"op": "kind", "option": 0, "effect": 0, "value": "grant_relic"},
            {"op": "set", "option": 0, "effect": 0, "field": "relic", "value": EFFECT_RELIC},
            {"op": "form", "option": 0, "effect": 0, "value": "random"},
            {"op": "form", "option": 0, "effect": 0, "value": "specific"},
        ],
    }
    return cases


def _grid_track_layer() -> dict:
    """两圈轨道的本节（票 01 §A 的进料）：存档大节 + 一条两段的默认曲线。"""
    layer = json.loads(json.dumps(dump(library())["scripts"][0]["layers"][0]))
    layer["default_scaling"] = [
        {"from_col": 0, "hp": [0, 0], "draw": [0, 0], "slash": [0, 0]},
        {"from_col": 2, "hp": [1, 1], "draw": [0, 0], "slash": [1, 1]},
    ]
    return layer


def _editor_probe(workdir: Path) -> dict:
    """跑一次真的 `script-editor.js`：表单 → `scriptEditorCollect` 的产出（+ 大节页的下拉）。

    四组进料各投一组断言：`cases`（新建草稿 / 各实体表单的收集口）、`eventPools`（事件池
    引用行的选项与「（无效：…）」）、`pools`（问号池三源条目行）、`layer`（大节页默认池）。
    """
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    cases = {
        "elite": {
            "kind": "rooms",
            "draft": {
                "id": "room.elite",
                "name": "精英战",
                "kind": "elite",
                "text": "深红色的精英战房间。",
                "is_boss": True,
                "event_pool": None,
                "pool": None,
                "battle": _ELITE_BATTLE,
            },
        },
        # 房间的两份奖惩（script-batch-2 票 01 §C / ADR-041）：表单铺两列、收集口收两列。
        # 事件房当载体（组里已有 `room.event`），`on_fail` 写在非战斗房上只算提醒（不判红）。
        "roomRewards": {
            "kind": "rooms",
            "draft": {
                "id": "room.event",
                "name": "村庄",
                "kind": "event",
                "text": "完成时给一个标签，战败时退钱。",
                "is_boss": False,
                "event_pool": "ep.one",
                "pool": None,
                "on_clear": [{"kind": "set_flags", "flags": ["flag.room_done"]}],
                "on_fail": [
                    {"kind": "coins", "amount": -2},
                    {"kind": "morale", "delta": -1},
                ],
            },
        },
        # 商店房带着一条 `on_fail`（写得出来但没意义）：表单整段置灰，收集口照样收回来。
        "shopRewards": {
            "kind": "rooms",
            "draft": {
                "id": "room.shop",
                "name": "行商",
                "kind": "shop",
                "text": "",
                "is_boss": False,
                "on_clear": [],
                "on_fail": [{"kind": "coins", "amount": 4}],
            },
        },
        # 敌人模板的势力 / 性别 / 初始护甲（script-batch-2 票 01 §B）。
        "templateAttrs": {
            "kind": "templates",
            "draft": {
                "id": "tpl.grunt",
                "name": "黄巾力士",
                "band": "early",
                "kingdom": "shu",
                "gender": "female",
                "armor": 3,
                "hp": 3,
                "hp_max": 3,
                "initial_skills": [],
                "random": {"pool": "pool.grunts", "count": [1, 2]},
                "reward": {"coins": 2, "pick1": 0, "pick2": 0, "pick3": 0},
            },
        },
        "grant": {
            "kind": "global_skills",
            "draft": {
                "id": "gs.grant",
                "name": "士气高亢",
                "side": "ally",
                "scale": None,
                "grant": {"skill": "hero.guanyu.wusheng"},
                "when": {
                    "flags": [],
                    "not_flags": [],
                    "morale_min": 3,
                    "troop_min": 1,
                },
            },
        },
        # 反方向：scale 形态的实体保存时也不许被塞进 grant（两形态互斥的另一半）。
        "scale": {
            "kind": "global_skills",
            "draft": {
                "id": "gs.enemy",
                "name": "黄巾之众（敌）",
                "side": "enemy",
                "scale": {"hp": [1, 2], "draw": [0, 1], "slash": [1, 3]},
                "grant": None,
                "when": None,
            },
        },
        "script": {
            "kind": "scripts",
            "draft": {
                "id": "picker",
                "name": "勾选剧本",
                "version": 1,
                "roster": ["nengren", "jie_liubei", "jie_guanyu"],
                "comment": "",
                "layers": [],
                "global_skills": [],
            },
            # 两条都勾上：勾选面 = 剧本库 `global_skills` 表的全部行（顺序即表序）。
            "checked": ["gs.enemy", "gs.ally"],
        },
        # 新建事件池：草稿取产品的缺省值函数（票 17 的 bug 就在这个函数里）。
        "event_pool_default": {"kind": "event_pools", "useDefault": True},
    }
    library_body = dump(library())
    # M8 票 17：大节默认问号池（`question_pools` 是库级表，票 08 已把它放进库；本票给编辑面）。
    # 大节 `s1` 指着它，故大节页的下拉一进页就应有当前值与「（不设默认池）」空档。
    library_body["question_pools"] = [
        {
            "id": "qp.one",
            "name": "大节默认池",
            "entries": [{"source": "room", "room": "room.shop", "weight": 1}],
        }
    ]
    library_body["scripts"][0]["layers"][0]["question_pool"] = "qp.one"
    # M8 票 35：标签规则表（票 34 的库级实体）。编辑器探针要看到这张表进得去列表、自动 id
    # 撞不到既有 id；形态与票 34 的样例一致（宝券 / 受命开荒各一条）。
    library_body["tag_rules"] = [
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
        },
        {
            "id": "tag.shouming",
            "tag": "flag.shouming",
            "name": "受命开荒",
            "text": "进入问号房时获得 5 铜钱",
            "triggers": [
                {
                    "on": "unknown",
                    "requires": None,
                    "effects": [{"kind": "coins", "amount": 5}],
                    "consume": False,
                }
            ],
        },
    ]
    bundle = {
        "library": library_body,
        # 两圈轨道的本节：票 14 的存档大节（3×3 / 5 节点 / 6 条边）+ 两段默认曲线。曲线是
        # 这条用例自己加的（存档大节没有）：插删列时 `from_col` 必须跟着移。
        "gridTrackLayer": _grid_track_layer(),
        "catalog": _probe_catalog(),
        "relics": _probe_relics(),
        "cases": cases,
        "defaults": ["event_pools", "question_pools", "tag_rules"],
        # 事件池 `events` 行的引用选择器：作者库里真出现过 `ep.village` 这种**错域** id。
        "eventPools": {
            "unknown_ref": {
                "draft": {
                    "id": "ep.broken",
                    "name": "坏事件池",
                    "events": ["ep.village", "ev.ambush"],
                },
                "picks": [[0, "ev.village"]],
            }
        },
        # 事件房的两形态载荷（M8 票 19）：从池房切到「单个事件」，再切回池。
        "eventPayloads": {
            "swap": {
                "draft": {
                    "id": "room.event",
                    "name": "村庄",
                    "kind": "event",
                    "text": "",
                    "is_boss": False,
                    "event": None,
                    "event_pool": "ep.one",
                    "pool": None,
                },
                "steps": [
                    {"payload": "event", "event": "ev.ambush"},
                    {"payload": "event_pool", "pool": "ep.village"},
                ],
            }
        },
        # 事件级前置条件（M8 票 29）：六个字段按 `Requirement` 的名字回填 / 收集。
        "eventRequires": {
            "filled": {
                "layerId": "s1",
                "editSkillsMin": 4,
                "draft": {
                    "id": "ev.gated",
                    "name": "有前置条件的事件",
                    "text": "背包里有 3 条技能，商人才会来。",
                    "columns": {"min": 0, "max": 1},
                    "requires": {
                        "flags": ["flag.road_known"],
                        "not_flags": ["flag.sealed"],
                        "morale_min": 1,
                        "coins_min": 2,
                        "skills_min": 3,
                        "troop_min": 1,
                    },
                    "options": [],
                },
            },
            "empty": {
                "layerId": "s1",
                "draft": {
                    "id": "ev.plain",
                    "name": "无条件事件",
                    "text": "",
                    "columns": {"min": 0, "max": 1},
                    "requires": None,
                    "options": [],
                },
            },
        },
        # 事件选项的奖惩列表（M8 票 31）：14 种效果各一条往返 + 顺序 / 未知种类 / 越界。
        "eventEffects": _event_effect_cases(),
        # M8 票 35：标签规则表单。`round_trip` = tag / name / text + 一条 trigger
        # （房间种类 + 条件 + 两条效果 + consume）的回填 / 收集往返；`reorder` = 触发器与
        # 效果列表的增删 / 上下移；`save` = 保存走通用实体端点。
        "tagRules": {
            "round_trip": {
                "layerId": "s1",
                "draft": {
                    "id": "tag.baoquan",
                    "tag": "flag.baoquan",
                    "name": "宝券",
                    "text": "进入商店时消耗：随机获得一件商品",
                    "triggers": [
                        {
                            "on": "shop",
                            "requires": {
                                "flags": ["flag.bao"],
                                "not_flags": [],
                                "coins_min": 1,
                            },
                            "effects": [
                                {"kind": "coins", "amount": -1},
                                {"kind": "morale", "delta": 1},
                            ],
                            "consume": False,
                        }
                    ],
                },
                "ops": [
                    {"op": "setRule", "field": "tag", "value": "flag.baoquan.used"},
                    {"op": "setRule", "field": "text", "value": "进商店先 +10，再 -15"},
                    {"op": "setTrigger", "trigger": 0, "value": "unknown"},
                    {"op": "setRequires", "trigger": 0, "field": "coins_min", "value": "4"},
                    {"op": "setConsume", "trigger": 0, "value": True},
                    {"op": "setEffect", "trigger": 0, "effect": 0, "field": "amount",
                     "value": "-3"},
                    {"op": "setEffect", "trigger": 0, "effect": 1, "field": "delta",
                     "value": "2"},
                ],
            },
            "reorder": {
                "layerId": "s1",
                "draft": {
                    "id": "tag.shouming",
                    "tag": "flag.shouming",
                    "name": "受命开荒",
                    "text": "进问号房 +5",
                    "triggers": [
                        {
                            "on": "shop",
                            "requires": None,
                            "effects": [
                                {"kind": "coins", "amount": 1},
                                {"kind": "morale", "delta": 1},
                                {"kind": "open_convert"},
                            ],
                            "consume": False,
                        }
                    ],
                },
                "ops": [
                    {"op": "removeEffect", "trigger": 0, "effect": 1},
                    {"op": "addEffect", "trigger": 0},
                    {"op": "kind", "trigger": 0, "effect": 2, "value": "troop_count"},
                    {"op": "setEffect", "trigger": 0, "effect": 2, "field": "delta",
                     "value": "3"},
                    {"op": "moveEffect", "direction": "up", "trigger": 0, "effect": 2},
                    {"op": "moveEffect", "direction": "up", "trigger": 0, "effect": 1},
                    {"op": "moveEffect", "direction": "down", "trigger": 0, "effect": 0},
                ],
            },
            # 触发列表的增删 / 上下移：最终两条的**数组顺序**就是进节点时的判定顺序。
            "trigger_order": {
                "layerId": "s1",
                "draft": {
                    "id": "tag.baoquan",
                    "tag": "flag.baoquan",
                    "name": "宝券",
                    "text": "",
                    "triggers": [
                        {
                            "on": "shop",
                            "requires": None,
                            "effects": [{"kind": "coins", "amount": 1}],
                            "consume": False,
                        },
                        {
                            "on": "story",
                            "requires": None,
                            "effects": [{"kind": "morale", "delta": 2}],
                            "consume": True,
                        },
                    ],
                },
                "ops": [
                    {"op": "addTrigger"},
                    {"op": "moveTrigger", "direction": "up", "trigger": 2},
                    {"op": "removeTrigger", "trigger": 1},
                    {"op": "moveTrigger", "direction": "up", "trigger": 1},
                ],
            },
            "save": {
                "layerId": "s1",
                "draft": {
                    "id": "tag.baoquan",
                    "tag": "flag.new",
                    "name": "新标签",
                    "text": "进事件房 +1 士气",
                    "triggers": [
                        {
                            "on": "event",
                            "requires": None,
                            "effects": [{"kind": "morale", "delta": 1}],
                            "consume": True,
                        }
                    ],
                },
                "ops": [{"op": "setRule", "field": "name", "value": "改过名的新标签"}],
                "save": True,
            },
        },
        # 问号池条目的三源编辑器（房间级覆盖池 + `question_pools` 表共用同一套行）。
        "pools": {
            "room_three_sources": {
                "kind": "rooms",
                "draft": {
                    "id": "room.mixed",
                    "name": "混合问号",
                    "kind": "unknown",
                    "text": "三源各一条。",
                    "is_boss": False,
                    "event_pool": None,
                    "pool": [
                        {"source": "event_pool", "event_pool": "ep.one", "weight": 70},
                        {
                            "source": "battle_pool",
                            "battle_rooms": ["room.draw"],
                            "weight": 20,
                        },
                        {"source": "room", "room": "room.shop", "weight": 10},
                    ],
                },
            },
            # v1 的 `{room, weight}`（无 `source`）：读回不丢。
            "room_v1": {
                "kind": "rooms",
                "draft": {
                    "id": "room.v1",
                    "name": "v1 问号",
                    "kind": "unknown",
                    "text": "",
                    "is_boss": False,
                    "event_pool": None,
                    "pool": [
                        {"room": "room.shop", "weight": 2},
                        {"room": "room.event", "weight": 3},
                    ],
                },
            },
            # 引用已不在表里：多一个「（无效：…）」选项并**保持选中**（不静默回落第一项）。
            "room_invalid": {
                "kind": "rooms",
                "draft": {
                    "id": "room.broken",
                    "name": "坏问号",
                    "kind": "unknown",
                    "text": "",
                    "is_boss": False,
                    "event_pool": None,
                    "pool": [{"room": "room.gone", "weight": 2}],
                },
                "picks": [[0, "room.shop"]],
            },
            "question_pool": {
                "kind": "question_pools",
                "draft": {
                    "id": "qp.edited",
                    "name": "编辑出来的默认池",
                    "entries": [
                        {"source": "event_pool", "event_pool": "ep.one", "weight": 70},
                        {
                            "source": "battle_pool",
                            "battle_rooms": ["room.draw"],
                            "weight": 20,
                        },
                        {"source": "room", "room": "room.shop", "weight": 10},
                    ],
                },
            },
        },
        # 大节页：先取消默认池（"" = 不设），再设回 `qp.one`。
        "layer": {"layerId": "s1", "choose": ["", "qp.one"]},
        # 新建实体的自动 id（票 21）：每张表各两轮，第二轮把第一轮的结果放回该表。
        "newIds": {
            "kinds": [
                "scripts", "layers", "nodes", "rooms", "templates",
                "skill_pools", "events", "event_pools", "question_pools", "global_skills",
                "tag_rules",
            ]
        },
        # 同名提醒（票 21）：库里已有「村庄」（room.event），再造一条同名房间。
        # `add` 把第二条同名房间也放进库 ⇒ 断言用户原话里的 N = 2。
        "newSaves": {
            "duplicate_confirm": {
                "kind": "rooms",
                "name": "村庄",
                "confirm": True,
                "thenNew": True,
                "add": [{
                    "path": ["rooms"],
                    "entity": {
                        "id": "room.village.copy", "name": "村庄", "kind": "shop", "text": "",
                    },
                }],
            },
            "duplicate_cancel": {
                "kind": "rooms",
                "name": "村庄",
                "cancel": True,
                "add": [{
                    "path": ["rooms"],
                    "entity": {
                        "id": "room.village.copy", "name": "村庄", "kind": "shop", "text": "",
                    },
                }],
            },
            # 名字不同：没有确认条，直接发。
            "distinct_name": {"kind": "rooms", "name": "从未有过的新房间"},
        },
        # M8 票 23：网格空格子点一下 ⇒ 进**节点**表单（行列预填、房间下拉列已有模板）；
        # 票 22 的「新建房间」退成表单里的一个按钮（`switchToRoom`），两次 POST 的路径照旧。
        # `click` 只开表单（`save: false`）；`pickRoom` 选一条已有房间保存 = 只发节点 POST；
        # `switchRoom` 切到房间表单（位置沿用那一格、仍可改）再保存 = 房间 + 节点两条 POST；
        # `failNode` 让节点 POST 抛 400；`edgePick` = 半条边进行中点同一格；`node` / `drop`
        # 是既有交互的回归面。
        "grid": {
            "click": {
                "action": "click", "rows": 3, "cols": 3, "row": 2, "col": 2,
                "save": False,
            },
            "pickRoom": {
                "action": "click", "rows": 3, "cols": 3, "row": 2, "col": 2,
                "room": "room.unknown",
            },
            "switchRoom": {
                "action": "click", "rows": 3, "cols": 3, "row": 2, "col": 2,
                "switchToRoom": True, "editPending": {"row": 1, "col": 0},
                "name": "空地上的房间",
            },
            "failNode": {
                "action": "click", "rows": 3, "cols": 3, "row": 1, "col": 0,
                "switchToRoom": True, "name": "只建了房间", "failNode": "节点行列超出网格",
            },
            "edgePick": {
                "action": "edgePick", "rows": 3, "cols": 3, "row": 1, "col": 0,
                "pick": "entry",
            },
            "node": {
                "action": "node", "rows": 3, "cols": 3, "row": 0, "col": 0, "id": "entry",
            },
            "drop": {
                "action": "drop", "rows": 3, "cols": 3, "row": 1, "col": 0, "drag": "entry",
            },
            # 同名（库里已有一条「村庄」）⇒ 先确认、确认之后仍然**房间 + 节点**两条 POST。
            "duplicate": {
                "action": "click", "rows": 3, "cols": 3, "row": 1, "col": 0,
                "switchToRoom": True, "name": "村庄", "confirm": True,
            },
        },
        # 节点表单的两种模式（M8 票 23）：「新建房间」那颗键只在新建时铺。
        "nodeForm": {
            "new": {
                "mode": "new",
                "draft": {"id": "node.1", "row": 0, "col": 0, "room": "room.story"},
            },
            "edit": {
                "mode": "edit",
                "draft": {"id": "entry", "row": 0, "col": 0, "room": "room.story"},
            },
        },
        # 两圈轨道（script-batch-2 票 01 §A）：本节 = 票 14 的那张 4×4 图（10 节点 / 13 边 /
        # `from_col` 两段 0 与 2）。插删之后坐标与 `default_scaling` 都要跟着走；删非空列既
        # 置灰（按钮 disabled + title 写明 N）也被纯函数拒绝（不发 PUT）。
        "gridTrack": {
            "insertCol": {
                "rows": 3, "cols": 3, "buttonId": "script-editor-col-insert-1",
            },
            "insertRow": {
                "rows": 3, "cols": 3, "buttonId": "script-editor-row-insert-1",
            },
            "deleteColTaken": {
                "rows": 3, "cols": 3,
                "plan": {"axis": "col", "mode": "delete", "index": 0},
            },
            "deleteColEmpty": {
                "rows": 1, "cols": 3,
                "layer": {
                    "id": "s1", "name": "空列", "grid": {"rows": 1, "cols": 3},
                    "nodes": [
                        {"id": "a", "row": 0, "col": 0, "room": "room.event"},
                        {"id": "b", "row": 0, "col": 2, "room": "room.event"},
                    ],
                    "edges": [{"from": "a", "to": "b"}],
                    "default_scaling": [
                        {"from_col": 0, "hp": [0, 0], "draw": [0, 0], "slash": [0, 0]},
                        {"from_col": 2, "hp": [1, 1], "draw": [0, 0], "slash": [1, 1]},
                    ],
                },
                "buttonId": "script-editor-col-delete-1",
            },
            # 只剩一行时删除键必须点不动：网格至少要留 1 行（服务端的 Grid 也是 `ge=1`）。
            "deleteLastRow": {
                "rows": 1, "cols": 1,
                "layer": {
                    "id": "s1", "name": "一行", "grid": {"rows": 1, "cols": 1},
                    "nodes": [{"id": "a", "row": 0, "col": 0, "room": "room.event"}],
                    "edges": [], "default_scaling": [],
                },
                "plan": {"axis": "row", "mode": "delete", "index": 0},
            },
            "deleteRowEmpty": {
                "rows": 3, "cols": 1,
                "layer": {
                    "id": "s1", "name": "空行", "grid": {"rows": 3, "cols": 1},
                    "nodes": [
                        {"id": "a", "row": 0, "col": 0, "room": "room.event"},
                        {"id": "b", "row": 2, "col": 0, "room": "room.event"},
                    ],
                    "edges": [{"from": "a", "to": "b"}],
                    "default_scaling": [],
                },
                "buttonId": "script-editor-row-delete-1",
            },
        },
        "validation": {
            "errors": [
                {
                    "loc": "/scripts/0/layers/0/nodes/0/room",
                    "rule_id": "script_library.unknown_room",
                    "expected": "rooms 里存在的房间 id",
                    "got": "room.missing",
                }
            ],
            "advisories": [
                {
                    "loc": "/scripts/0/layers/0/nodes/0",
                    "rule_id": "script_library.example_advisory",
                    "expected": "示例提醒（不是红）",
                    "got": "示例原因",
                },
                {
                    "loc": "/scripts/0/layers/0/nodes/1",
                    "rule_id": "script_board.single_target_out_edge",
                    "expected": "出边指向至少两个不同目标",
                    "got": "唯一目标 exit",
                },
            ],
        },
    }
    bundle_path = workdir / "editor-bundle.json"
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    probe = workdir / "editor_probe.mjs"
    probe.write_text(_EDITOR_PROBE, encoding="utf-8")
    result = subprocess.run(
        [
            node,
            str(probe),
            str(bundle_path),
            str(REPO_ROOT / "tools" / "sgs_web" / "static" / "script-editor.js"),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, (
        f"编辑器探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def editor_probe(tmp_path_factory) -> dict:
    """一次探针跑完，三条收集口用例共用（node 启动约 100ms，不必跑三遍）。"""
    return _editor_probe(tmp_path_factory.mktemp("editor-probe"))


def test_saving_an_elite_room_from_the_editor_keeps_its_battle_payload(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """精英战（`elite`）房间与剧情战同形渲染战斗字段 ⇒ 收集口也必须带 `battle`（spec §1）。

    红线是**数据丢失**：`scriptEditorCollect` 曾按 `story || battle` 取载荷，而表单按
    `story || elite` 渲染 ⇒ 保存任何精英战房间都把战斗编排清空，加载器随后报
    `script_library.room_payload_missing`（新种类实际不可编辑保存）。
    """
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    entity = editor_probe["elite"]
    assert entity["kind"] == "elite", f"探针的前置：草稿是精英战房间：{entity}"
    status, body = call(
        registry,
        "POST",
        "/api/script-library/rooms",
        {"expected_revision": body["revision"], "entity": entity},
    )

    assert status == 200, body
    assert body["errors"] == [], (
        f"精英战房间的战斗编排必须还在（否则加载器报 room_payload_missing）：{body['errors']}"
    )
    assert body["entity"]["battle"] == _ELITE_BATTLE, (
        f"保存精英战房间不许把 `battle` 清空：实得 {body['entity']['battle']}"
    )

    status, body = call(registry, "GET", "/api/script-library/rooms/room.elite")
    assert status == 200, body
    assert body["entity"]["battle"] == _ELITE_BATTLE, "读回的也必须是同一份战斗编排"


def test_saving_a_grant_form_global_skill_reads_back_as_grant(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """`grant` 形态（spec §9 / ADR-035）保存后读回仍是 grant，不被塞回 `scale`。

    表单扩成两形态之后，收集口只收**当前形态**：保存 grant 时 `scale` 必须是 `null`，否则
    两个形态同时存在，撞 `script_library.global_skill_form`（恰好一个）语义门。
    `when` 的四个下限一并往返（士气 / 铜钱 / 背包技能数 / 兵的数量）。
    """
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    entity = editor_probe["grant"]
    assert entity["grant"] == {"skill": "hero.guanyu.wusheng"}, (
        f"探针的前置：表单收下的是 grant 形态：{entity}"
    )
    assert entity["scale"] is None, (
        f"grant 形态不许被塞回 scale（global_skill_form 恰好一个）：{entity.get('scale')}"
    )
    status, body = call(
        registry,
        "POST",
        "/api/script-library/global_skills",
        {"expected_revision": body["revision"], "entity": entity},
    )

    assert status == 200, body
    assert body["errors"] == [], (
        f"两形态恰好一个：grant 保存后不许出现 global_skill_form：{body['errors']}"
    )

    status, body = call(registry, "GET", "/api/script-library/global_skills/gs.grant")
    assert status == 200, body
    saved = body["entity"]
    assert saved["grant"] == {"skill": "hero.guanyu.wusheng"}
    assert saved["scale"] is None, "读回仍是 grant（不是被重新塑形成 scale）"
    assert saved["when"] == {
        "flags": [],
        "not_flags": [],
        "morale_min": 3,
        "troop_min": 1,
    }, f"when 的四个下限原样往返：{saved['when']}"

    # 反方向：scale 表单收的仍是 scale，`grant` 落成 null（互斥的另一半）。
    scale_entity = editor_probe["scale"]
    assert scale_entity["scale"] == {
        "hp": [1, 2],
        "draw": [0, 1],
        "slash": [1, 3],
    }, f"scale 形态的三个区间原样收下：{scale_entity['scale']}"
    assert scale_entity["grant"] is None, "scale 保存不许塞进 grant"
    assert scale_entity["when"] is None, "when 没填 = 无条件（null，不是空对象）"


def test_the_event_form_round_trips_its_precondition(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """事件表单的「前置条件」段（M8 票 29）：与边 / 选项共用同一个 ``Requirement`` 编辑器。

    用户 2026-12-01："神秘商人需要有 3 个技能"——事件只能限列表达不了 run 级条件。探针走
    产品的真实路径：铺事件表单 → 读六个控件（回填）→ ``scriptEditorCollect``（未动控件 =
    往返）→ 改 ``skills_min`` 再收集（证明收集口读表单，不是草稿）→ 真 ``serve._Handler``
    落盘 → GET 读回。列范围提示也在这里读：它只显示"后面还剩 N 列"，不改 ``columns``。
    """
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    probe = editor_probe["eventRequires"]
    filled = probe["filled"]
    expected = {
        "flags": "flag.road_known",
        "not_flags": "flag.sealed",
        "morale_min": "1",
        "coins_min": "2",
        "skills_min": "3",
        "troop_min": "1",
    }
    assert filled["fields"] == expected, (
        f"六个控件按 `Requirement` 的字段名回填：实得 {filled['fields']}"
    )
    assert filled["untouched"]["requires"] == {
        "flags": ["flag.road_known"],
        "not_flags": ["flag.sealed"],
        "morale_min": 1,
        "coins_min": 2,
        "skills_min": 3,
        "troop_min": 1,
    }, f"未动控件的收集结果必须原样往返：{filled['untouched'].get('requires')}"
    assert filled["entity"]["requires"]["skills_min"] == 4, (
        "收集口读的是表单上的值（草稿里是 3）："
        f"{filled['entity'].get('requires')}"
    )
    assert filled["entity"]["columns"] == {"min": 0, "max": 1}, (
        "列范围提示只显示、不改数据：columns 原样带回"
    )
    assert "后面还剩 1 列" in filled["hint"], (
        f"列范围提示按 columns.max 现算（本大节 3 列，max=1 ⇒ 还剩 1 列）：{filled['hint']}"
    )

    empty = probe["empty"]
    assert empty["fields"] == {
        "flags": "",
        "not_flags": "",
        "morale_min": "",
        "coins_min": "",
        "skills_min": "",
        "troop_min": "",
    }, f"无条件的事件六个控件都是空：{empty['fields']}"
    assert empty["untouched"]["requires"] is None, (
        f"六个都空 = 无条件（null，不是空对象）：{empty['untouched'].get('requires')}"
    )
    assert empty["entity"]["requires"] is None

    entity = filled["entity"]
    status, body = call(
        registry,
        "POST",
        "/api/script-library/events",
        {"expected_revision": body["revision"], "entity": entity},
    )
    assert status == 200, body
    assert body["errors"] == [], f"带前置条件的事件必须过加载器：{body['errors']}"

    status, body = call(
        registry, "GET", f"/api/script-library/events/{entity['id']}"
    )
    assert status == 200, body
    assert body["entity"]["requires"] == {
        "flags": ["flag.road_known"],
        "not_flags": ["flag.sealed"],
        "morale_min": 1,
        "coins_min": 2,
        "skills_min": 4,
        "troop_min": 1,
    }, f"读回的 requires 与保存时一致：{body['entity'].get('requires')}"


# ---------------------------------------------------------------------------
# I2. 事件选项的奖惩编辑面（M8 票 31；用户 2026-12-01）
# ---------------------------------------------------------------------------
#
# 用户原话：「无法表达某个选项给予什么奖励 / 惩罚」。这一节的 13 条往返都读**真的**
# `script-editor.js`：表单铺奖惩列表 → 产品的 click / change 处理器加一条 / 改种类 / 上移
# 下移 / 删 → `scriptEditorCollect` 收成 `EventEffect` 的 JSON 形状 → 按收集结果重铺表单
# 再收一次（回填往返）。断言只落在「表单上看到什么 / 收出来是什么 / 保存有没有被挡住」上。

_EFFECT_EXPECTED = {
    "coins": {"kind": "coins", "amount": -4},
    "set_flags": {"kind": "set_flags", "flags": ["flag.helped", "flag.boss"]},
    "grant_skill": {"kind": "grant_skill", "skill": EFFECT_SKILL},
    "grant_relic": {"kind": "grant_relic", "relic": EFFECT_RELIC},
    "morale": {"kind": "morale", "delta": -2},
    "morale_max": {"kind": "morale_max", "delta": 1},
    "upgrade_troop": {
        "kind": "upgrade_troop",
        "d_hp_max": 2,
        "d_armor": 1,
        "d_start_hand": -1,
        "skills": [EFFECT_SKILL, EFFECT_SKILL2],
    },
    "open_reach": {"kind": "open_reach", "scope": "random_one", "column": "next"},
    "close_node": {"kind": "close_node", "node": EFFECT_NODE},
    "open_convert": {"kind": "open_convert"},
    "pick_skill": {
        "kind": "pick_skill",
        "count": 6,
        "pool": "pool.grunts",
        "rarity": "rare",
    },
    "start_battle": {"kind": "start_battle", "battle": EFFECT_BATTLE},
    "troop_count": {"kind": "troop_count", "delta": 2},
    "random_tag": {"kind": "random_tag", "mode": "remove", "count": 4},
    "set_bagua_slot": {"kind": "set_bagua_slot", "count": 2},
}
"""15 种效果收集出来的 JSON 形状（期望值来自模型字段，不由收集结果反推）。"""

_EFFECT_TEXT_FIELDS = {
    "coins": {"amount": "-4"},
    "set_flags": {"flags": "flag.helped,flag.boss"},
    "morale": {"delta": "-2"},
    "morale_max": {"delta": "1"},
    # 票 32：`upgrade_troop.skills` 不再是文本输入框（旧逗号分隔输入框已删），改由
    # `_EFFECT_SKILL_ROWS` 读已加列表。
    "upgrade_troop": {
        "d_hp_max": "2",
        "d_armor": "1",
        "d_start_hand": "-1",
    },
    "pick_skill": {"count": "6"},
    "set_bagua_slot": {"count": "2"},
    "troop_count": {"delta": "2"},
    "pick_skill": {"count": "6"},
    "random_tag": {"count": "4"},
}
"""回填时按输入框读的字段（数字 / 逗号分隔的多值）→ 控件里的字面值。"""

_EFFECT_SELECT_FIELDS = {
    "grant_relic": ("relic", EFFECT_RELIC),
    "open_reach": ("scope", "random_one"),
    "close_node": ("node", EFFECT_NODE),
    "start_battle": ("battle", EFFECT_BATTLE),
    "random_tag": ("mode", "remove"),
    "pick_skill": ("pool", "pool.grunts"),
}
"""回填时按下拉框读的字段 → 选中的那个值。"""


def test_the_effect_kind_dropdown_lists_exactly_the_thirteen_kinds(editor_probe: dict) -> None:
    """种类下拉的每一项（值 + 中文名 + 顺序）来自编辑器**同一张**表。

    函数名里的 `thirteen` 是票 31 的历史名（票 34 加了第 14 种 `random_tag`、票 35 补进
    编辑面）：改名会让票 31 的 `## Answer` 引用悬空（`tools/check_acceptance.py`），故名字
    保留、判据改成"与 `EFFECT_LABELS` 逐项相等"（票 35 起 14 项，script-batch-2 票 02 起 15 项）。
    """
    options = editor_probe["eventEffects"]["coins"]["kindOptions"]
    assert [option["value"] for option in options] == list(EFFECT_LABELS), (
        f"下拉列全部效果种类（顺序 = EventEffect 联合）：{options}"
    )
    assert [option["label"] for option in options] == list(EFFECT_LABELS.values()), (
        f"下拉文案是中文名（同一张表，不另抄一份）：{options}"
    )
    assert editor_probe["eventEffects"]["coins"]["before"][0]["add"] == "加一条奖惩", (
        "每个选项的奖惩列表都要有一颗「加一条奖惩」："
        f"{editor_probe['eventEffects']['coins']['before']}"
    )


@pytest.mark.parametrize("kind", list(EFFECT_LABELS))
def test_every_event_effect_kind_round_trips_through_the_form(
    kind: str, editor_probe: dict
) -> None:
    """每种效果各一条「加入 → 收集 → 回填」往返（每种的字段都真的被读出来）。"""
    case = editor_probe["eventEffects"][kind]
    expected = _EFFECT_EXPECTED[kind]

    edited = case["edited"][0]["effects"]
    assert len(edited) == 1 and edited[0]["kind"] == kind, (
        f"「加一条奖惩」+ 选种类之后表单上是这一条：{edited}"
    )
    assert case["collected"]["options"][0]["effects"] == [expected], (
        f"{kind} 收集出的 JSON 形状与 EventEffect 逐字段一致："
        f"{case['collected']['options'][0]['effects']}"
    )
    assert case["errors"] == [], f"{kind} 的合法形状不许判红：{case['errors']}"

    refilled = case["refilled"][0]["effects"][0]
    assert refilled["kind"] == kind, f"{kind} 回填的种类：{refilled}"
    for field, value in _EFFECT_TEXT_FIELDS.get(kind, {}).items():
        assert refilled["fields"].get(field) == value, (
            f"{kind}.{field} 回填到输入框：{refilled['fields']}"
        )
    if kind in _EFFECT_SELECT_FIELDS:
        field, value = _EFFECT_SELECT_FIELDS[kind]
        assert refilled["selects"][field]["value"] == value, (
            f"{kind}.{field} 回填到下拉框：{refilled['selects'][field]}"
        )
    if kind in ("open_convert", "pick_skill"):
        assert refilled["hint"], f"{kind} 是无参效果：一行说明必须写出来：{refilled}"
    if kind == "grant_skill":
        assert refilled["skill"] == EFFECT_SKILL, f"技能选择器的当前值：{refilled}"
        assert EFFECT_SKILL_NAME in refilled["skillLabel"], (
            f"技能按中文名显示：{refilled['skillLabel']}"
        )
        assert EFFECT_SKILL_OWNER in refilled["skillLabel"], (
            f"技能按拥有者显示：{refilled['skillLabel']}"
        )
    if kind == "upgrade_troop":
        # 票 32：多选技能列表回填 = 两条 id，按中文名显示，且旧逗号输入框不再出现。
        assert [row["id"] for row in refilled["skillRows"]] == [
            EFFECT_SKILL,
            EFFECT_SKILL2,
        ], f"回填的已追加技能：{refilled['skillRows']}"
        assert EFFECT_SKILL_NAME in refilled["skillRows"][0]["label"], (
            f"已有 id 回填显示中文名：{refilled['skillRows'][0]}"
        )
        assert "skills" not in refilled["fields"], (
            "逗号分隔的技能 id 输入框必须删掉（收集走下面的列表行）："
            f"{refilled['fields']}"
        )

    assert case["again"] == case["collected"], (
        f"{kind} 回填后再收集必须与原值相同：{case['again']} vs {case['collected']}"
    )

    if kind == "grant_relic":
        names = [option["label"] for option in refilled["selects"]["relic"]["options"]]
        assert names == [row["name"] for row in _probe_relics()], (
            f"遗物下拉按显示名列 6 条：{names}"
        )
    if kind == "close_node":
        values = [option["value"] for option in edited[0]["selects"]["node"]["options"]]
        assert values == [EFFECT_NODE], (
            f"close_node 只列本大节、列号更大的节点（事件 columns.max = 1 ⇒ 只剩 col 2）："
            f"{values}"
        )
    if kind == "start_battle":
        values = [option["value"] for option in edited[0]["selects"]["battle"]["options"]]
        expected_battles = [
            room["id"] for room in dump(library())["rooms"] if room["kind"] == "battle"
        ]
        assert values == expected_battles, (
            f"start_battle 只列 kind == battle 的房间：{values} vs {expected_battles}"
        )
        # 票 33：文案点名"进入战斗（选战斗房）"，提示补一句「只列战斗房」。
        assert "进入战斗" in EFFECT_LABELS["start_battle"], EFFECT_LABELS["start_battle"]
        assert "只列" in (refilled["hint"] or "") and "battle" in (refilled["hint"] or ""), (
            f"提示要写清下拉只列战斗房：{refilled['hint']}"
        )


def test_the_pick_skill_count_round_trips_and_red_lines_out_of_range(
    editor_probe: dict,
) -> None:
    """票 33 验收：`pick_skill.count`（「X 选一」的 X）往返 + 0 / 11 / 非数字判红。

    - 非缺省值 6 走「加入 → 填 X → 收集 → 回填」的**真实路径**，收集出的就是
      ``{"kind": "pick_skill", "count": 6}``；
    - 三档坏输入都在**收集口**写出可读红字（行内也红），保存一条请求都不发——与
      ``troop_count`` 越界同一条口径（不静默夹到 1..10）。
    """
    case = editor_probe["eventEffects"]["pick_skill"]
    assert case["edited"][0]["effects"][0]["fields"]["count"] == "6", (
        f"前置：表单上填的 X = 6：{case['edited']}"
    )
    assert case["collected"]["options"][0]["effects"] == [
        {
            "kind": "pick_skill",
            "count": 6,
            "pool": "pool.grunts",
            "rarity": "rare",
        }
    ], f"收集出的 JSON 形状：{case['collected']['options'][0]['effects']}"
    assert case["refilled"][0]["effects"][0]["fields"]["count"] == "6"
    selects = case["refilled"][0]["effects"][0]["selects"]
    assert selects["pool"]["value"] == "pool.grunts", (
        f"具名技能池回填到下拉框：{selects}"
    )
    assert selects["rarity"]["value"] == "rare", f"稀有度回填到下拉框：{selects}"
    assert case["errors"] == [], f"合法值不许判红：{case['errors']}"

    for name, raw in (
        ("pick_count_zero", "0"),
        ("pick_count_eleven", "11"),
        ("pick_count_not_a_number", "abc"),
    ):
        bad = editor_probe["eventEffects"][name]
        message = "；".join(bad["errors"])
        assert bad["errors"], f"X = {raw} 必须在收集口判红"
        assert "1 ~ 10" in message, f"错误要写清值域（实得 {raw}）：{bad['errors']}"
        assert bad["collected"]["options"][0]["effects"][0]["kind"] == "pick_skill", (
            f"坏值不静默丢掉这条效果：{bad['collected']['options'][0]['effects']}"
        )
        assert bad["collectedRows"][0]["effects"][0]["error"], (
            f"行内也要判红：{bad['collectedRows'][0]['effects'][0]}"
        )
        assert bad["save"]["calls"] == 0, f"判红之后保存不许发请求：{bad['save']}"
        assert bad["save"]["returned"] is None


def test_the_grant_relic_form_switches_between_specific_and_random(
    editor_probe: dict,
) -> None:
    """票 33 验收：授予遗物的「指定 / 随机」两形态往返，切换时清掉另一份。

    形态**不是**独立字段（与 ``global_skills`` 的两形态同一写法）：判别只看 ``relic`` 有没有
    值。切到随机 ⇒ 收集出 ``relic: null``、那一件的下拉消失、随机说明写出来；切回指定 ⇒
    ``relic`` 回到具体 id（与新建 ``grant_relic`` 同一份缺省：下拉第一件）。
    """
    random_case = editor_probe["eventEffects"]["grant_relic_random"]
    edited = random_case["edited"][0]["effects"][0]
    assert edited["selects"]["form"]["value"] == "random", (
        f"切形态之后表单上是随机：{edited['selects']}"
    )
    assert "relic" not in edited["selects"], (
        f"随机形态不再列那一件的下拉（另一份已清掉）：{edited['selects']}"
    )
    assert "随机" in (edited["hint"] or ""), (
        f"随机形态要写清怎么抽：{edited['hint']}"
    )
    assert random_case["collected"]["options"][0]["effects"] == [
        {"kind": "grant_relic", "relic": None}
    ], f"随机 = relic 写成 null：{random_case['collected']['options'][0]['effects']}"
    assert random_case["errors"] == [], f"随机形态是合法数据：{random_case['errors']}"
    assert random_case["refilled"][0]["effects"][0]["selects"]["form"]["value"] == "random", (
        f"回填仍是随机形态：{random_case['refilled']}"
    )
    assert random_case["again"] == random_case["collected"], "回填后再收集必须与原值相同"

    back = editor_probe["eventEffects"]["grant_relic_back_to_specific"]
    relic_ids = [row["id"] for row in _probe_relics()]
    assert back["collected"]["options"][0]["effects"] == [
        {"kind": "grant_relic", "relic": relic_ids[0]}
    ], f"切回指定 = 与新建 grant_relic 同一份缺省：{back['collected']['options'][0]['effects']}"
    refilled = back["refilled"][0]["effects"][0]
    assert refilled["selects"]["form"]["value"] == "specific"
    assert refilled["selects"]["relic"]["value"] == relic_ids[0], (
        f"指定的那一件回到下拉里：{refilled['selects']}"
    )


def test_upgrade_troop_skills_are_picked_by_chinese_name_and_collected_as_ids(
    editor_probe: dict,
) -> None:
    """验收（票 32，第 2 条）：`upgrade_troop.skills` 按**中文名**检索加入，收集出 id 数组。

    走产品的真实路径（检索框 input → 点结果按钮 → `scriptEditorCollect`），且那条效果
    行里**没有**任何承载 `skills` 的文本输入框——旧的「逗号分隔技能 id」输入已删。
    """
    case = editor_probe["eventEffects"]["upgrade_troop"]
    row = case["refilled"][0]["effects"][0]

    assert [row["id"] for row in row["skillRows"]] == [EFFECT_SKILL, EFFECT_SKILL2], (
        f"两次「中文名检索 → 点结果」之后列表里是这两个技能：{row['skillRows']}"
    )
    # 中文名 / 拥有者都印在行里（与技能池同一份 `scriptEditorSkillLabel`）。
    assert EFFECT_SKILL_NAME in row["skillRows"][0]["label"]
    assert EFFECT_SKILL_OWNER in row["skillRows"][0]["label"]
    assert EFFECT_SKILL2_NAME in row["skillRows"][1]["label"]
    assert EFFECT_SKILL2_OWNER in row["skillRows"][1]["label"]

    assert case["collected"]["options"][0]["effects"][0]["skills"] == [
        EFFECT_SKILL,
        EFFECT_SKILL2,
    ], f"收集口写回的是 id 数组：{case['collected']['options'][0]['effects'][0]}"
    assert "skills" not in row["fields"], (
        f"旧的逗号分隔技能 id 输入框不再是 `skills` 字段的控件：{row['fields']}"
    )
    assert case["errors"] == [], f"合法形状不许判红：{case['errors']}"


def test_prefilled_upgrade_troop_skills_show_chinese_names_and_repeats(
    editor_probe: dict,
) -> None:
    """验收（票 32，第 2 条）：已有 id 回填显示中文名；重复 id 按条数各占一行、行尾删只删一条。"""
    case = editor_probe["eventEffects"]["upgrade_troop_skills"]
    before = case["before"][0]["effects"][0]

    assert [row["id"] for row in before["skillRows"]] == [EFFECT_SKILL, EFFECT_SKILL], (
        f"草稿里同一 id 两条 ⇒ 列表两行（不静默去重）：{before['skillRows']}"
    )
    assert all(EFFECT_SKILL_NAME in row["label"] for row in before["skillRows"]), (
        f"已有 id 回填显示中文名：{before['skillRows']}"
    )
    assert [row["count"] for row in before["skillRows"]] == ["×2", "×2"], (
        f"重复条数按技能池同一套写法标在行尾：{before['skillRows']}"
    )

    edited = case["edited"][0]["effects"][0]
    assert [row["id"] for row in edited["skillRows"]] == [EFFECT_SKILL, EFFECT_SKILL2], (
        f"删掉第一条重复项、再按拥有者加一条别的技能：{edited['skillRows']}"
    )
    assert [row["count"] for row in edited["skillRows"]] == ["", ""], (
        f"只剩一条时不再标条数：{edited['skillRows']}"
    )
    assert case["collected"]["options"][0]["effects"][0]["skills"] == [
        EFFECT_SKILL,
        EFFECT_SKILL2,
    ], f"收集口写回 id 数组（行序 = 数组序）：{case['collected']['options'][0]['effects']}"
    assert case["errors"] == [], f"合法形状不许判红：{case['errors']}"


def test_upgrade_troop_labels_say_the_hp_cap_syncs_the_starting_hp_and_search_by_name(
    editor_probe: dict,
) -> None:
    """票 32 要做什么第 3 条：两个字段的标签写明「初始体力同步」/「追加技能（中文名检索）」。"""
    labels = editor_probe["eventEffects"]["upgrade_troop"]["refilled"][0]["effects"][0]["labels"]

    assert "初始体力同步" in labels["d_hp_max"], (
        f"体力上限增量要写明初始体力同步：{labels.get('d_hp_max')}"
    )
    assert "追加技能" in labels["skills"] and "中文名检索" in labels["skills"], (
        f"技能字段的标签：{labels.get('skills')}"
    )
    assert "逗号分隔" not in labels["skills"], (
        f"旧的逗号分隔写法不再出现在标签里：{labels.get('skills')}"
    )


def test_effects_can_be_removed_and_reordered_and_the_ui_order_is_the_json_order(
    editor_probe: dict,
) -> None:
    """删一条 / 上移 / 下移：界面上的次序就是写进 JSON 的次序（顺序 = 执行顺序）。"""
    case = editor_probe["eventEffects"]["reorder"]
    expected = [
        {"kind": "coins", "amount": 1},
        {"kind": "troop_count", "delta": 3},
        {"kind": "open_convert"},
    ]
    kinds = [row["kind"] for row in case["edited"][0]["effects"]]
    assert kinds == ["coins", "troop_count", "open_convert"], (
        f"删掉士气那条、补一条兵数量、再上移下移之后的界面次序：{kinds}"
    )
    assert case["collected"]["options"][0]["effects"] == expected, (
        f"收集出的顺序必须与界面一致：{case['collected']['options'][0]['effects']}"
    )
    assert [row["kind"] for row in case["refilled"][0]["effects"]] == kinds, (
        f"回填后的次序也一致：{case['refilled']}"
    )
    assert case["again"] == case["collected"]


def test_switching_an_effect_kind_clears_the_old_fields(editor_probe: dict) -> None:
    """换种类 = 换一份形状：旧的 `amount` 不许跟过来（模型 `extra="forbid"`）。"""
    case = editor_probe["eventEffects"]["switch_kind"]
    effect = case["collected"]["options"][0]["effects"][0]
    assert effect == {"kind": "morale", "delta": 0}, (
        f"从铜钱切到士气：旧字段一律清掉、新种类落缺省值：{effect}"
    )


def test_an_unknown_effect_kind_is_visible_and_blocks_the_save(editor_probe: dict) -> None:
    """14 种之外的 `kind` 不许被静默丢弃：表单上显示、收集口点名第几条、保存前判红。"""
    case = editor_probe["eventEffects"]["unknown"]
    row = case["edited"][0]["effects"][0]
    assert row["kind"] == "evil", f"未知种类照原样显示（不回落成第一项）：{row}"
    assert "未知种类" in row["error"], f"表单上要有一句可读的红字：{row['error']}"

    assert case["collected"]["options"][0]["effects"] == [{"kind": "evil", "amount": 7}], (
        f"未知种类**原样保留**（不静默丢字段 / 丢条目）：{case['collected']['options'][0]}"
    )
    message = "；".join(case["errors"])
    assert "evil" in message and "第 1 条" in message, (
        f"收集口的错误要点名是哪一条：{case['errors']}"
    )
    assert case["save"]["calls"] == 0, f"判红之后一条请求都不发：{case['save']}"
    assert case["save"]["returned"] is None, case["save"]
    assert "evil" in case["save"]["error"], (
        f"保存被挡住时要显示同一条可读原因：{case['save']['error']}"
    )


@pytest.mark.parametrize(
    "name,delta", (("troop_zero", 0), ("troop_out_of_range", 4))
)
def test_troop_count_zero_or_out_of_range_is_red_at_collect_time(
    name: str, delta: int, editor_probe: dict
) -> None:
    """`troop_count` 的 `0` / `|delta| > 3` 在**表单收集**时判红（不静默截断、不发请求）。"""
    case = editor_probe["eventEffects"][name]
    assert case["edited"][0]["effects"][0]["fields"]["delta"] == str(delta), (
        f"前置：表单上填的是 {delta}"
    )
    message = "；".join(case["errors"])
    assert "兵数量" in message, f"错误要说明是哪一种效果：{case['errors']}"
    assert "非零" in message, f"0 是非法的：{case['errors']}"
    assert "3" in message, f"上界要写在错误里：{case['errors']}"
    assert case["collectedRows"][0]["effects"][0]["error"], (
        f"行内也要判红：{case['collectedRows'][0]['effects'][0]}"
    )
    assert case["save"]["calls"] == 0, f"判红之后保存不许发请求：{case['save']}"
    assert case["save"]["returned"] is None


def test_close_node_without_a_bigger_column_offers_an_empty_selector_with_the_reason(
    editor_probe: dict,
) -> None:
    """选不到「本大节、列号更大」的节点 ⇒ 下拉为空，并写清为什么（不编一个目标）。"""
    case = editor_probe["eventEffects"]["close_node_empty"]
    row = case["refilled"][0]["effects"][0]
    node = row["selects"]["node"]
    assert node["options"] == [], f"没有合法目标就不许编选项：{node}"
    assert node["value"] == "", f"选择器给空：{node}"
    assert row["hint"] and "列号更大" in row["hint"], (
        f"空状态要给一句可读原因：{row['hint']}"
    )
    assert case["collected"]["options"][0]["effects"] == [{"kind": "close_node", "node": ""}], (
        f"选择器的空值原样收下（保存由加载器判红）：{case['collected']['options'][0]}"
    )


def test_an_event_with_awards_saves_and_reads_back_through_the_real_endpoint(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """收出来的 15 种效果真的能过加载器并原样读回（不是只在探针 JSON 里长得像）。

    进料 = 探针里每种效果回填后的收集结果（各一条），拼成一条事件的 13 个选项；保存到用户库
    再 GET 读回。读取方是**真的** `serve._Handler`（加载器同一份语义门），所以字段拼错、多写
    一个未选中的键（`extra="forbid"`）或引用了不存在的技能 / 遗物 / 房间都会在这一步判红。
    """
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    effects = [
        editor_probe["eventEffects"][kind]["collected"]["options"][0]["effects"][0]
        for kind in EFFECT_LABELS
    ]
    entity = {
        "id": "ev.awards",
        "name": "奖惩齐备",
        "text": "十三个选项，每种后果一条。",
        "options": [
            {"text": f"选项 {index}", "effects": [effect]}
            for index, effect in enumerate(effects)
        ],
    }
    status, body = call(
        registry,
        "POST",
        "/api/script-library/events",
        {"expected_revision": body["revision"], "entity": entity},
    )
    assert status == 200, body
    assert body["errors"] == [], f"14 种效果都要过加载器：{body['errors']}"

    status, body = call(registry, "GET", "/api/script-library/events/ev.awards")
    assert status == 200, body
    assert [option["effects"] for option in body["entity"]["options"]] == [
        [effect] for effect in effects
    ], f"读回的效果与收集结果逐字段一致：{body['entity']['options']}"


def test_the_script_global_skills_picker_round_trips_the_library_table(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """spec §9「编辑器提供勾选（从剧本库的 `global_skills` 表里选）」的载荷往返。

    勾选面的来源是**剧本库的 `global_skills` 表**（不是第二次读 `/api/skill-catalog`）：
    库里有两条（`gs.enemy` / `gs.ally`），两条都勾上 ⇒ `Script.global_skills` 两条引用，
    顺序与表序一致；保存后读回同形。
    """
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    expected = [
        {"skill": "gs.enemy", "scale": None},
        {"skill": "gs.ally", "scale": None},
    ]
    entity = editor_probe["script"]
    assert entity["global_skills"] == expected, (
        f"勾选面收的是库表的行（顺序 = 表序）：{entity['global_skills']}"
    )
    status, body = call(
        registry,
        "POST",
        "/api/script-library/scripts",
        {"expected_revision": body["revision"], "entity": entity},
    )

    assert status == 200, body
    assert body["errors"] == [], body["errors"]
    assert body["entity"]["global_skills"] == expected

    status, body = call(registry, "GET", "/api/script-library/scripts/picker")
    assert status == 200, body
    assert body["entity"]["global_skills"] == expected, "读回的剧本级勾选与保存时一致"


def test_switching_an_event_room_between_a_single_event_and_a_pool_saves_one_payload(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """事件房的载荷切换（M8 票 19）：``event`` 与 ``event_pool`` 保存时**恰好一个**。

    用户报的是"剧情事件没法挂到固定节点上"：表单必须能选**单个事件**。两形态互斥与
    `global_skills` 的 scale / grant 同一写法——切形态收集时把另一份载荷置 `null`，否则
    两个都写，加载器撞 `script_library.event_room_payload`。

    探针每步都走产品的真实路径：改载荷下拉 → `scriptEditorCollect`（change 处理器那一下）→
    按产品重铺表单 → 选引用 → 再收集（保存那一下）；收集出来的实体再走真端点落盘读回。
    """
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    probe = editor_probe["eventPayloads"]["swap"]
    initial = probe["forms"][0]
    assert initial["payload"] == "event_pool", f"池房的表单初始态是池形态：{initial}"
    assert initial["pool"] == "ep.one", f"当前池原样选中：{initial}"
    assert initial["event"] is None, "池形态下不渲染单个事件选择器"

    single_form = probe["forms"][1]
    single = probe["steps"][0]["entity"]
    assert single_form["payload"] == "event", f"切到单个事件后表单是事件形态：{single_form}"
    labels = {option["value"]: option["label"] for option in single_form["eventOptions"]}
    assert labels.get("ev.ambush") == "道旁伏兵（ev.ambush）", (
        f"事件选择器按中文名 + id 列出：{labels}"
    )
    assert single["event"] == "ev.ambush", f"保存那一下收的是单个事件：{single}"
    assert single["event_pool"] is None, f"切到单个事件时另一份载荷置 null：{single}"

    pooled_form = probe["forms"][2]
    pooled = probe["steps"][1]["entity"]
    assert pooled_form["payload"] == "event_pool", f"切回池后表单是池形态：{pooled_form}"
    assert pooled["event"] is None, f"切回池时 event 置 null：{pooled}"
    assert pooled["event_pool"] == "ep.village", f"池房收的是新选的池：{pooled}"

    status, body = call(
        registry,
        "PUT",
        "/api/script-library/rooms/room.event",
        {"expected_revision": body["revision"], "entity": single},
    )
    assert status == 200, body
    assert body["errors"] == [], f"单个事件的事件房必须过加载器：{body['errors']}"
    assert (body["entity"]["event"], body["entity"]["event_pool"]) == ("ev.ambush", None)

    status, body = call(registry, "GET", "/api/script-library/rooms/room.event")
    assert status == 200, body
    assert (body["entity"]["event"], body["entity"]["event_pool"]) == ("ev.ambush", None), (
        f"读回的仍是单个事件：{body['entity']}"
    )

    status, body = call(
        registry,
        "PUT",
        "/api/script-library/rooms/room.event",
        {"expected_revision": body["revision"], "entity": pooled},
    )
    assert status == 200, body
    assert body["errors"] == [], f"切回池后也必须过加载器：{body['errors']}"

    status, body = call(registry, "GET", "/api/script-library/rooms/room.event")
    assert status == 200, body
    assert (body["entity"]["event"], body["entity"]["event_pool"]) == (None, "ep.village"), (
        f"读回的是池形态、单事件为 null：{body['entity']}"
    )


def test_the_validation_panel_carries_the_board_warning_without_blocking_the_save(
    registry, runs_dir: Path
) -> None:
    """校验面板的**警告级**载荷：提醒带 `loc` 与一句原因，且**不判红、不挡保存**。

    票 25 删掉"第一列问号房非事件源"那条规则之后，剩下的提醒级判据是
    `sgs.script.board.single_target_warnings()`（出边目标唯一，spec §3）。它们住在回包的
    `advisories` 栏（与 `errors` 分开：`warnings` 已是 D30 的引用点悬空），GET / 写入 / 校验
    三条回包都带。同时反证：第一列的非事件源不再产提醒。
    """
    value = library()
    status, body = put_library(registry, value, revision_of(registry))
    assert status == 200, body

    changed = dump(value)
    node = changed["scripts"][0]["layers"][0]["nodes"][0]
    assert node["id"] == "entry", "前置：第 1 个节点在 col 0"
    node["room"] = "room.unknown.battle"  # 第一列问号房 + 非事件源 ⇒ 引擎过滤，不是提醒
    status, body = put_library(registry, changed, body["revision"])

    assert status == 200, ("提醒不挡保存", body)
    assert body["errors"] == [], "提醒不是红：errors 必须为空"
    assert library_path(runs_dir).exists(), "带提醒的库照常落盘"

    advisories = body["advisories"]
    rule_ids = [entry["rule_id"] for entry in advisories]
    assert "script_library.first_column_question_not_events" not in rule_ids, (
        f"第一列非事件源不再是提醒（引擎过滤取代它）：{rule_ids}"
    )
    assert "script_board.single_target_out_edge" in rule_ids, rule_ids

    singles = [
        entry
        for entry in advisories
        if entry["rule_id"] == "script_board.single_target_out_edge"
    ]
    assert {entry["loc"] for entry in singles} == {
        "/scripts/0/layers/0/nodes/1",
        "/scripts/0/layers/0/nodes/2",
        "/scripts/0/layers/0/nodes/3",
    }, singles
    assert all("唯一目标" in entry["got"] for entry in singles), "原因要点名那唯一的目标"

    status, loaded = get_library(registry)
    assert status == 200, loaded
    assert loaded["advisories"] == advisories, "读库回包与写入回包是同一份提醒"

    status, panel = call(
        registry, "POST", "/api/script-library/validate", {"library": changed}
    )
    assert status == 200, panel
    assert panel["ok"] is True, "提醒不是红：ok 只由 errors 决定"
    assert panel["advisories"] == advisories, "校验回包也带同一份提醒"


def test_the_validation_pane_renders_the_warnings_without_marking_them_red(
    editor_probe: dict,
) -> None:
    """服务端下发的 `advisories` 要真的画在**另一块**里（不判红、带 `loc` + 一句原因）。

    这是票面第 3 条的读取方：只把提醒塞进回包而前端不画，等于警告级判据仍然零产品调用点。
    面板的判据只有一条：`errors` 进 `#script-editor-errors`（`.script-editor-error`），
    `advisories` 进 `#script-editor-warnings`（`.script-editor-warning`）——两块的条目同形，
    提醒条目的文案里带 `loc`、`rule_id` 与那句原因。
    """
    rendered = editor_probe["validation"]
    assert [row["loc"] for row in rendered["errors"]] == [
        "/scripts/0/layers/0/nodes/0/room"
    ], "错误块只放 errors"
    assert all("script-editor-error" in row["className"] for row in rendered["errors"])

    warnings = rendered["warnings"]
    assert [row["loc"] for row in warnings] == [
        "/scripts/0/layers/0/nodes/0",
        "/scripts/0/layers/0/nodes/1",
    ], "提醒块只放 advisories（顺序原样）"
    assert all("script-editor-warning" in row["className"] for row in warnings), (
        f"提醒不是红字类：{warnings}"
    )
    assert all("script-editor-error" not in row["className"] for row in warnings)
    assert warnings[0]["text"].startswith("/scripts/0/layers/0/nodes/0 · "), warnings[0]["text"]
    assert "示例提醒" in warnings[0]["text"], "每条提醒都要带一句原因"
    assert "唯一目标 exit" in warnings[1]["text"]


# ---------------------------------------------------------------------------
# J. 问号池收口（M8 票 17，2026-12-01 用户实机验收）：三源条目 / 默认池的表 / 默认草稿
# ---------------------------------------------------------------------------
#
# 这一节的四条断言都读**真的** `script-editor.js` 的产出（node + DOM 垫片，见 §I）：
# 表单按草稿铺出来、`scriptEditorCollect` 收回去，再由**真的** `serve._Handler` 落盘读回。


def pool_refs(entries: list[dict]) -> list[dict]:
    """条目 → `{source, weight, 该源自己的引用}`（服务端回包把模型**全部**字段都 dump 出来：
    `room: null` / `battle_rooms: []` 也在，故读回时只比该源的那一个键）。"""
    refs = []
    for entry in entries:
        source = entry["source"]
        key = "battle_rooms" if source == "battle_pool" else source
        refs.append({"source": source, "weight": entry["weight"], key: entry[key]})
    return refs


def test_the_new_event_pool_drafts_the_first_event_not_the_first_pool(editor_probe: dict) -> None:
    """新建事件池的 `events` 取第一个**事件** id，不是第一个事件池 id（用户实机 bug）。

    旧缺省值用 `firstEventPool`（事件池表的首条）当第一条 `events` 条目 ⇒ 新池一建出来就带
    `ep.village`，引用选择器不认识它、静默回落成第一个事件（村庄），"添加事件"继续推
    `ev.village` ⇒ 一保存就是 `script_library.unknown_event`（`/event_pools/N/events/0`）。
    """
    draft = editor_probe["defaults"]["event_pools"]
    assert draft["events"] == ["ev.village"], (
        f"缺省的一条 events 必须是第一个**事件**（ev.village）：实得 {draft['events']}"
    )
    assert all(not str(event).startswith("ep.") for event in draft["events"]), (
        f"事件池 id（ep.*）不是事件 id，不许出现在 events 里：{draft['events']}"
    )

    # 缺省草稿原样过一遍「铺表单 → 收集」：保存不改写它。
    saved = editor_probe["event_pool_default"]
    assert saved["events"] == ["ev.village"], (
        f"新建事件池的表单 → 收集口不许把 events 改掉：{saved['events']}"
    )


def test_an_unknown_reference_row_and_its_invalid_label_stay_visible(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """引用不在表里 ⇒ 多一条「（无效：…）」选项并保持选中；改动后收集口必须落新值。

    用户实机的那份库里 `/event_pools/N/events/0` 是 `ep.village`（事件池 id 塞进了事件行）。
    旧界面的引用选择器"值不在选项里就回落第一项"，于是那一行**显示**成村庄：作者看不见坏
    引用，还以为每次保存都"重置成村庄"。判据三条：① 值不被静默改写（显示真值 + 一条
    `（无效：…）` 选项）；② 作者选一个有效事件后，收集口收的是**界面上选的那一条**；
    ③ 判红仍归加载器（`script_library.unknown_event`），前端不改写、也不替它兜底。
    """
    broken = editor_probe["eventPools"]["unknown_ref"]
    rows = broken["rows"]
    assert [row["ref"] for row in rows] == ["ep.village", "ev.ambush"], (
        f"坏池的两行原样铺出来（行身份 = 草稿里的 id）：{rows}"
    )

    first = rows[0]
    assert first["value"] == "ep.village", (
        f"错域 id 不许被静默回落成第一个事件：下拉实得 {first['value']}"
    )
    labels = [option["label"] for option in first["options"]]
    assert "（无效：ep.village）" in labels, (
        f"当前值不在表里 ⇒ 补一条「（无效：<id>）」选项并保持选中：{labels}"
    )
    assert any(option["value"] == "ev.ambush" for option in first["options"]), (
        f"「无效」行要能改掉（其它选项仍是事件表）：{labels}"
    )

    # ② 收集口读界面上的选择器：没动就是原值（不改写），动了就是新值（可改）。
    assert broken["before"]["events"] == ["ep.village", "ev.ambush"], (
        f"收集口不许把坏引用改成第一个事件：{broken['before']['events']}"
    )
    assert broken["entity"]["events"] == ["ev.village", "ev.ambush"], (
        f"作者选回有效事件后，收集口必须收下这一条：{broken['entity']['events']}"
    )

    # ③ 加载器照旧判红：坏引用照常保存（D30 允许存坏库），错误指到那一格。
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, body = call(
        registry,
        "POST",
        "/api/script-library/event_pools",
        {
            "expected_revision": body["revision"],
            "entity": {"id": "ep.broken", "name": "坏事件池", "events": ["ep.village"]},
        },
    )
    assert status == 200, body
    broken_errors = [
        error
        for error in body["errors"]
        if error["rule_id"] == "script_library.unknown_event"
        and error["loc"].endswith("/events/0")
    ]
    assert broken_errors, f"错域的事件引用必须由加载器判红：{body['errors']}"
    assert broken_errors[0]["got"] == "ep.village", broken_errors[0]

    status, body = call(
        registry,
        "PUT",
        "/api/script-library/event_pools/ep.broken",
        {
            "expected_revision": body["revision"],
            "entity": editor_probe["eventPools"]["unknown_ref"]["entity"] | {"id": "ep.broken"},
        },
    )
    assert status == 200, body
    assert body["errors"] == [], f"改成有效引用后校验必须干净：{body['errors']}"
    assert body["entity"]["events"] == ["ev.village", "ev.ambush"]


def test_the_room_question_pool_edits_all_three_sources(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """问号房的池 = 三源条目（spec §2）：事件池 / 战斗房 / 商店房各一条，存得下也读得回。

    每一行 = 源选择器 + **该源自己的**取值选择器 + 权重；收集口只写该源的键
    （`{source, weight, event_pool?}` / `{…, battle_rooms?}` / `{…, room?}`），不是把三个
    引用字段都塞进去（模型 `extra="forbid"`，多写一个未选中的键也是错形状）。
    事件源是「仙人指路 / 大雾迷途」这类事件进问号房的**唯一**通道——旧界面每行只有房间
    选择器，事件池在问号房里根本写不出来。
    """
    case = editor_probe["pools"]["room_three_sources"]
    entity = case["entity"]
    expected = [
        {"source": "event_pool", "weight": 70, "event_pool": "ep.one"},
        {"source": "battle_pool", "weight": 20, "battle_rooms": ["room.draw"]},
        {"source": "room", "weight": 10, "room": "room.shop"},
    ]
    assert entity["kind"] == "unknown", entity["kind"]
    assert entity["pool"] == expected, (
        f"三源条目只写自己那一源的键（source + weight + 该源引用）：{entity['pool']}"
    )

    rows = case["rows"]
    assert [row["source"] for row in rows] == ["event_pool", "battle_pool", "room"], rows
    assert [row["value"] for row in rows] == ["ep.one", "room.draw", "room.shop"], (
        f"每行的取值选择器 = 该源的那张表，默认选中草稿里的引用：{rows}"
    )
    assert [option["value"] for option in rows[0]["options"]] == ["ep.one", "ep.village"], (
        f"事件源列 `event_pools` 表：{rows[0]['options']}"
    )
    battle_values = [option["value"] for option in rows[1]["options"]]
    assert battle_values == ["room.draw", "room.ally_buff", "room.scale_override"], (
        f"战斗源只列 `kind == battle` 的房间：{battle_values}"
    )
    room_values = [option["value"] for option in rows[2]["options"]]
    assert "room.shop" in room_values and "room.story" in room_values, (
        f"房间源列非问号房（v1 的 `{room: …}` 条目也走这一档）：{room_values}"
    )
    assert not [value for value in room_values if value.startswith("room.unknown")], (
        f"问号池不许递归抽到问号房：{room_values}"
    )

    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, body = call(
        registry,
        "POST",
        "/api/script-library/rooms",
        {"expected_revision": body["revision"], "entity": entity},
    )
    assert status == 200, body
    assert body["errors"] == [], f"三源条目必须过加载器：{body['errors']}"
    assert pool_refs(body["entity"]["pool"]) == expected

    status, body = call(registry, "GET", "/api/script-library/rooms/room.mixed")
    assert status == 200, body
    assert pool_refs(body["entity"]["pool"]) == expected, (
        "读回的也是同一份三源条目（源 / 权重 / 该源引用不变形）"
    )


def test_a_v1_room_pool_entry_reads_back_as_the_room_source(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """v1 的 `{room, weight}`（没有 `source`）读回不丢：视为 `room` 源，引用与权重原样。

    内置库 / 旧用户库的池子都是这个形状；编辑器不许在保存时把房间条目丢掉或换成别的房间。
    """
    case = editor_probe["pools"]["room_v1"]
    rows = case["rows"]
    assert [row["source"] for row in rows] == ["room", "room"], (
        f"缺 `source` ⇒ 视为 `room`（不要把它当坏数据）：{rows}"
    )
    assert [row["value"] for row in rows] == ["room.shop", "room.event"]
    assert [row["weight"] for row in rows] == ["2", "3"]

    expected = [
        {"source": "room", "weight": 2, "room": "room.shop"},
        {"source": "room", "weight": 3, "room": "room.event"},
    ]
    assert case["before"]["pool"] == expected, (
        f"v1 条目读回：引用与权重一个不丢（补上缺省的 source = room）：{case['before']['pool']}"
    )

    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, body = call(
        registry,
        "POST",
        "/api/script-library/rooms",
        {"expected_revision": body["revision"], "entity": case["entity"]},
    )
    assert status == 200, body
    assert body["errors"] == [], body["errors"]
    assert pool_refs(body["entity"]["pool"]) == expected


def test_an_unknown_room_in_a_question_pool_is_visible_and_editable(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """房间源指向已不存在的房间 ⇒ 那一行显示「（无效：room.gone）」并可改成表里的房间。

    与事件池那一行同一条判据（票 17 第 2 条）：显示真值、保持选中、收集口不改写；判红仍由
    加载器给（`script_library.unknown_room`，`loc` 指到 `/pool/<i>/room`）。
    """
    case = editor_probe["pools"]["room_invalid"]
    row = case["rows"][0]
    assert row["source"] == "room", row
    assert row["value"] == "room.gone", (
        f"不在表里的房间不许被静默回落成第一个房间：{row['value']}"
    )
    labels = [option["label"] for option in row["options"]]
    assert "（无效：room.gone）" in labels, labels
    assert case["before"]["pool"][0]["room"] == "room.gone", (
        f"收集口不许改写坏引用：{case['before']['pool']}"
    )
    assert case["entity"]["pool"][0]["room"] == "room.shop", (
        f"改成表里的房间后收集口必须收下：{case['entity']['pool']}"
    )

    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, body = call(
        registry,
        "POST",
        "/api/script-library/rooms",
        {"expected_revision": body["revision"], "entity": case["before"]},
    )
    assert status == 200, body
    unknown = [
        error
        for error in body["errors"]
        if error["rule_id"] == "script_library.unknown_room"
        and error["loc"].endswith("/pool/0/room")
    ]
    assert unknown, f"坏引用照常保存、由加载器判红：{body['errors']}"
    assert unknown[0]["got"] == "room.gone", unknown[0]


def test_renaming_a_question_pool_keeps_the_layer_default_pool_resolved(
    registry, runs_dir: Path
) -> None:
    """`question_pools` 也在左栏的「重命名 / 删除」面上：改 id 必须把 `Layer.question_pool` 一起改。

    票 24 的 D30 口径：「重命名保引用」对每张共享表都成立（`_RENAMERS` 逐表登记引用点）。
    票 08 把这张表放进库时漏了它的改写器 ⇒ 在这个面上点「重命名」是 500；本票把表摆进
    左栏之后它就是用户点得到的操作，故与删除（引用点由校验器现算）对齐。
    """
    value = dump(library())
    value["question_pools"] = [
        {
            "id": "qp.one",
            "name": "默认池",
            "entries": [{"source": "room", "room": "room.shop", "weight": 1}],
        }
    ]
    value["scripts"][0]["layers"][0]["question_pool"] = "qp.one"
    status, body = put_library(registry, value, revision_of(registry))
    assert status == 200, body
    assert body["errors"] == [], body["errors"]

    status, body = call(
        registry,
        "POST",
        "/api/script-library/question_pools/qp.one/rename",
        {"expected_revision": body["revision"], "new_id": "qp.renamed"},
    )
    assert status == 200, body
    assert body["errors"] == [], f"改 id 后不许留下断链：{body['errors']}"
    text = json.dumps(body["library"], ensure_ascii=False)
    assert '"qp.renamed"' in text, text
    assert '"qp.one"' not in text, "旧 id 仍有引用点"
    assert body["library"]["scripts"][0]["layers"][0]["question_pool"] == "qp.renamed"


def test_the_question_pool_table_round_trips_through_the_editor_form(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """`question_pools`（大节级默认池）的**新建 / 读取 / 更新 / 删除**走同一套左栏表单。

    这张表是库级实体（与 `event_pools` 平级，spec §2），条目与房间级覆盖池**同一套**三源行；
    新建的缺省草稿就带一条事件源（出厂权重档是"事件 70"，作者改数就行）。
    """
    draft = editor_probe["defaults"]["question_pools"]
    assert draft["name"] == "新问号池", draft
    assert draft["entries"] == [{"source": "event_pool", "weight": 1, "event_pool": "ep.one"}], (
        f"新建默认池的第一条 = 事件源（事件池表的首条）：{draft['entries']}"
    )

    entity = editor_probe["pools"]["question_pool"]["entity"]
    expected = [
        {"source": "event_pool", "weight": 70, "event_pool": "ep.one"},
        {"source": "battle_pool", "weight": 20, "battle_rooms": ["room.draw"]},
        {"source": "room", "weight": 10, "room": "room.shop"},
    ]
    assert entity["entries"] == expected, (
        f"问号池表的条目形状 = 房间级覆盖池（只写该源的键）：{entity['entries']}"
    )

    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    base = "/api/script-library/question_pools"
    status, body = call(
        registry, "POST", base, {"expected_revision": body["revision"], "entity": entity}
    )
    assert status == 200, body
    assert body["errors"] == [], f"三源条目必须过加载器：{body['errors']}"
    assert body["entity"]["id"] == "qp.edited"

    status, body = call(registry, "GET", base)
    assert status == 200, body
    assert "qp.edited" in [item["id"] for item in body["items"]], "左栏列表读得到新建的那一条"

    status, body = call(registry, "GET", f"{base}/qp.edited")
    assert status == 200, body
    assert pool_refs(body["entity"]["entries"]) == expected

    # 更新：改权重（表里填的数就是落盘的数）。
    updated = {**body["entity"], "name": "改过名的默认池"}
    updated["entries"] = [{**updated["entries"][0], "weight": 50}, *updated["entries"][1:]]
    status, body = call(
        registry,
        "PUT",
        f"{base}/qp.edited",
        {"expected_revision": body["revision"], "entity": updated},
    )
    assert status == 200, body
    assert body["entity"]["name"] == "改过名的默认池"
    assert [entry["weight"] for entry in body["entity"]["entries"]] == [50, 20, 10]

    status, body = call(
        registry,
        "DELETE",
        f"{base}/qp.edited?expected_revision={body['revision']}",
    )
    assert status == 200, body
    status, body = call(registry, "GET", base)
    assert status == 200, body
    assert "qp.edited" not in [item["id"] for item in body["items"]]


def test_a_layer_question_pool_round_trips_through_the_layer_page(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """大节页的 `question_pool` 下拉：来源 = 库里的 `question_pools`，可空，往返一致。

    这是 spec §2「**大节级默认池** + 房间覆盖」的那一半：`Layer.question_pool` 按 id 引用
    库表，空档 = 不设默认池（这时每个问号房必须自带 `pool`，否则加载器报
    `question_pool_missing`）。下拉与「保存默认池」= 一条 PUT 整份大节（同「改网格」）。
    """
    layer = editor_probe["layer"]
    labels = [option["label"] for option in layer["options"]]
    assert layer["options"][0]["value"] == "", (
        f"第一项必须是空档「（不设默认池）」：{layer['options']}"
    )
    assert "不设默认池" in labels[0], labels[0]
    assert [option["value"] for option in layer["options"]] == ["", "qp.one"], (
        f"其余选项 = 库里的 `question_pools` 表：{layer['options']}"
    )
    assert layer["initial"] == "qp.one", (
        f"进页按落盘的 `Layer.question_pool` 选中：{layer['initial']}"
    )

    puts = [call for call in layer["calls"] if call["method"] == "PUT"]
    assert len(puts) == 2, f"两次保存 = 两条 PUT（不另发 GET）：{layer['calls']}"
    assert all(
        call["path"] == "/api/script-library/scripts/save/layers/s1" for call in puts
    ), [call["path"] for call in puts]
    assert [call["body"]["entity"]["question_pool"] for call in puts] == [None, "qp.one"], (
        f"空档落 null、选中落 id：{[call['body']['entity'] for call in puts]}"
    )

    value = dump(library())
    value["question_pools"] = [
        {
            "id": "qp.one",
            "name": "大节默认池",
            "entries": [{"source": "room", "room": "room.shop", "weight": 1}],
        }
    ]
    value["scripts"][0]["layers"][0]["question_pool"] = "qp.one"
    status, body = put_library(registry, value, revision_of(registry))
    assert status == 200, body

    for expected_pool in (None, "qp.one"):
        status, body = call(
            registry,
            "PUT",
            "/api/script-library/scripts/save/layers/s1",
            {"expected_revision": body["revision"], "entity": puts.pop(0)["body"]["entity"]},
        )
        assert status == 200, body
        assert body["errors"] == [], body["errors"]
        assert body["entity"]["question_pool"] == expected_pool, (
            f"落盘的大节默认池：期望 {expected_pool}，实得 {body['entity']['question_pool']}"
        )
        status, body = call(registry, "GET", "/api/script-library/scripts/save/layers/s1")
        assert status == 200, body
        assert body["entity"]["question_pool"] == expected_pool, "读回与保存时一致"


# ---------------------------------------------------------------------------
# J. 新建的自动 id 与同名提醒（M8 票 21；用户 2026-12-01 实机验收）
# ---------------------------------------------------------------------------
#
# 用户原话：「房间、节点、剧本啥的自动设置 id 吧，反正人也记不住，而且大部分情况都是看房间
# 中文名进行选择的，如果有同名称房间则提醒一下（已存在 2 个同名房间，是否确认继续创建？）」。
# 探针（票 15 那套 node `vm` + DOM 垫片）进料是**真的** `script-editor.js`：新建 → 表单 →
# 改名 → 保存 → 确认条，POST 由 `api` 桩记账 —— 断言落在「发了没有 / 发的是什么 / 表单还在
# 不在」上，不在前端内部结构上。

_AUTO_ID_PREFIXES = {
    "scripts": "script",
    "layers": "layer",
    "nodes": "node",
    "rooms": "room",
    "templates": "tpl",
    "skill_pools": "pool",
    "events": "ev",
    "event_pools": "ep",
    "question_pools": "qp",
    "global_skills": "gs",
    "tag_rules": "tag",
}
"""每张表自动 id 的**前缀期望值**（票面口径 `<前缀>.<序号>`；不读产品代码里的那张表）。

`room` / `tpl` / `pool` / `ev` / `ep` / `qp` / `gs` / `tag` 都有既有 id 作先例（`room.event`
等）；`scripts` / `layers` / `nodes` 的既有 id 是主题名（`huangjin` / `l1` / `entry`），
生成式统一走 `script` / `layer` / `node`。序号从 1 起、取**最小的空号**。"""


def test_a_new_entity_gets_an_unused_generated_id(editor_probe: dict) -> None:
    """每张表「新建」都预填一个未被占用的 id，并标一句「自动生成，一般不用改」。

    票 21 的第一条：人记不住 id，新建时不该要求手填；但自动 id 必须**不撞**库里的任何 id，
    否则保存会 409。第二轮把第一轮的 id 放回该表，得到的是下一个空号。
    """
    rows = editor_probe["newIds"]
    assert [row["kind"] for row in rows] == list(_AUTO_ID_PREFIXES), (
        f"每张表都要有自动 id（左栏九类 + 问号池 + 标签规则）：{[row['kind'] for row in rows]}"
    )
    for row in rows:
        prefix = _AUTO_ID_PREFIXES[row["kind"]]
        first, second = row["first"], row["second"]
        assert first["draftId"] == f"{prefix}.1", (
            f"{row['kind']}：空表的第一个自动 id 期望 {prefix}.1，实得 {first['draftId']!r}"
        )
        assert first["inputId"] == first["draftId"], (
            f"{row['kind']}：新建表单里的 id 输入框预填的就是这个号：{first}"
        )
        assert first["draftId"] not in row["libraryIds"], (
            f"{row['kind']}：自动 id 撞了库里既有 id：{first['draftId']}"
        )
        assert "自动生成" in first["label"] and "一般不用改" in first["label"], (
            f"{row['kind']}：id 字段要标它是自动生成的：{first['label']!r}"
        )
        assert second["draftId"] == f"{prefix}.2", (
            f"{row['kind']}：占掉 {prefix}.1 之后应得到下一个空号 {prefix}.2，"
            f"实得 {second['draftId']!r}"
        )
        assert second["draftId"] not in row["libraryIds"], (
            f"{row['kind']}：第二个自动 id 也不许撞库：{second['draftId']}"
        )


def test_the_new_entity_form_puts_the_chinese_name_before_the_id(editor_probe: dict) -> None:
    """新建表单里**中文名在前、id 紧接在后**（id 已自动填好，作者先写名字）。

    节点没有中文名字段（列表行 = `id · 房间名`），它的 id 字段仍在表单里。
    """
    for row in editor_probe["newIds"]:
        controls = row["first"]["controls"]
        assert "script-editor-field-id" in controls, f"{row['kind']}：新建表单要有 id 字段"
        if row["kind"] == "nodes":
            continue
        assert "script-editor-field-name" in controls, f"{row['kind']}：新建表单要有名称字段"
        at = controls.index("script-editor-field-name")
        assert controls[at + 1] == "script-editor-field-id", (
            f"{row['kind']}：id 应紧跟在中文名之后（先写名字）：{controls}"
        )


def test_a_same_name_room_asks_before_creating_and_posts_only_after_confirm(
    editor_probe: dict,
) -> None:
    """同名房间：先弹**站内**确认条且不发 POST；点「继续创建」才发，发的是自动 id。

    断言的是用户原话那句（库里两条「村庄」⇒ N = 2）。同名不判红：确认条不写 `error`，
    实体照常保存。
    """
    save = editor_probe["newSaves"]["duplicate_confirm"]
    initial, prompted, created, again = save["steps"]

    assert initial["confirm"] is None, f"刚点「新建」时不该有确认条：{initial}"
    assert prompted["calls"] == 0, (
        f"同名提示出现时**一条请求都不许发**（POST 要等确认）：{save['calls']}"
    )
    bar = prompted["confirm"]
    assert bar is not None, f"同名保存要有确认条：{prompted}"
    assert bar["message"] == "已存在 2 个同名房间，是否确认继续创建？", (
        f"确认条文案照用户原话：{bar['message']!r}"
    )
    assert bar["buttons"] == ["继续创建", "取消"], f"两个键：继续 / 取消：{bar['buttons']}"
    assert prompted["error"] == "", f"同名不是错误（数据本来就允许同名）：{prompted['error']!r}"
    assert prompted["mode"] == "new", "弹确认条时表单仍开着（草稿没丢）"

    assert len(save["calls"]) == 1, f"确认之后**只发一条** POST：{save['calls']}"
    request = save["calls"][0]
    assert (request["method"], request["path"]) == ("POST", "/api/script-library/rooms"), request
    entity = request["body"]["entity"]
    assert entity["name"] == "村庄", entity
    assert entity["id"] == "room.1", f"发出去的 id 是自动生成的那个：{entity}"
    assert created["confirm"] is None, f"保存成功后确认条要收掉：{created}"
    assert created["calls"] == 1, created

    assert again["id"] == "room.2", (
        f"建完之后再点「新建」：下一个空号是 room.2（room.1 已被占用）：{again}"
    )


def test_cancelling_the_same_name_confirmation_keeps_the_typed_name(editor_probe: dict) -> None:
    """点「取消」= 回表单：不发请求、表单开着、刚打的中文名还在（输入不丢）。"""
    save = editor_probe["newSaves"]["duplicate_cancel"]
    initial, prompted, cancelled = save["steps"]

    assert prompted["confirm"] is not None, f"前置：同名时先出现确认条：{prompted}"
    assert cancelled["confirm"] is None, f"取消后确认条收掉：{cancelled}"
    assert cancelled["mode"] == "new", "取消后仍是新建态（表单没关）"
    assert cancelled["name"] == "村庄", f"取消后表单里的中文名要还在：{cancelled['name']!r}"
    assert cancelled["calls"] == 0 and save["calls"] == [], (
        f"取消之后一条请求都不许发：{save['calls']}"
    )


def test_a_room_with_a_new_name_posts_without_confirmation(editor_probe: dict) -> None:
    """名字不同：没有确认条，直接发 POST（带自动 id）。"""
    save = editor_probe["newSaves"]["distinct_name"]
    initial, saved = save["steps"]

    assert initial["confirm"] is None, initial
    assert saved["confirm"] is None, f"名字不同不该弹确认条：{saved}"
    assert len(save["calls"]) == 1, f"名字不同时保存直接发一条 POST：{save['calls']}"
    request = save["calls"][0]
    assert (request["method"], request["path"]) == ("POST", "/api/script-library/rooms"), request
    entity = request["body"]["entity"]
    assert entity["name"] == "从未有过的新房间", entity
    assert entity["id"] == "room.1", f"不同名也走自动 id：{entity}"


# ---------------------------------------------------------------------------
# K. 网格空格子点一下 = 新建房间 + 预填行列（M8 票 22；用户 2026-12-01 实机验收）
# ---------------------------------------------------------------------------
#
# 用户原话：「加一个编辑功能，在地图网格点击一个空节点，直接跳转到创建房间，并将行列自动设好」。
# 探针（票 15 那套 node `vm` + DOM 垫片）跑**真的** `script-editor.js`：格子由产品的
# `scriptEditorWireGraph` 在渲染期铺出来并标好空格子，点击 / 拖放按 DOM 冒泡派给产品登记的
# 处理器，`api` 桩按表记账。断言落在「点完表单是什么 / 发了哪几条 / 失败时留下什么」上。

_EMPTY_CLICK_CELL = (2, 2)
"""探针里点的那一格：存档大节 `s1`（3×3）的右下角——库里没有节点。"""


def _grid_layer() -> dict:
    """探针那层大节（进料 = `library()`）：空格子由**进料**算，不读产品标出来的结果。"""
    return dump(library())["scripts"][0]["layers"][0]


def _grid_marks(case: dict) -> dict[tuple[int, int], bool]:
    return {(mark["row"], mark["col"]): mark["empty"] for mark in case["marks"]}


def _library_rooms() -> list[dict]:
    """进料里的房间表（期望值来自**库**，不读产品标出来的选项）。"""
    return dump(library())["rooms"]


def test_clicking_an_empty_cell_opens_the_new_node_form_with_that_position(
    editor_probe: dict,
) -> None:
    """点空格子 ⇒ 进**节点**表单（M8 票 23；票 22 直接进「新建房间」的那条入口退成按钮）。

    用户原话：「房间模板本身没有行/列，可以被放到任何一个节点中。编辑节点房间时，需要能够
    选择已有房间模板」。所以默认入口是**节点**：`row` / `col` 预填那一格、id 自动、
    房间下拉列出全部**可挂节点**的房间（`kind == battle` 不列，它只能进问号池），默认选第一条。
    """
    case = editor_probe["grid"]["click"]
    opened = case["steps"][0]
    room_ids = [option["value"] for option in opened["roomOptions"]]
    legal = [room["id"] for room in _library_rooms() if room["kind"] != "battle"]
    battle = {room["id"] for room in _library_rooms() if room["kind"] == "battle"}

    assert (opened["kind"], opened["mode"]) == ("nodes", "new"), (
        f"点空格子要进「新建节点」（不是直接造房间）：{opened}"
    )
    assert opened["tab"] == "detail", "新建表单住「详情」页签（与点「新建」同一条纪律）"
    assert (opened["row"], opened["col"]) == (
        str(_EMPTY_CLICK_CELL[0]), str(_EMPTY_CLICK_CELL[1])
    ), f"节点行列预填成那一格：{opened['row']} / {opened['col']}"
    assert opened["id"] == "node.1", f"节点 id 自动生成（票 21）：{opened['id']!r}"
    assert opened["name"] is None, "节点表单没有「名称」（它的身份就是 id）"

    assert opened["roomOptions"], f"房间下拉不许是空的：{opened['roomOptions']}"
    assert room_ids == legal, (
        f"下拉列出**全部可挂节点**的房间（照库序；battle 除外）：{room_ids} vs {legal}"
    )
    assert not (set(room_ids) & battle), f"`battle` 房间只能进问号池，节点下拉里不许有：{battle}"
    assert any(room_id.startswith("room.unknown") for room_id in room_ids), (
        f"已有问号房模板必须能选到（按 id）：{room_ids}"
    )
    assert opened["room"] == legal[0], (
        f"默认选第一条可挂节点的房间：{opened['room']!r} vs {legal[0]!r}"
    )
    assert opened["pending"] is None and opened["title"] is None, (
        f"节点表单没有「将放在…」那一段（行列就是节点自己的字段）：{opened}"
    )
    assert "房间模板没有行列" in opened["formText"], (
        f"表单里要有一行提示说房间模板没有行列：{opened['formText']!r}"
    )
    assert "放到哪一格由这一格的节点决定" in opened["formText"], opened["formText"]
    assert opened["error"] == "", opened["error"]
    assert case["calls"] == [], f"只是打开表单：一条请求都不许发：{case['calls']}"


def test_the_node_room_options_are_labelled_with_the_room_kind(editor_probe: dict) -> None:
    """房间选项文案 = 「种类 · 中文名（id）」（种类中文名取编辑器**同一份**房间种类表）。

    二十来条房间只印中文名 / id 是盲找；种类标签让「问号房」一眼可认。文案里的种类必须是
    `SCRIPT_EDITOR_ROOM_KINDS` 的那几个词（不另抄一份 label map）。
    """
    case = editor_probe["grid"]["click"]
    labels = {option["value"]: option["label"] for option in case["steps"][0]["roomOptions"]}

    assert labels["room.unknown"] == "问号房 · 问号房（揭晓事件）（room.unknown）", (
        f"问号房的选项文案：{labels['room.unknown']!r}"
    )
    assert "问号房" in labels["room.unknown"], labels["room.unknown"]
    assert labels["room.shop"] == "商店 · 行商（room.shop）", labels["room.shop"]
    assert labels["room.story"] == "剧情战斗 · 颍川道上（room.story）", labels["room.story"]
    assert all(" · " in label for label in labels.values()), (
        f"每条房间选项都要带种类标签：{labels}"
    )


def test_only_cells_without_a_node_are_marked_empty_at_render_time(
    editor_probe: dict,
) -> None:
    """`data-empty-cell` 由**渲染期**算好，且每个格子仍挂拖放监听（票 22 第 4 条）。

    每个格子都铺出来，但只有没节点的格子带标记——不在点击时反查 DOM 猜。
    """
    case = editor_probe["grid"]["click"]
    layer = _grid_layer()
    grid = layer["grid"]
    occupied = {(node["row"], node["col"]) for node in layer["nodes"]}
    expected_empty = {
        (row, col)
        for row in range(grid["rows"])
        for col in range(grid["cols"])
        if (row, col) not in occupied
    }

    marks = _grid_marks(case)
    assert set(marks) == {
        (row, col) for row in range(grid["rows"]) for col in range(grid["cols"])
    }, f"网格的每一格都要铺出来（3×3）：{sorted(marks)}"
    assert {cell for cell, empty in marks.items() if empty} == expected_empty, (
        f"`data-empty-cell` 只标没节点的格子（渲染期算好）：{sorted(marks.items())}"
    )
    assert all(mark["drop"] >= 1 for mark in case["marks"]), (
        f"拖放监听照旧每格都挂（票面「拖拽落格行为不变」）：{case['marks']}"
    )


def test_saving_an_existing_room_at_a_cell_posts_only_the_node(editor_probe: dict) -> None:
    """选一条**已有**房间模板保存 ⇒ 只发一条节点 POST（不造房间），节点指向那个房间。

    这是用户报障的正解：房间模板没有行列，放到哪一格只由节点决定——所以这里一条房间请求
    都不该有，节点行列用表单里的值（改过就用改过的）。
    """
    case = editor_probe["grid"]["pickRoom"]
    opened, picked, saved = case["steps"]
    rooms_before = _library_rooms()

    assert (opened["kind"], opened["mode"]) == ("nodes", "new"), opened
    assert picked["room"] == "room.unknown", f"选中已有问号房：{picked['room']!r}"
    assert [(call["method"], call["path"]) for call in case["calls"]] == [
        ("POST", "/api/script-library/scripts/save/layers/s1/nodes"),
    ], f"只发一条节点 POST（不造房间）：{case['calls']}"
    node = case["calls"][0]["body"]["entity"]
    assert node == {"id": "node.1", "row": 2, "col": 2, "room": "room.unknown"}, (
        f"节点指向已有房间、行列是点的那一格、id 自动生成：{node}"
    )

    assert saved["rooms"] == [room["id"] for room in rooms_before], (
        f"一条房间都不许新建（房间模板本来就存在）：{saved['rooms']}"
    )
    assert node in saved["nodes"], f"节点真的建出来了：{saved['nodes']}"
    assert (saved["kind"], saved["selected"]) == ("nodes", "node.1"), (
        f"保存后选中新节点：{saved['kind']} / {saved['selected']}"
    )
    # 保存后落在那个新节点的**编辑态**表单上（与所有「新建」保存后的通用行为一致）。
    assert saved["mode"] == "edit", saved
    assert saved["pending"] is None, saved
    assert saved["error"] == "", saved["error"]
    assert "node.1" in saved["hint"], saved["hint"]


def test_the_new_room_shortcut_switches_to_the_room_form_and_keeps_the_cell(
    editor_probe: dict,
) -> None:
    """点「这一格还没有房间？新建一个房间」⇒ 切到房间表单、位置**还是那一格**（可改）。

    这是票 22 的那条路径（房间 + 节点两次 POST），现在退成节点表单里的一个按钮：切过去时
    待建位置从 `ed.pendingNode` 复原，保存仍先落房间、再落指向它的节点并选中节点。
    """
    case = editor_probe["grid"]["switchRoom"]
    opened, switched, edited, saved = case["steps"]
    layer = _grid_layer()

    assert (opened["kind"], opened["mode"]) == ("nodes", "new"), opened
    assert (switched["kind"], switched["mode"]) == ("rooms", "new"), (
        f"按钮要切到「新建房间」表单：{switched}"
    )
    assert switched["pending"] == {"row": _EMPTY_CLICK_CELL[0], "col": _EMPTY_CLICK_CELL[1]}, (
        f"位置沿用点的那一格：{switched['pending']}"
    )
    assert (switched["nodeRow"], switched["nodeCol"]) == (
        str(_EMPTY_CLICK_CELL[0]), str(_EMPTY_CLICK_CELL[1])
    ), switched
    assert switched["title"] and f"将放在 第 {_EMPTY_CLICK_CELL[0] + 1} 行 / 第 " \
        f"{_EMPTY_CLICK_CELL[1] + 1} 列" in switched["title"], switched["title"]
    assert switched["name"] == "新房间", f"房间名走产品缺省值：{switched['name']!r}"
    assert switched["calls"] == 0, f"切表单一条请求都不发：{switched}"

    assert edited["pending"] == {"row": 1, "col": 0}, f"位置可改：{edited}"
    assert edited["title"] and "将放在 第 2 行 / 第 1 列" in edited["title"], edited["title"]

    assert [(call["method"], call["path"]) for call in case["calls"]] == [
        ("POST", "/api/script-library/rooms"),
        ("POST", "/api/script-library/scripts/save/layers/s1/nodes"),
    ], f"房间 + 节点两条 POST（房间先发）：{case['calls']}"
    room = case["calls"][0]["body"]["entity"]
    assert (room["id"], room["name"]) == ("room.1", "空地上的房间"), room
    node = case["calls"][1]["body"]["entity"]
    assert node == {"id": "node.1", "row": 1, "col": 0, "room": "room.1"}, (
        f"节点指向新房间、行列是表单里改过的 (1, 0)：{node}"
    )
    assert node in saved["nodes"] and len(saved["nodes"]) == len(layer["nodes"]) + 1
    assert (saved["kind"], saved["selected"]) == ("nodes", "node.1"), saved
    assert saved["mode"] is None and saved["pending"] is None, saved
    assert saved["error"] == "", saved["error"]
    assert "第 2 行第 1 列" in saved["hint"], saved["hint"]


def test_the_new_room_shortcut_is_offered_only_while_creating_a_node(
    editor_probe: dict,
) -> None:
    """「这一格还没有房间？新建一个房间」只在**新建节点**时铺；编辑既有节点不铺。

    编辑态那一格的节点已经在了，再走一次「新建房间」会在同一格建出第二个节点——这颗键的语义
    是「这一格还没有房间」，不是通用的房间入口。说明行两种模式都看得到。
    """
    created = editor_probe["nodeForm"]["new"]
    edited = editor_probe["nodeForm"]["edit"]

    assert "btn-script-editor-new-room" in created["ids"], created["ids"]
    assert "btn-script-editor-new-room" not in edited["ids"], (
        f"编辑既有节点不许铺「新建一个房间」：{edited['ids']}"
    )
    assert "房间模板没有行列" in created["text"], created["text"]
    assert "房间模板没有行列" in edited["text"], edited["text"]


def test_a_failed_node_post_keeps_the_room_and_says_why(editor_probe: dict) -> None:
    """房间存下但节点失败 ⇒ 有可读提示、房间保留（不回滚、不静默吞）。

    红字照票面原话：「房间已建（<id>），节点没建上：<原因>」。失败之后视图带作者回那条
    已经落盘的房间（选中 + 编辑态），节点一条都不许半建。
    """
    case = editor_probe["grid"]["failNode"]
    saved = case["steps"][-1]
    layer = _grid_layer()

    assert [(call["method"], call["path"]) for call in case["calls"]] == [
        ("POST", "/api/script-library/rooms"),
        ("POST", "/api/script-library/scripts/save/layers/s1/nodes"),
    ], f"房间先发、节点后发：{case['calls']}"
    assert "room.1" in saved["rooms"], f"房间已落盘 ⇒ 留着（不回滚）：{saved['rooms']}"
    assert saved["nodes"] == layer["nodes"], f"节点没建上（也没有半条）：{saved['nodes']}"
    assert saved["error"] == "房间已建（room.1），节点没建上：节点行列超出网格", (
        f"提示要照票面写出房间 id 与原因：{saved['error']!r}"
    )
    assert saved["errorHidden"] is False and saved["errorText"] == saved["error"], (
        f"这句要在界面上（红字），不许只住在内部态：{saved['errorText']!r}"
    )
    assert (saved["kind"], saved["selected"], saved["mode"]) == ("rooms", "room.1", "edit"), (
        f"失败后带作者回那条房间：{saved['kind']} / {saved['selected']} / {saved['mode']}"
    )
    assert saved["pending"] is None and saved["title"] is None, (
        f"待建位置收掉（那个节点没建）：{saved}"
    )
    assert "节点没建上" in saved["hint"] and "「节点」页签" in saved["hint"], (
        f"提示要说清下一步（房间留下了、节点去节点页签补）：{saved['hint']!r}"
    )


def test_clicking_an_empty_cell_while_picking_an_edge_still_cancels_the_pick(
    editor_probe: dict,
) -> None:
    """半条边（`ed.edgePick`）进行中点空格子 ⇒ **取消连线**，不建任何东西。

    这一路与票 09 的右键连线共用一个网格容器监听；判据的先后是「先取消边、再看空格子」。
    """
    case = editor_probe["grid"]["edgePick"]
    picked = case["steps"][0]

    assert picked["edgePick"] is None, f"第一击的起点要取消掉：{picked}"
    assert picked["hint"] == "已取消连线起点。", picked["hint"]
    assert picked["pending"] is None, f"不建房间 / 不记待建位置：{picked}"
    assert (picked["kind"], picked["mode"]) == ("layers", None), (
        f"视图留在原来那里（没进新建节点）：{picked['kind']} / {picked['mode']}"
    )
    assert case["calls"] == [], f"取消连线一条请求都不发：{case['calls']}"


def test_a_click_inside_an_existing_node_is_left_to_the_node_handler(
    editor_probe: dict,
) -> None:
    """点已有节点仍是**选中节点**：网格那一路不抢 `.script-node` 子树里的点击。

    节点格子由 `script-board.js` 画成 `.script-node`（本探针只加载编辑器，故放一个同形块 +
    它自己的 click 处理器 = 产品的「选中节点」那一路）；判据 = 网格不插话、不发请求。
    """
    case = editor_probe["grid"]["node"]
    clicked = case["steps"][0]

    assert (clicked["kind"], clicked["selected"]) == ("nodes", "entry"), (
        f"节点自己的选中路照旧：{clicked['kind']} / {clicked['selected']}"
    )
    assert clicked["mode"] is None and clicked["pending"] is None, (
        f"没被网格那一路抢成「新建节点」：{clicked}"
    )
    assert case["calls"] == [], case["calls"]
    assert _grid_marks(case)[(0, 0)] is False, "已有节点的格子不标空格子"


def test_dropping_a_node_onto_a_cell_still_only_moves_it(editor_probe: dict) -> None:
    """拖拽落格的行为保持不变：落到空格子仍是一条 PUT 改坐标（不触发新建节点）。"""
    case = editor_probe["grid"]["drop"]
    dropped = case["steps"][0]

    assert [(call["method"], call["path"]) for call in case["calls"]] == [
        ("PUT", "/api/script-library/scripts/save/layers/s1/nodes/entry"),
    ], f"拖拽仍是一条改坐标的 PUT：{case['calls']}"
    entity = case["calls"][0]["body"]["entity"]
    assert (entity["id"], entity["row"], entity["col"]) == ("entry", 1, 0), entity
    assert dropped["hint"] == "节点「entry」挪到第 2 行第 1 列。", dropped["hint"]
    assert dropped["kind"] == "layers" and dropped["mode"] is None, (
        f"拖完仍在原视图（没跳新建节点）：{dropped['kind']} / {dropped['mode']}"
    )
    assert dropped["pending"] is None, dropped["pending"]


def test_a_same_name_room_from_the_grid_still_creates_the_node_after_confirm(
    editor_probe: dict,
) -> None:
    """同名房间从网格点出来：先出现票 21 的确认条（不发请求、位置还在），确认后两条 POST 照发。

    这条钉的是两张票的接缝：确认条会重铺表单，待建位置若只活在 DOM 里就会在这一下丢掉。
    """
    case = editor_probe["grid"]["duplicate"]
    opened, switched, prompted, created = case["steps"][:4]

    assert (opened["kind"], opened["mode"]) == ("nodes", "new"), opened
    assert (switched["kind"], switched["pending"]) == ("rooms", {"row": 1, "col": 0}), switched
    assert prompted["calls"] == 0, f"确认之前一条请求都不发：{prompted}"
    assert prompted["confirm"] is not None, f"同名要先问一句：{prompted}"
    assert prompted["confirm"]["message"] == "已存在 1 个同名房间，是否确认继续创建？", (
        prompted["confirm"]
    )
    assert prompted["confirm"]["buttons"] == ["继续创建", "取消"], prompted["confirm"]
    assert (prompted["nodeRow"], prompted["nodeCol"]) == ("1", "0"), (
        f"确认条重铺表单之后行列还在（可改）：{prompted}"
    )
    assert prompted["pending"] == {"row": 1, "col": 0}, prompted["pending"]

    assert [(call["method"], call["path"]) for call in case["calls"]] == [
        ("POST", "/api/script-library/rooms"),
        ("POST", "/api/script-library/scripts/save/layers/s1/nodes"),
    ], f"确认之后房间与节点各一条 POST：{case['calls']}"
    node = case["calls"][1]["body"]["entity"]
    assert node == {"id": "node.1", "row": 1, "col": 0, "room": "room.1"}, node
    assert (created["kind"], created["selected"]) == ("nodes", "node.1"), created
    assert created["error"] == "" and created["pending"] is None, created


# ---------------------------------------------------------------------------
# M8 票 35：标签规则（`TagRule`）的表单 / 触发列表 / 通用实体端点（ADR-037）
# ---------------------------------------------------------------------------
#
# 票 34 落的是数据 / 求值 / 载荷；本票只补**编辑面**。判据全走产品的真实路径：
# 探针载入真的 `script-editor.js`（票 15 / 31 那套 node `vm` + DOM 垫片）铺表单、按
# 产品登记的处理器增删移、`scriptEditorCollect("tag_rules", …)` 收集，再交给真的
# `serve._Handler` 落盘读回。标签触发器的效果列表**复用**票 31 的那一套——同一组
# DOM 类名 / 同一个收集口，故下面按类名逐条钉。

TAG_RULE_ROOM_KINDS = ["story", "elite", "event", "shop", "unknown", "battle"]
"""触发器房间种类下拉的全部值（`RoomKind`：节点可挂的五种 + 意外战斗）。"""

TAG_RULE_ENTITY = {
    "id": "tag.baoquan",
    "tag": "flag.baoquan.used",
    "name": "宝券",
    "text": "进商店先 +10，再 -15",
    "triggers": [
        {
            "on": "unknown",
            "requires": {"flags": ["flag.bao"], "not_flags": [], "coins_min": 4},
            "effects": [
                {"kind": "coins", "amount": -3},
                {"kind": "morale", "delta": 2},
            ],
            "consume": True,
        }
    ],
}
"""`round_trip` 用例「填完 → 收集」的期望 JSON（与 `TagRule` 模型逐字段同名）。"""


def test_a_new_tag_rule_starts_with_one_trigger(editor_probe: dict) -> None:
    """「新建」的缺省草稿自带来**一条触发器**（加载器要求非空：空表 = 永不触发的规则）。"""
    default = editor_probe["defaults"]["tag_rules"]
    assert default["id"] == "" and default["tag"] == "" and default["text"] == "", default
    assert default["triggers"] == [
        {"on": "shop", "requires": None, "effects": [], "consume": False}
    ], f"新建的缺省触发器：{default['triggers']}"


def test_a_tag_rule_trigger_round_trips_through_the_form(editor_probe: dict) -> None:
    """一条 trigger 的「房间种类 + 条件 + 两条效果 + consume」回填 / 收集往返（票 35 验收）。

    表单读数是**产品铺出来的控件**：房间种类下拉的全部选项（含 `battle` 不会触发的说明）、
    条件（与边 / 事件同一套 `Requirement` 的六个字段）、两条效果、consume 勾选。
    """
    case = editor_probe["tagRules"]["round_trip"]
    before = case["before"][0]

    assert [option["value"] for option in before["onOptions"]] == TAG_RULE_ROOM_KINDS, (
        f"房间种类下拉 = RoomKind 全集（battle 列出来只为不被标「无效」）：{before['onOptions']}"
    )
    labels = {option["value"]: option["label"] for option in before["onOptions"]}
    assert labels["shop"] == "商店", labels
    assert "不会触发" in labels["battle"], (
        f"battle 不是可挂节点的种类，下拉里要写明它不会触发：{labels['battle']}"
    )
    assert before["on"] == "shop", before
    assert before["requires"]["flags"] == "flag.bao", before["requires"]
    assert before["requires"]["coins_min"] == "1", before["requires"]
    assert before["consume"] is False, before
    assert [effect["kind"] for effect in before["effects"]] == ["coins", "morale"], before

    assert case["errors"] == [], f"合法形状不许判红：{case['errors']}"
    assert case["collected"] == TAG_RULE_ENTITY, (
        f"收集出的 TagRule 与模型逐字段一致：{case['collected']}"
    )

    refilled = case["refilled"][0]
    assert refilled["on"] == "unknown", refilled
    assert refilled["requires"]["coins_min"] == "4", refilled["requires"]
    assert refilled["consume"] is True, refilled
    assert [effect["kind"] for effect in refilled["effects"]] == ["coins", "morale"], refilled
    assert case["again"] == case["collected"], (
        f"回填后再收集必须与原值相同：{case['again']} vs {case['collected']}"
    )


def test_the_tag_trigger_effect_list_is_the_ticket_31_effect_editor(editor_probe: dict) -> None:
    """触发器的效果列表就是**票 31 那一套**（同一组 DOM 类名 / 同一个 14 种下拉 / 同一个收集口）。

    判据：容器 `.script-editor-effects`、行 `.script-editor-effect`、种类下拉
    `.script-editor-effect-kind` + `data-effect-field`（校验面板按 `data-field-path` 定位到
    `/tag_rules/0/triggers/0/effects/…`）；增删 / 上下移之后**行序 = 数组序 = 触发顺序**。
    """
    case = editor_probe["tagRules"]["round_trip"]
    trigger = case["before"][0]
    assert trigger["effectsBoxClass"] == "script-editor-effects", trigger
    assert [row["rowClass"] for row in trigger["effects"]] == ["script-editor-effect"] * 2, (
        f"每条奖惩行都是票 31 的 `.script-editor-effect`：{trigger['effects']}"
    )
    first = trigger["effects"][0]
    assert first["fieldPath"] == "/tag_rules/0/triggers/0/effects/0/kind", (
        f"种类下拉的字段路径指到实体的触发器 / 效果格：{first['fieldPath']}"
    )
    amount = next(field for field in first["fields"] if field["key"] == "amount")
    assert amount["value"] == "-1", first["fields"]
    assert amount["path"] == "/tag_rules/0/triggers/0/effects/0/amount", (
        f"逐效果字段的路径也指到那一格（校验面板据此跳转）：{first['fields']}"
    )

    options = case["effectKindOptions"]
    assert [option["value"] for option in options] == list(EFFECT_LABELS), (
        f"种类下拉与事件选项同一张表（14 种、同顺序）：{options}"
    )
    assert [option["label"] for option in options] == list(EFFECT_LABELS.values()), options

    reorder = editor_probe["tagRules"]["reorder"]
    effects = reorder["collected"]["triggers"][0]["effects"]
    assert [effect["kind"] for effect in effects] == ["coins", "troop_count", "open_convert"], (
        f"删一条 / 加一条 / 上移两次 / 下移一次之后的行序：{effects}"
    )
    assert effects[0] == {"kind": "coins", "amount": 1}, effects[0]
    assert effects[1] == {"kind": "troop_count", "delta": 3}, effects[1]
    order = editor_probe["tagRules"]["trigger_order"]
    triggers = order["collected"]["triggers"]
    assert [trigger["on"] for trigger in triggers] == ["story", "shop"], (
        f"加一条 → 上移 → 删掉那条空的 → 再把 story 上移：数组顺序 = 触发顺序：{triggers}"
    )
    assert triggers[0]["effects"] == [{"kind": "morale", "delta": 2}], triggers[0]
    assert triggers[0]["consume"] is True, triggers[0]
    assert triggers[1]["effects"] == [{"kind": "coins", "amount": 1}], triggers[1]


def test_saving_a_tag_rule_from_the_form_uses_the_generic_entity_endpoint(
    editor_probe: dict,
) -> None:
    """保存走**既有通用实体接口**（`PUT /api/script-library/tag_rules/<id>`），不另写一套路径。"""
    case = editor_probe["tagRules"]["save"]
    save = case["save"]
    assert save is not None, case
    assert [(call["method"], call["path"]) for call in save["calls"]] == [
        ("PUT", "/api/script-library/tag_rules/tag.baoquan")
    ], f"标签规则的写请求：{save['calls']}"
    assert save["error"] == "", save["error"]
    assert save["returned"] is True, save


def test_a_tag_rule_can_be_created_read_updated_and_deleted_through_the_real_endpoint(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """`tag_rules` 的新建 / 读取 / 更新 / 删除（票 35 验收，落点是**真的** `serve._Handler`）。

    实体取自探针的收集结果（表单真的收出来的那一份）：它能过加载器就说明效果 / 条件 /
    `on` / `consume` 的形状与模型一致，而不只是探针 JSON 里长得像。
    """
    entity = editor_probe["tagRules"]["round_trip"]["collected"]
    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body

    # 新建
    status, body = call(
        registry,
        "POST",
        "/api/script-library/tag_rules",
        {"expected_revision": body["revision"], "entity": entity},
    )
    assert status == 200, body
    assert body["errors"] == [], f"标签规则要过加载器：{body['errors']}"
    assert body["entity"] == entity, body["entity"]

    # 读取（单条 + 整表）
    status, body = call(registry, "GET", "/api/script-library/tag_rules/tag.baoquan")
    assert status == 200, body
    assert body["entity"] == entity, body["entity"]
    status, body = call(registry, "GET", "/api/script-library/tag_rules")
    assert status == 200, body
    assert [row["id"] for row in body["items"]] == ["tag.baoquan"], body["items"]

    # 更新（改 text + consume 取反）
    updated = {
        **entity,
        "text": "下一版说明",
        "triggers": [{**entity["triggers"][0], "consume": False}],
    }
    status, body = call(
        registry,
        "PUT",
        "/api/script-library/tag_rules/tag.baoquan",
        {"expected_revision": revision_of(registry), "entity": updated},
    )
    assert status == 200, body
    assert body["entity"] == updated, body["entity"]
    status, body = call(registry, "GET", "/api/script-library/tag_rules/tag.baoquan")
    assert status == 200, body
    assert body["entity"] == updated, body["entity"]

    # 删除
    status, body = call(
        registry,
        "DELETE",
        f"/api/script-library/tag_rules/tag.baoquan"
        f"?expected_revision={revision_of(registry)}",
    )
    assert status == 200, body
    status, body = call(registry, "GET", "/api/script-library/tag_rules/tag.baoquan")
    assert status == 404, body
    status, body = call(registry, "GET", "/api/script-library/tag_rules")
    assert status == 200, body
    assert body["items"] == [], body["items"]


def test_the_effect_kind_dropdown_includes_the_fourteenth_random_tag_kind(
    editor_probe: dict,
) -> None:
    """票 34 的后端第 14 种效果 `random_tag` 与票 02 的第 15 种 `set_bagua_slot` 进了编辑面。"""
    options = editor_probe["eventEffects"]["coins"]["kindOptions"]
    assert len(options) == len(EFFECT_LABELS) == 15, options
    assert options[-2] == {
        "value": "random_tag",
        "label": "随机标签（授予 / 失去 X 个）",
    }, options[-2]
    assert options[-1] == {
        "value": "set_bagua_slot",
        "label": "开辟兵法槽",
    }, options[-1]


# ---------------------------------------------------------------------------
# J. 两圈轨道（script-batch-2 票 01 §A）：行列插删是前端整份变换
# ---------------------------------------------------------------------------
#
# 判据落在**产品自己的纯函数与处理器**上（探针把 `scriptGraphRender` 换成桩，几何只用来摆
# 按钮）：插列 ⇒ 右侧节点 `col + 1`、`grid.cols + 1`、同层 `default_scaling[].from_col` 跟着
# 移；删非空列 ⇒ 按钮置灰 + 纯函数拒绝 + 一个 PUT 都不发；边从头到尾不动（引用节点 id）。


def _put_layer(registry, entity: dict) -> tuple[int, dict]:
    return call(
        registry,
        "PUT",
        "/api/script-library/scripts/save/layers/s1",
        {"expected_revision": revision_of(registry), "entity": entity},
    )


def test_inserting_a_column_shifts_the_nodes_and_the_scaling_curve(
    editor_probe: dict,
) -> None:
    """插在第 2 列边界之前：`col ≥ 1` 的四个节点挪到右边，`from_col 2 → 3`，边一条不少。"""
    case = editor_probe["gridTrack"]["insertCol"]
    assert len(case["puts"]) == 1, case["puts"]
    put = case["puts"][0]
    assert put["expected_revision"] == "probe-revision", put
    entity = case["entity"]
    assert entity["grid"] == {"rows": 3, "cols": 4}, entity["grid"]

    cols = {node["id"]: node["col"] for node in entity["nodes"]}
    assert cols == {
        "entry": 0,
        "event": 2,
        "shop": 2,
        "unknown": 2,
        "exit": 3,
    }, cols
    # 边**不动**：`from/to` 引用节点 id，节点移位后自动跟随。
    original = _grid_track_layer()["edges"]
    assert entity["edges"] == original, entity["edges"]
    assert [scale["from_col"] for scale in entity["default_scaling"]] == [0, 3]
    assert "插入一列" in case["hint"], case["hint"]


def test_inserting_a_row_shifts_only_the_rows(editor_probe: dict) -> None:
    """插在第 2 行边界之前：`row ≥ 1` 的节点 `row + 1`，`grid.rows + 1`，列与曲线都不动。"""
    case = editor_probe["gridTrack"]["insertRow"]
    assert len(case["puts"]) == 1, case["puts"]
    entity = case["entity"]
    assert entity["grid"] == {"rows": 4, "cols": 3}, entity["grid"]
    rows = {node["id"]: node["row"] for node in entity["nodes"]}
    assert rows == {
        "entry": 0,
        "event": 0,
        "shop": 2,
        "unknown": 3,
        "exit": 0,
    }, rows
    assert [scale["from_col"] for scale in entity["default_scaling"]] == [0, 2]
    assert entity["edges"] == _grid_track_layer()["edges"], "插行不动边"


def test_deleting_a_non_empty_column_is_greyed_out_and_never_sent(
    editor_probe: dict,
) -> None:
    """删非空列：按钮 disabled + title 写明"还有 N 个节点"，纯函数同样拒绝（一个 PUT 都不发）。"""
    case = editor_probe["gridTrack"]["deleteColTaken"]
    assert case["puts"] == [], case["puts"]
    plan = case["plan"]
    assert plan["ok"] is False, plan
    assert plan["reason"] == "第 1 列还有 1 个节点，请先挪走或删掉", plan["reason"]

    delete = {button["id"]: button for button in case["before"]["cols"]
              if "-delete-" in button["id"]}
    assert delete["script-editor-col-delete-0"]["disabled"] is True, delete
    assert delete["script-editor-col-delete-0"]["title"] == (
        "第 1 列还有 1 个节点，请先挪走或删掉"
    ), delete["script-editor-col-delete-0"]


def test_deleting_an_empty_column_pulls_the_right_side_back(editor_probe: dict) -> None:
    """删空列：`grid.cols − 1`、右侧节点 `col − 1`、`from_col 2 → 1`，边仍在。"""
    case = editor_probe["gridTrack"]["deleteColEmpty"]
    assert len(case["puts"]) == 1, case["puts"]
    entity = case["entity"]
    assert entity["grid"] == {"rows": 1, "cols": 2}, entity["grid"]
    assert [node["col"] for node in entity["nodes"]] == [0, 1]
    assert [scale["from_col"] for scale in entity["default_scaling"]] == [0, 1]
    assert entity["edges"] == [{"from": "a", "to": "b"}], entity["edges"]


def test_deleting_the_last_row_is_refused_and_greyed_out(editor_probe: dict) -> None:
    """网格至少要留 1 行：只剩一行时删除键置灰，纯函数同样拒绝（不发 PUT）。"""
    case = editor_probe["gridTrack"]["deleteLastRow"]
    assert case["puts"] == [], case["puts"]
    assert case["plan"]["ok"] is False, case["plan"]
    assert case["plan"]["reason"] == "只剩最后一行，删不了（网格至少要留 1 行）", case["plan"]
    delete = [button for button in case["before"]["rows"] if "-delete-" in button["id"]]
    assert [button["disabled"] for button in delete] == [True], delete


def test_deleting_an_empty_row_pulls_the_bottom_up(editor_probe: dict) -> None:
    case = editor_probe["gridTrack"]["deleteRowEmpty"]
    assert len(case["puts"]) == 1, case["puts"]
    entity = case["entity"]
    assert entity["grid"] == {"rows": 2, "cols": 1}, entity["grid"]
    assert [node["row"] for node in entity["nodes"]] == [0, 1]


def test_the_shifted_layer_lands_through_the_real_endpoint(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """变换出来的整份大节交给**真的**端点：落盘后再读回，坐标与曲线一个不丢。"""
    put_library(registry, library(), revision_of(registry))
    entity = editor_probe["gridTrack"]["insertCol"]["entity"]
    status, body = _put_layer(registry, entity)
    assert status == 200, body
    assert body["errors"] == [], body["errors"]

    status, body = call(registry, "GET", "/api/script-library/scripts/save/layers/s1")
    assert status == 200, body
    assert body["entity"]["grid"] == {"rows": 3, "cols": 4}, body["entity"]["grid"]
    cols = {node["id"]: node["col"] for node in body["entity"]["nodes"]}
    assert cols["event"] == 2 and cols["exit"] == 3, cols
    assert [scale["from_col"] for scale in body["entity"]["default_scaling"]] == [0, 3]


# ---------------------------------------------------------------------------
# K. 房间奖惩与敌人模板三属性（script-batch-2 票 01 §B / §C）
# ---------------------------------------------------------------------------


def test_a_room_round_trips_its_completion_and_failure_rewards(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """完成时 / 失败时两份奖惩走**同一套**效果编辑器：表单 → 收集 → 真端点 → 读回。"""
    entity = editor_probe["roomRewards"]
    assert entity["on_clear"] == [{"kind": "set_flags", "flags": ["flag.room_done"]}], entity
    assert entity["on_fail"] == [
        {"kind": "coins", "amount": -2},
        {"kind": "morale", "delta": -1},
    ], entity

    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, body = call(
        registry,
        "PUT",
        "/api/script-library/rooms/room.event",
        {"expected_revision": body["revision"], "entity": entity},
    )
    assert status == 200, body
    assert body["errors"] == [], body["errors"]

    status, body = call(registry, "GET", "/api/script-library/rooms/room.event")
    assert status == 200, body
    assert body["entity"]["on_clear"] == entity["on_clear"], body["entity"]
    assert body["entity"]["on_fail"] == entity["on_fail"], body["entity"]


def test_a_shop_room_keeps_an_on_fail_it_was_already_carrying(
    editor_probe: dict,
) -> None:
    """非战斗房的"失败时奖惩"整段**置灰**（票面口径），但收集口不许把它的字吃掉。

    置灰 = `disabled`，不是隐藏；从草稿铺出的行在收集时原样回来（作者写的字不静默消失）。
    """
    entity = editor_probe["shopRewards"]
    assert entity["kind"] == "shop", entity
    assert entity["on_fail"] == [{"kind": "coins", "amount": 4}], entity


def test_a_template_round_trips_its_kingdom_gender_and_armor(
    registry, runs_dir: Path, editor_probe: dict
) -> None:
    """势力 / 性别 / 初始护甲：表单三个控件 → 收集 → 真端点 → 读回，三样都在。"""
    entity = editor_probe["templateAttrs"]
    assert (entity["kingdom"], entity["gender"], entity["armor"]) == ("shu", "female", 3), entity

    status, body = put_library(registry, library(), revision_of(registry))
    assert status == 200, body
    status, body = call(
        registry,
        "PUT",
        "/api/script-library/templates/tpl.grunt",
        {"expected_revision": body["revision"], "entity": entity},
    )
    assert status == 200, body
    assert body["errors"] == [], body["errors"]

    status, body = call(registry, "GET", "/api/script-library/templates/tpl.grunt")
    assert status == 200, body
    got = body["entity"]
    assert (got["kingdom"], got["gender"], got["armor"]) == ("shu", "female", 3), got

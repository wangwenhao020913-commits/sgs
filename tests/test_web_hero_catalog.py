"""武将目录端点（M7 打磨批后续）：``GET /api/hero-catalog`` 的收录口径与只读保证。

判据全部落在**数据面的真实产出**上（``load_hero_tables``），不抄一份 122 名的固定名单：

- 收录判据 = **全部武将表的每一名武将**（跨表摊平），**不看** ``enabled``——剧本 ``roster``
  的语义校验判的就是「跨全部武将表、不看 enabled」（``script_library.unknown_hero``），
  编辑器不能比校验更窄；内置剧本「讨伐黄巾军」的 roster 里就有未启用的 ``nengren``，
  而 ``/api/heroes``（启用并集）点不到它；
- 每行必有 ``id`` / ``name`` / ``true_name`` / ``kingdom`` / ``version`` / ``enabled``；
  ``hp`` 缺省补成 ``hp_max``（与 ``/api/heroes`` 同口径）；
- 顺序稳定（连续两次调用逐项相同，= 表声明序 → 表内数据顺序）；
- 端点只读：GET 之后 ``runs/`` 里一个文件都不多、不少。
"""

from __future__ import annotations

import io as _io
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import load_hero_tables  # noqa: E402
from sgs_web.hero_catalog import hero_catalog_rows  # noqa: E402


def _table_heroes() -> list:
    """测试侧独立从武将表派生（不复用被测模块的任何私有集合）。"""
    return [hero for table in load_hero_tables() for hero in table.heroes]


def test_the_catalog_is_every_hero_in_every_table_in_table_order() -> None:
    rows = hero_catalog_rows()
    heroes = _table_heroes()

    assert [row["id"] for row in rows] == [hero.id for hero in heroes], (
        "收录顺序 = 武将表声明序 → 表内数据顺序（跨全部武将表）"
    )
    assert len(rows) == len(heroes)
    assert len({row["id"] for row in rows}) == len(rows), "id 唯一"
    for row in rows:
        assert row["name"] and row["true_name"], f"名字 / 真名不许空：{row}"
        assert row["kingdom"] and row["version"], f"势力 / 版本不许空：{row}"
        assert isinstance(row["enabled"], bool)
        assert row["hp"] <= row["hp_max"], f"初始体力不该超过上限：{row}"
        assert row["hp"] >= 1


def test_the_catalog_does_not_filter_on_enabled() -> None:
    """**不看** ``enabled``：未启用的武将也在目录里（否则编辑器比库校验更窄）。

    内置剧本「讨伐黄巾军」的 roster 里就有 ``nengren``（能人志士，数据面 ``enabled=False``）；
    它是"这条口径真的有人用"的证据，不是一个巧合的计数。
    """
    rows = hero_catalog_rows()
    disabled = [row["id"] for row in rows if row["enabled"] is False]
    assert disabled, "数据面至少有一名未启用武将（enabled=False）；不能按 enabled 过滤"
    assert "nengren" in disabled, (
        "内置剧本的初始角色候选里就点名了未启用的 nengren——目录少它就是功能退步"
    )
    assert "nengren" in {row["id"] for row in rows}


def test_the_catalog_rows_are_stable_across_calls() -> None:
    first = hero_catalog_rows()
    second = hero_catalog_rows()
    assert json.dumps(first, ensure_ascii=False) == json.dumps(second, ensure_ascii=False), (
        "只读、纯函数式拼装：同一进程内连续两次必然是同一份"
    )


def _handler_socket(raw: bytes):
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
    """把一条 GET 交给**真的** ``serve._Handler``（与 ``test_web_skill_catalog`` 同一条缝）。"""
    from sgs_web.serve import _Handler

    raw = (f"GET {path} HTTP/1.1\r\nHost: test\r\n\r\n").encode("ascii")
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry})
    socket = _handler_socket(raw)
    handler_cls(socket, ("127.0.0.1", 0), None)
    response = socket._writer.getvalue()
    header, _, body = response.partition(b"\r\n\r\n")
    status = int(header.split(b" ", 2)[1])
    return status, json.loads(body.decode("utf-8"))


def test_the_catalog_endpoint_is_a_read_only_get(tmp_path: Path) -> None:
    from sgs_web.serve import GameRegistry

    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    registry = GameRegistry(runs_dir=runs_dir)
    before = sorted(path.name for path in runs_dir.iterdir())

    status, body = _get(registry, "/api/hero-catalog")
    assert status == 200
    assert body["heroes"] == hero_catalog_rows(), "端点下发的就是 hero_catalog_rows() 原样"

    after = sorted(path.name for path in runs_dir.iterdir())
    assert after == before, f"GET 不许写盘：{before} → {after}"
    assert not list(runs_dir.rglob("*.tmp")), "GET 不许留下临时文件"

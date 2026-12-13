"""私有瞬时提示的接入层下发（mo-caozhi 票 01 / FW02 / F1）。

口径（票面 §2.2 / §2.2.1）：

- 会话载荷多一个 ``notices`` 键，条目形状
  ``{seq, notice_id, seat, wanted, taken, zones}``——引擎只给事实，**文案在前端**；
- **服务端按观察视角过滤**（不广播）：只下发 ``seat == human_seat`` 的那几条；
  没有人类查看者（``viewer is None``）⇒ 一条都不发；
- 游标与其余派生通道**同一个** ``after``：``after`` 取某条的 ``seq`` ⇒ 再取为空；
- 它**不进记录流**（不改变 47 条金录像、不进事件流日志、不阻塞提交）。

主用例走**真会话**（``GameRegistry.create`` + ``view``）；隐私 / 兜底那几条喂真引擎的
只增缓冲进同一个投影函数（``CODING_STANDARDS.md`` §6：读取方断言走真实产出路径）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from sgs.engine import dump_journal  # noqa: E402
from sgs_web.projection import notices_after  # noqa: E402
from sgs_web.serve import GameRegistry  # noqa: E402

SEED = 10


def _session():
    """两座位真会话：人类座位 + 一个 AI 座位（与 ``test_web_damage_events`` 同口径）。"""
    registry = GameRegistry(runs_dir="/tmp/unused")
    session = registry.create(
        {"player_count": 2, "ai": "random", "seed": SEED, "timeout_seconds": None}
    )
    return registry, session


def _view(registry, session, *, after: int = -1):
    return registry.view(session, after=after, logs_after=0)


# ---------------------------------------------------------------------------
# 真会话：载荷多一个 notices 键，且只给本人
# ---------------------------------------------------------------------------


def test_a_real_session_payload_carries_the_notices_key():
    """键恒在（开局一条都没有 ⇒ 空列表），前端不用判 ``undefined``。"""
    registry, session = _session()
    body = _view(registry, session)
    assert "notices" in body, "会话载荷必须有这个键（前端按它放私有提示）"
    assert body["notices"] == [], "开局还没有任何「指定牌不足」"


def test_only_the_recipient_receives_the_private_notice():
    """**服务端过滤**：给别的座位记的那条，人类座位一条都收不到。"""
    registry, session = _session()
    human = int(session.human_seat)
    other = 1 - human
    engine = session.engine
    engine.note_card_shortfall(seat=other, wanted=1, taken=0, zones=["deck"])
    engine.note_card_shortfall(seat=human, wanted=2, taken=1, zones=["deck", "discard"])

    body = _view(registry, session)
    notices = body["notices"]
    assert len(notices) == 1, f"旁观者收不到、本人只收自己那条，实际：{notices}"
    notice = notices[0]
    assert set(notice) == {"seq", "notice_id", "seat", "wanted", "taken", "zones"}, (
        f"形状必须稳定（前端按 notice_id 去重）：{notice}"
    )
    assert notice["seat"] == human, "只下发 human_seat 那一份"
    assert (notice["wanted"], notice["taken"]) == (2, 1)
    assert notice["zones"] == ["deck", "discard"], "区域名按请求次序原样透传"


def test_the_cursor_is_the_same_one_as_the_records_batch():
    """``after`` 游标语义：取过一条之后，用它自己的 ``seq`` 再取就是空。"""
    registry, session = _session()
    human = int(session.human_seat)
    session.engine.note_card_shortfall(seat=human, wanted=1, taken=0)
    first = _view(registry, session)
    notice = first["notices"][0]

    again = _view(registry, session, after=notice["seq"])
    assert again["notices"] == [], "同一条不允许重复下发（轮询不重放红字）"
    assert again["cursor"] == first["cursor"], "派生通道不推游标"


def test_the_notice_channel_does_not_change_the_record_stream():
    """硬约束：它不往记录流里加一条，金录像 / 存档形状因此一字不变。"""
    registry, session = _session()
    human = int(session.human_seat)
    session.engine.note_card_shortfall(seat=human, wanted=1, taken=0)
    body = _view(registry, session)
    assert body["notices"], "先确认这一批里真的有反馈"
    assert all(record.get("kind") not in {"notice", "card_notice"} for record in body["records"]), (
        "私有反馈不是记录流的一条记录（进了就会改 47 条金录像的字节，还会广播给旁观者）"
    )
    lines = dump_journal(session.engine.records).splitlines()
    assert lines and all(json.loads(line) for line in lines), "记录流仍是可解析的 canonical JSONL"


# ---------------------------------------------------------------------------
# 投影函数本身：视角 / 无查看者 / 越界 / 上界
# ---------------------------------------------------------------------------


def test_no_human_viewer_means_no_notices():
    """``viewer is None`` = 没有应得者要看：私有通道宁可空，也不退化成广播。"""
    registry, session = _session()
    session.engine.note_card_shortfall(seat=0, wanted=1, taken=0)
    assert (
        notices_after(
            session.engine.records,
            after=-1,
            state=session.engine.state,
            notices=session.engine.card_notices,
            viewer=None,
        )
        == []
    ), "没有查看者时一条都不发"


def test_a_bystander_seat_sees_nothing_from_the_projection():
    """投影层同一条判据（不依赖会话）：非接收者查不出任何条目。"""
    registry, session = _session()
    session.engine.note_card_shortfall(seat=0, wanted=1, taken=0)
    kwargs = dict(
        after=-1,
        state=session.engine.state,
        notices=session.engine.card_notices,
    )
    assert notices_after(session.engine.records, viewer=0, **kwargs), "接收者本人查得到"
    assert notices_after(session.engine.records, viewer=1, **kwargs) == [], (
        "旁观者查不到——这条提示是私有的"
    )

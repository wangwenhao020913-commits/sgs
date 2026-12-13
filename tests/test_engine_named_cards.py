"""指定牌的统一请求与私有不足反馈（mo-caozhi 票 01 / FW02；F1）。

口径（票面 §2.2 / §2.2.1 逐条）：

- ``Engine.request_named_cards`` 是「从共享区里按牌名（可再按花色）取若干张」的**唯一**
  入口：按 ``zones`` 的次序逐张检索、先牌堆后缺额弃牌堆、返回**实际成功**的那几张，
  取不满不抛错；
- 「区域中指定牌不足，获取失败」是**请求级**的一条私有反馈（不是每区一条）：实得 < 要求
  才发，``seat`` = 接收者、``notice_id`` = 单调唯一号；
- 七个既有调用点 + 【黍离】两段 + 幽思境奖励都走这一个入口（来源扫描钉住"不再直调原语"）；
- 两个原语的签名与随机序一个字都不改（47 条金录像逐字节不变由 ``check_goldens.sh`` 守，
  随机序的等价性由 ``tests/test_deck_search.py`` 的既有判据守）。

本文件只跑**真引擎**（``build_state`` + ``Engine.from_state``），不起会话；
接入层按视角过滤那半在 ``tests/test_web_notices.py``。
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (REPO_ROOT / "src", REPO_ROOT / "tests"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import pytest  # noqa: E402

from sgs.data import load_content_pack  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.state import NamedCardRequest, Zone  # noqa: E402

from support import SeatSpec, build_state  # noqa: E402

PACK = load_content_pack(deck_profile="standard_108")

SLASH = "杀"
"""单测用的牌面名（牌堆里多种花色都有，便于做"同名牌不同花色"的收窄判据）。"""


_NAMES_BY_TYPE = {card_type.id: card_type.name for card_type in PACK.card_types}
"""牌型 id → 牌面名（``DeckCard`` 只带牌型 id；``CardRef.name`` 由它派生）。"""


def _ids_named(name: str, *, suit: str | None = None) -> list[int]:
    """数据表序里牌面名（可再按花色收窄）命中的全部 ``card_id``。"""
    found = [
        index
        for index, card in enumerate(PACK.deck.cards)
        if _NAMES_BY_TYPE[card.type] == name
        and (suit is None or str(getattr(card.suit, "value", card.suit)) == suit)
    ]
    assert found, f"内容包里没有 {name}/{suit} 的实体牌"
    return found


def _engine(*, deck=(), discard=(), hand=(), seats: int = 2) -> Engine:
    """两座位的最小引擎：牌堆 / 弃牌堆 / 0 号位手牌都按给到的 ``card_id`` 摆好。"""
    specs = [SeatSpec(hand=tuple(hand) if seat == 0 else ()) for seat in range(seats)]
    state = build_state(pack=PACK, seats=specs, deck=tuple(deck), discard=tuple(discard))
    return Engine.from_state(state, seed=7)


def _request(engine: Engine, **kwargs) -> tuple[int, ...]:
    """发一次请求，返回实得牌 id（便于断言"拿到了哪几张"）。"""
    kwargs.setdefault("to_seat", 0)
    taken = engine.request_named_cards(None, NamedCardRequest(**kwargs))
    return tuple(card.card_id for card in taken)


# ---------------------------------------------------------------------------
# 1) 请求本身的语义：区域次序 / 张数 / 缺额 / 空请求
# ---------------------------------------------------------------------------


def test_the_request_takes_up_to_count_from_the_deck_then_tops_up_from_the_discard():
    """牌堆优先、缺额由弃牌堆补 —— 顺序与用户 Q15 = B 的既有口径逐字相同。"""
    deck_slash, other_slash = _ids_named(SLASH)[:2]
    engine = _engine(deck=(deck_slash,), discard=(other_slash,))
    taken = _request(engine, names=(SLASH,), count=2)
    assert taken == (deck_slash, other_slash), (
        "先牌堆那一张、再弃牌堆补一张（不是先弃牌堆、也不是一次搬两张）"
    )
    assert list(engine.state.player(0).hand) == [deck_slash, other_slash]
    assert engine.state.deck == [] and engine.state.discard == []
    assert engine.card_notices == (), "取满了就不该有不足反馈"


def test_the_request_returns_only_what_it_got_and_never_raises():
    """两堆都没有 ⇒ 空元组、**不抛错**（牌不够是合法局面，不是编程错误）。"""
    engine = _engine(deck=(), discard=())
    taken = engine.request_named_cards(
        None, NamedCardRequest(names=(SLASH,), count=2, to_seat=0)
    )
    assert taken == ()
    assert engine.state.player(0).hand == []


def test_an_empty_request_is_a_no_op_and_sends_no_notice():
    """``count <= 0`` 或空 ``names`` ⇒ 空请求：不检索、不发反馈（不是"要了 0 张失败"）。"""
    slash = _ids_named(SLASH)[0]
    engine = _engine(deck=(slash,))
    assert _request(engine, names=(SLASH,), count=0) == ()
    assert _request(engine, names=(), count=2) == ()
    assert engine.card_notices == ()
    assert engine.state.deck == [slash], "空请求一张都不许动"


def test_a_deck_only_request_never_touches_the_discard_pile():
    """只给 ``(DECK,)`` 的技能不许因为统一入口而拿到弃牌堆兜底（票面 §2.2.1「不许」）。"""
    slash = _ids_named(SLASH)[0]
    engine = _engine(deck=(), discard=(slash,))
    assert _request(engine, names=(SLASH,), zones=(Zone.DECK,)) == ()
    assert engine.state.discard == [slash], "弃牌堆里那张必须原样留着"
    assert len(engine.card_notices) == 1, "取不到要有且只有一条不足反馈"


def test_the_suit_filter_applies_to_the_discard_zone_too():
    """花色白名单在两个区**同一条**闸门：只给 ``(DISCARD,)`` 也收窄。

    旧形状下弃牌堆侧的原语**没有**花色形参，技能层只能先按牌名绕（同一牌名有两种花色时
    会整名不收，从而少拿牌）；FW02 把这条判据补在请求对象里。
    """
    heart, spade = _ids_named(SLASH, suit="heart")[0], _ids_named(SLASH, suit="spade")[0]
    engine = _engine(discard=(spade, heart))
    taken = _request(engine, names=(SLASH,), suits=("heart",), zones=(Zone.DISCARD,))
    assert taken == (heart,), "弃牌堆里有♠杀也不许拿（弃♣就只能取♣的同一条口径）"
    assert engine.state.discard == [spade]


def test_a_non_shared_zone_is_a_programming_error():
    """手牌 / 装备 / 判定区不是"共享区检索"的对象：显式拒绝，不静默返回空。"""
    engine = _engine()
    with pytest.raises(ValueError, match="不支持"):
        engine.request_named_cards(
            None, NamedCardRequest(names=(SLASH,), zones=(Zone.HAND,), to_seat=0)
        )


# ---------------------------------------------------------------------------
# 2) 私有不足反馈：请求级一条 / 接收者 / 唯一号
# ---------------------------------------------------------------------------


def test_a_partial_request_emits_exactly_one_notice_for_the_whole_request():
    """要 2 拿 1 ⇒ **恰好一条**（请求级判据，不是每区一条）。"""
    slash = _ids_named(SLASH)[0]
    engine = _engine(deck=(slash,), discard=())
    taken = _request(engine, names=(SLASH,), count=2)
    assert taken == (slash,)
    assert len(engine.card_notices) == 1, "两个区都查过，但反馈只有一条"
    notice = engine.card_notices[0]
    assert (notice.wanted, notice.taken) == (2, 1)
    assert notice.seat == 0
    assert notice.zones == ("deck", "discard"), "区域名按请求的次序记（排障 / 测试读数）"


def test_a_complete_request_emits_no_notice():
    slash = _ids_named(SLASH)[0]
    engine = _engine(deck=(slash,))
    assert _request(engine, names=(SLASH,), count=1) == (slash,)
    assert engine.card_notices == ()


def test_the_notice_carries_the_recipient_not_the_actor():
    """双怀那一路的接收者是**目标**：``to_seat`` 是谁，反馈就归谁。"""
    engine = _engine(deck=(), discard=())
    engine.request_named_cards(None, NamedCardRequest(names=("桃",), to_seat=1))
    engine.request_named_cards(None, NamedCardRequest(names=("桃",), to_seat=1))
    assert [notice.seat for notice in engine.card_notices] == [1, 1]
    assert [notice.notice_id for notice in engine.card_notices] == [1, 2], (
        "notice_id 单调、请求级唯一（客户端按它去重）"
    )


def test_the_notice_is_anchored_on_the_last_record_seq():
    """锚点与其余派生通道同一套游标：发这条时最后一条记录的 ``seq``。"""
    engine = _engine(deck=(), discard=())
    engine.request_named_cards(None, NamedCardRequest(names=("桃",), to_seat=0))
    anchored = [record.seq for record in engine.records if hasattr(record, "seq")]
    assert engine.card_notices[0].seq == (anchored[-1] if anchored else 0), (
        "锚点 = 发这条时最后一条记录的 seq（与 skill_events / damage_events 同一口径）"
    )


# ---------------------------------------------------------------------------
# 3) 迁移面：九个技能侧调用点都走这一个入口（来源扫描）
# ---------------------------------------------------------------------------

_SITES = (
    ("sgs.skills.use_after", "_qinzheng", "骆统【勤政】"),
    ("sgs.skills.hero_mou_gong_zhi", "_yangshi", "谋田豫【扬师】"),
    ("sgs.skills.hero_mou_gong_neng", "_mou_deng_slash", "谋邓艾选项 2"),
    ("sgs.skills.hero_bingshi", "_shuanghuai_effect", "鲍信【双怀】"),
    ("sgs.skills.hero_jiangxing", "_jinfan_gain", "蒋琬【锦帆】③"),
    ("sgs.skills.active", "_qianxun_gain_effect", "【谦冲】"),
    ("sgs.skills.hero_yijiang_2011", "_jiushi_gain_trick", "【酒诗】两级"),
    ("sgs.skills.hero_mo_caozhi", "_shuli_take_two", "魔曹植【黍离】①"),
    ("sgs.skills.hero_mo_caozhi", "_shuli_take_chouli", "魔曹植【黍离】②"),
)
"""票面点名的七个既有调用点 + 本票新增的两段（黍离① / ②）。"""


@pytest.mark.parametrize(("module_name", "function_name", "label"), _SITES)
def test_every_site_goes_through_the_one_request_entry(
    module_name: str, function_name: str, label: str
) -> None:
    """每处**恰好一次** ``request_named_cards``，且不再直调两个单张原语。

    不是"看名字像"：这条钉的是票面 §2.2.1 步骤 5 的迁移面——旧形状下这九处各自拼
    "先牌堆、没有才弃牌堆"或"逐张循环"，不足反馈也就各自为零。统一之后"不足"只有一个
    发源地（引擎的请求收口），这九处只声明"区域 / 张数 / 花色 / 接收者"。
    """
    import importlib

    module = importlib.import_module(module_name)
    source = inspect.getsource(getattr(module, function_name))
    assert source.count("request_named_cards(") == 1, (
        f"{label}（{module_name}.{function_name}）必须只发**一次**请求"
    )
    for raw in ("host.take_named_card_from_deck(", "host.take_named_card_from_discard("):
        assert raw not in source, f"{label} 还在直调 {raw}（FW02 的迁移面）"

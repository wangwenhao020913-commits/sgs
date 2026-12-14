"""M5-09a / 09c：人类座位载荷的**不泄露**判据（spec §6 A3）。

落点 = 接入层唯一过滤点（``sgs_web.projection``）：人类座位收到的**快照 / 挂起询问**
里，对手只有手牌**数量**、身份按「本人 / 主公 / 已亮明 / 阵亡」可见、牌堆只有数量；
【火攻】亮出的那张是公开信息，但目标**未亮出的手牌**不外泄，且亮牌不写任何「已知」
持久状态。

三条面（09a 补前两条，09c 补第三条）：

1. 真跑一局 **160 张 / 8 人**，逐次询问检查快照与挂起载荷（不是只看终局那一次）；
2. 构造局面里放一张【火攻】+ 目标两张手牌（只亮一张），逐条检查亮牌 / 弃牌两步；
3. **日志 / 记录流**（09c）：``card_move`` 的牌面按区域可见性裁剪——他人摸牌 / 隐藏
   手牌移动只给数量（``card_count``），公开区与自己的移动照发牌面；``show``（票 02
   前是 ``card_reveal`` / ``deck_reveal``）仍公开。同一局也是「他人摸到的牌面」既有的
   泄露面（09a 当时没查）。

M6 票 20 把**新增的 delta 类型**（标签增删）补进逐类判据表，并给**武将牌上的牌区**
（HERO 区域）补一条区域行：区可见性按 ``sgs_web.visibility.hero_zone_ref_visible``
回答——**宿主本人 ∨ 声明了 ``hand_equivalent_zone`` 的公开区**（星甘宁票 02 的 Q5A /
Q7=B；``PlacementDecl.visibility`` 仍不读，「谦逊」的显示不变），不是"HERO 一律隐藏"。

口径与 M4 的 ``test_the_snapshot_never_exposes_other_hands_or_hidden_identity`` 同源，
只是 M5 把「逐次询问」「火攻亮牌」「日志记录」三维补满。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src", REPO_ROOT / "tests"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import Identity, RuleConfig, load_content_pack  # noqa: E402
from sgs.engine import (  # noqa: E402
    CardEventRecord,
    CardsCreatedRecord,
    CardMoveRecord,
    ArmorChangeRecord,
    ChargePointRecord,
    CardRevealRecord,
    DeckRevealRecord,
    PindianRecord,
    ChainedChangeRecord,
    FlippedChangeRecord,
    DeckShuffleRecord,
    CardShortfallNotice,
    Engine,
    HandSwapRecord,
    HpChangeRecord,
    HpMaxChangeRecord,
    IdentityDealRecord,
    IdentityRevealRecord,
    MarkerChangeRecord,
    SkillGainRecord,
    SkillLoseRecord,
    SkillLevelChangeRecord,
    SkillSuppressRecord,
    ShowEventRecord,
    TagAddRecord,
    TagRemoveRecord,
    TurnChangeRecord,
    WineChangeRecord,
    record_json,
)
from sgs.state import (  # noqa: E402
    ActivateSkill,
    CardRef,
    EndPhase,
    MoveReason,
    Pass,
    Phase,
    QueryKind,
    SelectCards,
    SelectOption,
    SourceRef,
    UseCard,
    Zone,
    ZoneRef,
)
from sgs_web.projection import (  # noqa: E402
    notices_after,
    pending_payload,
    visible_record,
    visible_snapshot,
)
from sgs_web.serve import GameRegistry  # noqa: E402
from sgs_web.session import Session  # noqa: E402

from support import SeatSpec, build_state, cards_of_type  # noqa: E402

PACK = load_content_pack(deck_profile="standard_ex_160")
"""160 张档：不泄露判据要在含 11 张新牌的档位上成立。"""

EIGHT_SEED = 20261013
"""8 人 160 张、heuristic 对局的不泄露检查种子（初版取 ``20261012``）。

**池敏感固定种子**：加武将会挪动发牌 ⇒ 旧种子走到多少个询问会变。默认池 109 → 110
（SP武将组1）之后 ``20261012`` 只走到 9 次询问、低于"样本不少于 10"的下限，故 2026-11-18
换成同形状的 ``20261013``（三个吃这个种子的用例同日实跑全过）。再换池时先跑
``.scratch/sp1-sunshangxiang-maliang/find_leak_seed.py`` 那一类小工具挑种子。"""


def _assert_player_payload(
    player: dict, *, human_seat: int, allow_revealed: bool = False
) -> None:
    """一个座位在快照 / 挂起视角里的公开面（唯一读点 = 投影输出）。"""
    seat = player["seat"]
    if seat == human_seat:
        assert player["identity"] not in (None, ""), "本人身份必须可见"
        return
    assert "self_hand" not in player, f"对手手牌牌面泄露：{player}"
    assert "hand" not in player and "hand_cards" not in player
    assert isinstance(player.get("hand_count"), int), "对手手牌只给数量"
    assert "known" not in player and "revealed_cards" not in player, (
        f"手牌区出现「已知」持久状态：{player}"
    )
    if not player["alive"]:
        assert player["identity"] is not None, "阵亡者的身份应亮明"
    elif player["identity"] == "lord":
        pass  # 主公身份公开
    elif not allow_revealed:
        assert player["identity"] is None, f"存活非主公的身份泄露：{player}"


def _assert_snapshot(
    snapshot: dict, *, human_seat: int, allow_revealed: bool = False
) -> None:
    assert snapshot["seat"] == human_seat
    assert isinstance(snapshot.get("self_hand"), list), "本人手牌必须可见"
    me = next(
        player for player in snapshot["players"] if player["seat"] == human_seat
    )
    assert me["hand_count"] == len(snapshot["self_hand"])
    assert isinstance(snapshot.get("deck_count"), int), "牌堆只给数量"
    assert "deck" not in snapshot and "deck_cards" not in snapshot, "牌堆顺序 / 牌面泄露"
    for player in snapshot["players"]:
        _assert_player_payload(
            player, human_seat=human_seat, allow_revealed=allow_revealed
        )


def _human_action(query) -> object:
    """最小合法应答（与 web_client 的"原始取第一条候选"同姿态）。"""
    if query.kind == QueryKind.PLAY_PHASE:
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


def test_the_human_payload_of_a_full_160_game_never_leaks_hands_identities_or_deck() -> None:
    """逐次询问检查：160 张 8 人局的每一次快照 / 挂起载荷都不泄露。

    五谷逐目标暂停（table-ux-overhaul 票 19）的**空窗**里没有询问载荷可查，但快照仍在
    ⇒ 那几步照样过 ``_assert_snapshot``（"每一次"不因没有询问而跳过证据）。
    """
    session = Session(
        seed=EIGHT_SEED,
        player_count=8,
        ai="heuristic",
        human_seat=0,
        timeout_seconds=None,
        pack=PACK,
    )
    checks = 0
    steps = 0
    lord_seen = False
    while not session.finished:
        steps += 1
        assert steps < 10_000, "挂起驱动没有推进（活锁）"
        query = session.pending
        if query is None:
            # 五谷逐目标暂停（table-ux-overhaul 票 19）：没有挂起是**合法**态（结算还没跑完），
            # 真客户端这时再取一次增量；这里再驱动一次。**快照照样要查**（载荷不存在，但
            # 下发面还在）。
            _assert_snapshot(visible_snapshot(session), human_seat=session.human_seat)
            session.drive()
            continue
        snapshot = visible_snapshot(session)
        _assert_snapshot(snapshot, human_seat=session.human_seat)
        payload = pending_payload(session)
        assert payload is not None
        inner = payload.get("view") or {}
        if inner.get("players"):
            for player in inner["players"]:
                _assert_player_payload(player, human_seat=session.human_seat)
        lord_seen = lord_seen or any(
            player["identity"] == "lord" for player in snapshot["players"]
        )
        checks += 1
        session.submit_answer(_human_action(query))

    # yijiang-2014-round3 票 01/03：默认池 +2 将后本 seed 的发将变了 ⇒ 这一局只走到 10 次
    # 询问（每次询问都查快照 + 挂起载荷 + 全部座位，仍是几十个检查点）。下限保留 10。
    assert checks >= 10, f"这一局只检查了 {checks} 次询问——样本太少，判据不可信"
    assert lord_seen, "8 人身份局必须能看到主公身份（否则身份可见性判据是空转）"
    final = visible_snapshot(session)
    # 终局亮身份是**产品行为**（2026-11-23 用户口径，`tools/sgs_web/projection.py` 的
    # "引擎 finished 之后才补"）：终局快照可以带全场身份，局中逐次询问仍不许（上面的循环）。
    assert session.engine.finished
    _assert_snapshot(final, human_seat=session.human_seat, allow_revealed=True)
    assert session.engine.records[-1].kind == "game_end"


# ---------------------------------------------------------------------------
# 日志 / 记录流：隐藏区 card_move 只给数量（M5-09c / spec §6 A3）
# ---------------------------------------------------------------------------

LOG_PUBLIC_ZONES = frozenset({"discard", "processing", "equip", "judge"})
"""A3 的公开区闭集。测试侧独立写一份判据，不复用实现里的 helper——否则断言在自证。"""


def _card_move_visible_to(card_move: dict, viewer: int) -> bool:
    """一张牌移动的牌面**是否该**对 ``viewer`` 可见（spec §6 A3 的判据，独立写一遍）。"""
    source = card_move["from_zone"]
    target = card_move["to_zone"]
    # 武将牌上的牌（M6 票 10 / huo-shenzhugeliang 票 01，星甘宁票 02 加开口）：宿主本人看得见
    # 自己的「星」/【谦逊】的牌；**声明了 ``hand_equivalent_zone`` 的公开区**（「铃」）对所有人
    # 公开（Q5A / Q7=B），其余人只拿张数。这一档**优先于**"公开区"（服务端 `cards_visible`
    # 的先手分支：只要移动任一侧是 hero，就按区引用判，不再让"来源/去向是公开区"绕开裁剪）。
    # 公开那一档读**服务端盖的显示事实** ``hand_equivalent``（`projection._decorate_hero_zone_refs`
    # 按 `is_public_hero_zone` 判），而不是在本函数里再抄一份技能名单。
    if source["zone"] == "hero" or target["zone"] == "hero":
        hero_ref = target if target["zone"] == "hero" else source
        if hero_ref.get("seat") == viewer:
            return True
        return hero_ref.get("hand_equivalent") is True
    if source["zone"] in LOG_PUBLIC_ZONES or target["zone"] in LOG_PUBLIC_ZONES:
        return True
    if target["zone"] == "hand" and target.get("seat") == viewer:
        return True
    if source["zone"] == "hand" and source.get("seat") == viewer:
        return True
    return False


def _assert_card_faces_absent(payload: dict, cards: tuple[dict, ...]) -> None:
    """脱敏形态：``cards`` 为空 + ``card_count``，且下发字节里没有牌面字段。"""
    assert payload["cards"] == [], f"隐藏区牌面泄露：{payload}"
    assert payload.get("card_count") == len(cards), (
        f"脱敏后必须给出张数（应有 {len(cards)} 张）：{payload}"
    )
    text = json.dumps(payload, ensure_ascii=False)
    for key in ("card_id", "name", "suit", "rank"):
        assert f'"{key}"' not in text, f"脱敏记录仍带牌面字段 {key}：{payload}"


def test_the_human_log_records_never_name_hidden_card_moves_in_a_full_160_game() -> None:
    """逐次询问检查 160 张 8 人局的**人类日志记录**：隐藏区移动只有数量，没有牌面。

    这是 M5-09a 没查到的那个面：快照 / 挂起载荷当时都裁好了，但 ``visible_record`` 把
    ``CardMoveDelta.cards`` 原样下发——其他座位从牌堆摸到的牌名就在日志里。
    判据按区域：公开区（弃牌堆 / 处理区 / 装备区 / 判定区）照常可见；牌堆 / 手牌这类
    隐藏区只有查看者自己经手的那一侧可见；其余只给数量。
    """
    session = Session(
        seed=EIGHT_SEED,
        player_count=8,
        ai="heuristic",
        human_seat=0,
        timeout_seconds=None,
        pack=PACK,
    )
    human = session.human_seat
    stats = {
        "other_draw": 0,
        "own_draw": 0,
        "public": 0,
        "hidden_hand_to_hand": 0,
        "redacted": 0,
    }
    public_zones_seen: set[str] = set()
    after = -1
    steps = 0
    while True:
        steps += 1
        assert steps < 10_000, "挂起驱动没有推进（活锁）"
        for record in session.records_after(after):
            if getattr(record, "kind", None) != "delta":
                continue
            if getattr(record, "delta_type", None) != "card_move":
                continue
            raw = json.loads(record_json(record))
            payload = visible_record(record, viewer=human)
            assert payload is not None
            cards = tuple(raw.get("cards") or ())
            assert cards, "引擎记录流保持全信息：真实 card_move 必带牌面"
            visible = _card_move_visible_to(raw, human)
            source = raw["from_zone"]
            target = raw["to_zone"]
            if visible:
                assert [card["card_id"] for card in payload["cards"]] == [
                    card["card_id"] for card in cards
                ], f"公开 / 自己经手的移动被误脱敏：{payload}"
                assert payload["cards"][0]["name"] == cards[0]["name"]
                stats["public"] += 1
                public_zones_seen.update(
                    {zone for zone in (source["zone"], target["zone"]) if zone in LOG_PUBLIC_ZONES}
                )
            else:
                _assert_card_faces_absent(payload, cards)
                stats["redacted"] += 1
            if (
                source["zone"] == "deck"
                and target["zone"] == "hand"
                and target.get("seat") != human
            ):
                stats["other_draw"] += 1
                assert not visible, "其他座位从牌堆摸到的牌面泄露"
            if (
                source["zone"] == "deck"
                and target["zone"] == "hand"
                and target.get("seat") == human
            ):
                stats["own_draw"] += 1
                assert visible, "自己的摸牌应当可见"
            if (
                source["zone"] == "hand"
                and target["zone"] == "hand"
                and source.get("seat") != human
                and target.get("seat") != human
            ):
                stats["hidden_hand_to_hand"] += 1
                assert not visible, "他人之间的手牌移动泄露"
        if session.finished:
            break
        query = session.pending
        if query is None:
            session.drive()  # 五谷逐目标暂停（票 19）：没有挂起也要接着驱动
            continue
        after = session.next_cursor(after)
        session.submit_answer(_human_action(query))

    assert stats["other_draw"] >= 1, f"这一局没有他人摸牌样本：{stats}"
    assert stats["own_draw"] >= 1, f"这一局没有自己摸牌样本：{stats}"
    assert stats["hidden_hand_to_hand"] >= 1, f"这一局没有隐藏手牌移动样本：{stats}"
    assert stats["redacted"] >= stats["other_draw"] + stats["hidden_hand_to_hand"]
    assert public_zones_seen == LOG_PUBLIC_ZONES, (
        f"公开区移动没覆盖全（弃牌 / 处理 / 装备 / 判定）：{sorted(public_zones_seen)}"
    )
    assert session.engine.records[-1].kind == "game_end"


def test_the_served_view_payload_filters_hidden_card_moves_for_the_human_seat() -> None:
    """真下发口（``GameRegistry.view``）必须把 ``viewer`` 传给 ``visible_record``。

    只测投影函数不够：``serve.py`` 的调用点漏传 ``session.human_seat`` 时，函数测试照样
    绿、HTTP 日志照样泄露。这里直接读服务端响应体里的 ``records``（与浏览器收到的同形）。
    """
    session = Session(
        seed=EIGHT_SEED,
        player_count=8,
        ai="heuristic",
        human_seat=0,
        timeout_seconds=None,
        pack=PACK,
    )
    steps = 0
    while not session.finished:
        steps += 1
        assert steps < 10_000, "挂起驱动没有推进（活锁）"
        if session.pending is None:
            session.drive()  # 五谷逐目标暂停（票 19）：没有挂起也要接着驱动
            continue
        session.submit_answer(_human_action(session.pending))
    view = GameRegistry().view(session, after=-1, logs_after=0)
    assert view["human_seat"] == session.human_seat
    raw_moves = {
        record.seq: json.loads(record_json(record))
        for record in session.records()
        if getattr(record, "delta_type", None) == "card_move"
    }
    human = session.human_seat
    stats = {"other_draw": 0, "own_draw": 0, "public": 0, "hidden_hand_to_hand": 0}
    for payload in view["records"]:
        if payload.get("kind") != "delta" or payload.get("delta_type") != "card_move":
            continue
        raw = raw_moves[payload["seq"]]
        cards = tuple(raw.get("cards") or ())
        source = raw["from_zone"]
        target = raw["to_zone"]
        visible = _card_move_visible_to(raw, human)
        if not visible:
            _assert_card_faces_absent(payload, cards)
        else:
            assert [card["card_id"] for card in payload["cards"]] == [
                card["card_id"] for card in cards
            ]
        if source["zone"] == "deck" and target["zone"] == "hand" and target.get("seat") != human:
            stats["other_draw"] += 1
            assert not visible
        if source["zone"] == "deck" and target["zone"] == "hand" and target.get("seat") == human:
            stats["own_draw"] += 1
            assert visible
        if (
            source["zone"] == "hand"
            and target["zone"] == "hand"
            and source.get("seat") != human
            and target.get("seat") != human
        ):
            stats["hidden_hand_to_hand"] += 1
            assert not visible
        if (
            source["zone"] in LOG_PUBLIC_ZONES or target["zone"] in LOG_PUBLIC_ZONES
        ) and source["zone"] != "hero" and target["zone"] != "hero":
            stats["public"] += 1
            assert visible
    assert stats["other_draw"] >= 1, f"下发口没有他人摸牌样本：{stats}"
    assert stats["own_draw"] >= 1, f"下发口没有自己摸牌样本：{stats}"
    assert stats["hidden_hand_to_hand"] >= 1, f"下发口没有隐藏手牌移动样本：{stats}"
    assert stats["public"] >= 1, f"下发口没有公开区移动样本：{stats}"

    # 同一下发口的两条新面（M5 retro）：牌堆只给数量、身份只按 A3 可见。
    raw_deltas = {
        record.seq: json.loads(record_json(record))
        for record in session.records()
        if getattr(record, "kind", None) == "delta"
    }
    shuffles = [
        payload
        for payload in view["records"]
        if payload.get("kind") == "delta"
        and payload.get("delta_type") == "deck_shuffle"
    ]
    assert shuffles, "真一局必有洗牌记录（否则牌堆判据是空转）"
    for payload in shuffles:
        raw = raw_deltas[payload["seq"]]
        assert payload["cards"] == [], f"下发口仍带整副牌序：{payload}"
        assert payload["card_count"] == len(raw["cards"]), (
            f"洗牌必须给张数（引擎记录有 {len(raw['cards'])} 张）：{payload}"
        )
        assert payload["from_zone"] == raw["from_zone"]
        assert payload["to_zone"] == raw["to_zone"]
    deals = [
        payload
        for payload in view["records"]
        if payload.get("kind") == "delta"
        and payload.get("delta_type") == "identity_deal"
    ]
    assert len(deals) == session.rule_config.player_count, (
        f"身份发放应逐座一条：{len(deals)} 条"
    )
    for payload in deals:
        seat = payload["seat"]
        if seat == human or payload["identity"] == "lord":
            assert payload["identity"] is not None, f"本人 / 主公身份不该被裁：{payload}"
        else:
            assert payload["identity"] is None, f"下发口仍带他人身份：{payload}"


# ---------------------------------------------------------------------------
# 火攻亮牌：公开的那一张 vs 未亮出的手牌
# ---------------------------------------------------------------------------


class _MinimalSeat:
    """AI 座位的最小应答：出牌阶段结束、能放弃就放弃、其余取首条候选。"""

    def respond(self, query):  # noqa: ANN001 - Participant 协议
        return _human_action(query)


class _HaltSeat:
    """人类座位：把询问交给 ``Session.pending``，由用例显式应答。"""

    def respond(self, query):  # noqa: ANN001
        from sgs_web.session import Halt

        raise Halt(query)


def _fire_attack_session():
    """2 人构造局面：座位 0（人类）【火攻】座位 1；座位 1 两张手牌只亮一张。"""
    fire = cards_of_type(PACK, "fire_attack")[0]
    spares = [
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.type != "fire_attack"
    ]
    discard = spares[0]
    reveal = spares[1]
    hidden = spares[2]
    used = {fire, discard, reveal, hidden}
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hp=4, hand=(fire, discard)),
            SeatSpec(hp=4, hand=(reveal, hidden)),
        ],
        deck=tuple(index for index in range(len(PACK.deck.cards)) if index not in used),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    session = Session(
        seed=1,
        player_count=2,
        ai="random",
        human_seat=0,
        hero_pool=None,
        timeout_seconds=None,
        pack=PACK,
    )
    session.engine = Engine.from_state(state, seed=1)
    session.participants = (_HaltSeat(), _MinimalSeat())
    session.drive()
    return session, fire, discard, reveal, hidden


def _fire_use(query, fire: int):
    """对**座位 1** 使用火攻（不能取到自指的那条候选）。"""
    for action in query.legal_actions:
        if (
            isinstance(action, UseCard)
            and action.card.card_id == fire
            and action.targets == (1,)
        ):
            return action
    raise AssertionError("出牌阶段没有【火攻】→ 座位 1 的候选")


def _reveal_deltas(session: Session) -> list[dict]:
    return [
        json.loads(record.model_dump_json())
        for record in session.records()
        if getattr(record, "delta_type", None) == "show"
    ]


def test_the_fire_attack_reveal_is_public_but_the_unrevealed_hand_never_leaks() -> None:
    """亮出的那一张是公开事实；目标另一张手牌不出现在任何下发字节里。"""
    session, fire, discard, reveal, hidden = _fire_attack_session()
    query = session.pending
    assert query is not None and query.kind == QueryKind.PLAY_PHASE
    session.submit_answer(_fire_use(query, fire))

    # 走完无懈窗口（人类只是应答者，放弃），AI 目标亮牌后人类拿到弃同花色询问。
    for _ in range(20):
        query = session.pending
        if query is None or query.kind == QueryKind.SELECT_CARDS:
            break
        session.submit_answer(_human_action(query))
    assert query is not None and query.kind == QueryKind.SELECT_CARDS
    reveals = _reveal_deltas(session)
    assert len(reveals) == 1, "亮牌只落一条 show"
    assert reveals[0]["from_zone"]["zone"] == "hand", "手牌展示的 from_zone = hand"
    assert reveals[0]["from_zone"]["seat"] == 1, "from_zone 带持有者座位"
    shown = reveals[0]["cards"][0]["card_id"]
    assert shown == reveal, "目标亮出的就是那张牌"
    assert shown != hidden

    payload = pending_payload(session)
    assert payload["reveal"] is not None, "使用者看得到亮出的那一张（公开信息）"
    assert payload["reveal"]["card"]["card_id"] == shown
    assert payload["reveal"]["card"].get("display_name")
    text = json.dumps(payload, ensure_ascii=False)
    assert f'"card_id": {hidden}' not in text, (
        "未亮出的手牌（实体牌 id）泄露到了使用者的载荷里"
    )
    target = next(
        player
        for player in visible_snapshot(session)["players"]
        if player["seat"] == 1
    )
    assert target["hand_count"] == 2, "亮牌不移动牌：目标仍有 2 张手牌"
    assert "self_hand" not in target and "known" not in target

    # 同花色弃牌 ⇒ 1 点火焰伤害；之后不残留任何「已知」状态。
    same_suit = [
        action
        for action in query.legal_actions
        if isinstance(action, SelectCards)
        and len(action.picks) == 1
        and query.slots[action.picks[0]].card is not None
        and query.slots[action.picks[0]].card.suit
        == session.engine.state.card(shown).suit
    ]
    assert same_suit, "构造局面：人类手里必须有同花色牌"
    session.submit_answer(same_suit[0])
    session.drive()
    for player in visible_snapshot(session)["players"]:
        assert "known" not in player and "revealed_cards" not in player, (
            f"火攻结算后手牌区残留「已知」状态：{player}"
        )
    assert len(_reveal_deltas(session)) == 1, "亮牌只在结算期落一条，不是持久字段"


def test_the_fire_attack_reveal_is_public_in_the_log_records_but_the_other_hand_card_hidden() -> None:
    """M5-09c：``visible_record`` 的裁剪不得把 ``card_reveal`` 也藏掉。

    亮出的那一张是**公开事实**（08a 的中央舞台读它），目标的**另一张**手牌仍未亮出，
    既不出现在 ``show`` 里，也不得被任何下发记录带出来。
    """
    session, fire, discard, reveal, hidden = _fire_attack_session()
    viewer = session.human_seat
    query = session.pending
    assert query is not None and query.kind == QueryKind.PLAY_PHASE
    session.submit_answer(_fire_use(query, fire))
    for _ in range(20):
        query = session.pending
        if query is None or query.kind == QueryKind.SELECT_CARDS:
            break
        session.submit_answer(_human_action(query))
    assert query is not None and query.kind == QueryKind.SELECT_CARDS

    payloads = [visible_record(record, viewer=viewer) for record in session.records()]
    reveals = [
        payload
        for payload in payloads
        if payload is not None and payload.get("delta_type") == "show"
    ]
    assert len(reveals) == 1, "亮牌只落一条 show，且必须下发"
    assert reveals[0]["from_zone"]["zone"] == "hand"
    shown = reveals[0]["cards"][0]
    assert shown["card_id"] == reveal, "下发的是目标亮出的那一张"
    assert shown.get("display_name"), "亮牌仍按展示契约补好牌名（08a 中央舞台读它）"

    text = json.dumps(payloads, ensure_ascii=False)
    assert f'"card_id": {reveal}' in text, "公开亮出的牌必须仍在人类日志里"
    assert f'"card_id": {hidden}' not in text, "未亮出的手牌泄露到了人类日志记录里"
    for card_move in payloads:
        if card_move is not None and card_move.get("delta_type") == "card_move":
            assert card_move["cards"], (
                f"火攻这一刻只有公开移动；隐藏区移动被误下发：{card_move}"
            )


# ---------------------------------------------------------------------------
# 全部 delta 的**逐类**不泄露判据（M5 retro：09c 只查了 card_move）
# ---------------------------------------------------------------------------
#
# 09c 的教训不是"card_move 漏了"，而是"只查了一种 delta"。这里把 ``sgs.state.deltas``
# 的**全部** delta_type（M6 票 20 后 15 种；本票的翻面后 16 种）枚举出来，逐类构造一条带隐藏信息的合成
# 记录，断言人类查看者收到的下发只留公开事实：
#
# - ``deck_shuffle``：整副牌序 → 只给 ``card_count``；
# - ``identity_deal``：A3 可见性（本人 / 主公 / 已由 ``identity_reveal`` 亮明 / 阵亡）；
# - ``show``（票 02 前是 ``card_reveal`` / ``deck_reveal``）：**公开事实**，不得被顺手藏掉；
# - ``tag_add`` / ``tag_remove``：**标签类型**的可见性声明说了算（M6 三类全是
#   ``HIDDEN`` ⇒ 整条裁掉，牌面与标签类型都不下发）；
# - 其余（体力 / 横置 / 酒 / 牌移动 / 身份亮明）各按既有口径。
#
# 新增一种 delta 时，``test_every_delta_type_has_a_no_leak_case`` 会要求在这里登记判据。

VIEWER = 0
"""人类座位：所有"下发给人的载荷"判据都从这个查看者出发。"""

HIDDEN_CARD = CardRef(
    card_id=9001, type="peach", name="桃", suit="heart", rank=3, color="red"
)
"""一张只该以**数量**出现在下发里的隐藏牌（牌堆 / 他人手牌）。"""

HIDDEN_CARD_2 = CardRef(
    card_id=9002, type="slash", name="杀", suit="spade", rank=7, color="black"
)

REVEALED_CARD = CardRef(
    card_id=9003, type="dodge", name="闪", suit="diamond", rank=2, color="red"
)


def _delta_records() -> dict[str, object]:
    """每种 delta_type 一条**带隐藏信息**的合成记录（引擎记录模型，非手写 JSON）。"""
    return {
        "card_move": CardMoveRecord(
            seq=101,
            frame_id=0,
            depth=0,
            cards=(HIDDEN_CARD,),
            from_zone=ZoneRef(Zone.DECK),
            to_zone=ZoneRef(Zone.HAND, 1),
            reason=MoveReason.DRAW,
            owner=1,
        ),
        "hp_change": HpChangeRecord(
            seq=102, frame_id=0, depth=0, seat=1, before=4, after=3, amount=1
        ),
        # bingshi-shi-lusu 票 04 的手牌交换：载荷**只有座位与张数**（类型上就没有放牌的
        # 地方），公开面 =「谁和谁换了、各几张」⇒ 下发面 = 原样。夹具故意让两侧计数不同，
        # 判据看得出"四个计数都照发"而不是碰巧全 0。
        "hand_swap": HandSwapRecord(
            seq=126,
            frame_id=0,
            depth=0,
            a=0,
            b=1,
            a_lost=2,
            a_gained=1,
            b_lost=1,
            b_gained=2,
        ),
        # W7 的护甲值（第二条体力轴）：与 hp_change 同档的公开事实（画在座位卡的血条上）。
        "armor_change": ArmorChangeRecord(
            seq=119, frame_id=0, depth=0, seat=1, before=3, after=2
        ),
        # zhugejin-sp-mou 票 00 的蓄力点：座位 + 点数，公开事实（座位卡画 X/Y）。
        "charge_point": ChargePointRecord(
            seq=120, frame_id=0, depth=0, seat=1, before=1, after=2
        ),
        # M6 票 06 的体力上限变化（觉醒技）：与 hp_change 同档的公开事实。
        "hp_max_change": HpMaxChangeRecord(
            seq=112, frame_id=0, depth=0, seat=1, before=4, after=3, amount=1
        ),
        "chained_change": ChainedChangeRecord(
            seq=103, frame_id=0, depth=0, seat=1, chained=True
        ),
        # 翻面是本票的座位状态（与横置并列）：载荷只有座位 + 新值，没有隐藏面。
        "flipped_change": FlippedChangeRecord(
            seq=116, frame_id=0, depth=0, seat=1, flipped=True
        ),
        "wine_change": WineChangeRecord(
            seq=104, frame_id=0, depth=0, seat=1, active=True
        ),
        # 票 06：标记数量（公开信息；名称 / 来源 / 数量都在明面上，没有隐藏面）。
        "marker_change": MarkerChangeRecord(
            seq=117,
            frame_id=0,
            depth=0,
            seat=1,
            name="梦魇",
            source_seat=0,
            source_skill_id="hero.shen_guanyu_mobile.wuhun",
            count=2,
        ),
        # shan-shenzhaoyun 票 01：一次使用 / 打出的产物 / 来源 / 技能归属。夹具故意让
        # 来源**跨两种区**：一张从公开的处理区出手，一张从**仍属隐藏区**的手牌出手。
        "card_event": CardEventRecord(
            seq=124,
            frame_id=0,
            depth=0,
            seat=1,
            mode="USE",
            product=REVEALED_CARD,
            sources=(
                SourceRef(
                    card=REVEALED_CARD,
                    from_zone=ZoneRef(Zone.PROCESSING),
                    skill_id="hero.guanyu.wusheng",
                ),
                SourceRef(
                    card=HIDDEN_CARD,
                    from_zone=ZoneRef(Zone.HAND, 1),
                    skill_id="hero.guanyu.wusheng",
                ),
            ),
            skill_id="hero.guanyu.wusheng",
        ),
        # mo-caozhi 票 01：开局**凭空创建**的实体牌（【愁醴】四张）。牌面公开、位置不公开
        # （落点只到共享区，没有牌堆序）⇒ 下发面 = 原样。
        "cards_created": CardsCreatedRecord(
            seq=127,
            frame_id=0,
            depth=0,
            cards=(REVEALED_CARD, HIDDEN_CARD),
            to_zone=ZoneRef(Zone.DECK),
        ),
        "deck_shuffle": DeckShuffleRecord(
            seq=105,
            frame_id=0,
            depth=0,
            cards=(HIDDEN_CARD, HIDDEN_CARD_2),
            from_zone=ZoneRef(Zone.DISCARD),
            to_zone=ZoneRef(Zone.DECK),
        ),
        "card_reveal": CardRevealRecord(
            seq=106, frame_id=0, depth=0, seat=1, card=REVEALED_CARD
        ),
        # bingshi-jie-lu-yusheng 票 02：牌堆顶的**公开展示**（不移动、不动牌序）——
        # 牌面是公开事实，几张都必须照发；它不是隐藏区之间的移动。票 02 起新档改落
        # ``show``（下面一条），本类型只为旧录像保留。
        "deck_reveal": DeckRevealRecord(
            seq=123,
            frame_id=0,
            depth=0,
            seat=1,
            cards=(REVEALED_CARD, HIDDEN_CARD),
        ),
        # shan-shenzhaoyun 票 02：展示（手牌 / 牌堆顶统一）。夹具故意让 ``cards`` 里既有
        # 公开的那张、也有**仍是隐藏区**的那张（牌堆顶的另一张 / 他人手牌）：展示本身即
        # 公开，故两张的面都必须照发——被顺手藏掉反而是错。``from_zone`` 带座位时是
        # 手牌档（这里是座位 1 的展示）。
        "show": ShowEventRecord(
            seq=125,
            frame_id=0,
            depth=0,
            seat=1,
            cards=(REVEALED_CARD, HIDDEN_CARD),
            from_zone=ZoneRef(Zone.HAND, 1),
        ),
        # huo-taishici-xunyu 票 03 的拼点揭晓：**公开事实**（揭晓后牌面即公开），
        # 两张牌的面都必须照发——被顺手藏掉反而是错。
        "pindian": PindianRecord(
            seq=118,
            frame_id=0,
            depth=0,
            title="天义",
            initiator=0,
            targets=(1,),
            cards=(REVEALED_CARD, HIDDEN_CARD),
            won=(True,),
            tied=(False,),
        ),
        "identity_deal": IdentityDealRecord(
            seq=107, frame_id=0, depth=0, seat=1, identity=Identity.REBEL
        ),
        "identity_reveal": IdentityRevealRecord(
            seq=108, frame_id=0, depth=0, seat=1, identity=Identity.REBEL
        ),
        # M6 票 04 的技能三态：载荷只有座位 + 技能 id（武将牌明置，技能是公开事实），
        # 没有任何隐藏牌面 / 身份 ⇒ 下发面 = 原样。
        "skill_gain": SkillGainRecord(
            seq=109,
            frame_id=0,
            depth=0,
            seat=1,
            skill_id="hero.machao.mashu",
        ),
        # bingshi-shi-zhonghui 票 05：技能等级变化（公开事实，座位 + 技能 id + 前后等级）。
        "skill_level_change": SkillLevelChangeRecord(
            seq=121,
            frame_id=0,
            depth=0,
            seat=1,
            skill_id="hero.shi_zhonghui.kechang",
            before=1,
            after=2,
        ),
        "skill_lose": SkillLoseRecord(
            seq=110,
            frame_id=0,
            depth=0,
            seat=1,
            skill_id="hero.machao.mashu",
        ),
        "skill_suppress": SkillSuppressRecord(
            seq=111,
            frame_id=0,
            depth=0,
            seat=1,
            skill_id="hero.jie_guanyu.yijue",
            suppressed=True,
        ),
        # M6 票 11 的回合边界（额外回合 / 轮次变化）：回合座位与轮次都是公开事实
        # （顶栏本来就画轮次），没有隐藏面 ⇒ 下发面 = 原样。
        "turn_change": TurnChangeRecord(
            seq=113, frame_id=0, depth=0, seat=1, round=2, extra=True
        ),
        # M6 票 20 的标签增删（spec §投影与记录流）：标签挂在**手牌**上，故牌的实体身份
        # 与标签类型都属于隐藏面——隐藏标签的下发面 = 整条裁掉（M6 登记的三类全是 HIDDEN）。
        "tag_add": TagAddRecord(
            seq=114,
            frame_id=0,
            depth=0,
            card=HIDDEN_CARD,
            tag_type="luoshen_hand",
            owner=1,
            skill_id="hero.jie_zhenji.luoshen",
        ),
        "tag_remove": TagRemoveRecord(
            seq=115,
            frame_id=0,
            depth=0,
            card=HIDDEN_CARD,
            tag_type="luoshen_hand",
            owner=1,
            skill_id="hero.jie_zhenji.luoshen",
        ),
    }


def _delta_schema_types() -> dict[str, type]:
    """``sgs.state.deltas`` 里**全部** delta 模型：``delta_type`` → 类。

    **不读 ``__all__``**（2026-12-13 复盘）：那是一份手工清单，漏登的类会从本表里静默消失，
    "delta 类型 ↔ 不泄露判据"的双向核对于是以为自己覆盖了全部。实际发生过：mo-caozhi 票的
    `cards_created` 写进了模块却漏进 `__all__` ⇒ 本表看不见它，整整一轮没人发现（最后是被一个
    不相干的 `KeyError` 撞出来的）。改成扫**模块里所有 pydantic 模型**：判据是"它有
    ``delta_type`` 字段"，与有没有进 `__all__` 无关。
    """
    import sgs.state.deltas as schema
    from pydantic import BaseModel

    out: dict[str, type] = {}
    for cls in vars(schema).values():
        if not (isinstance(cls, type) and issubclass(cls, BaseModel)):
            continue
        fields = getattr(cls, "model_fields", None)
        if not fields or "delta_type" not in fields:
            continue
        out[fields["delta_type"].default] = cls
    return out


def _assert_identity_hidden(payload: dict, identity_value: str) -> None:
    """身份不可见：字段置空，且下发字节里没有那个身份枚举值。"""
    assert payload.get("identity") is None, f"隐藏身份未脱敏：{payload}"
    text = json.dumps(payload, ensure_ascii=False)
    assert f'"{identity_value}"' not in text, f"脱敏记录仍带身份值 {identity_value}：{payload}"


def test_every_delta_type_has_a_no_leak_case() -> None:
    """delta 类型表与判据表**双向**对齐：新增类型必须登记一条不泄露判据。"""
    schema_types = _delta_schema_types()
    cases = _delta_records()
    assert len(schema_types) == 26, (
        f"``sgs.state.deltas`` 现有 {len(schema_types)} 种 delta（判据按 26 种写）："
        f"{sorted(schema_types)}"
    )
    missing = sorted(set(schema_types) - set(cases))
    stale = sorted(set(cases) - set(schema_types))
    assert not missing and not stale, (
        "delta 类型与不泄露判据表不同步：\n"
        f"  未登记判据：{missing}\n"
        f"  判据表多出（schema 已删）：{stale}\n"
        "新增一种 delta 时，在 _delta_records() 里补一条带隐藏信息的合成记录，"
        "并在 test_every_delta_record_is_redacted_for_a_human_viewer 里写明它的公开面。"
    )


def test_the_delta_coverage_check_bites() -> None:
    """探针：从判据表里拿掉一种 delta，覆盖检查必须报出它（防"11 种"断言空转）。"""
    cases = _delta_records()
    cases.pop("deck_shuffle")
    missing = sorted(set(_delta_schema_types()) - set(cases))
    assert missing == ["deck_shuffle"], missing


def test_every_delta_record_is_redacted_for_a_human_viewer() -> None:
    """逐类检查：人类查看者的下发里没有隐藏牌面 / 整副牌序 / 他人身份。"""
    for delta_type, record in _delta_records().items():
        raw = json.loads(record_json(record))
        payload = visible_record(record, viewer=VIEWER)
        if delta_type in ("tag_add", "tag_remove"):
            # 隐藏标签（M6 登记表三类全是 HIDDEN）：整条裁掉，牌面 / 标签类型都不下发。
            assert payload is None, f"隐藏标签的增删泄露到了人类载荷：{payload}"
            assert raw["card"]["card_id"] == HIDDEN_CARD.card_id, "夹具必须带隐藏牌面"
            continue
        assert payload is not None, f"{delta_type} 被整条丢弃（不是裁剪）"
        assert payload["seq"] == raw["seq"]
        if delta_type == "deck_shuffle":
            assert raw["cards"], "夹具必须带牌序，否则判据是空转"
            _assert_card_faces_absent(payload, tuple(raw["cards"]))
            assert payload["from_zone"] == raw["from_zone"]
            assert payload["to_zone"] == raw["to_zone"]
        elif delta_type == "identity_deal":
            assert payload["seat"] == 1
            _assert_identity_hidden(payload, "rebel")
        elif delta_type == "card_reveal":
            # 公开事实：亮出的那一张照发，且按既有展示契约补好牌名（旧录像档）。
            assert payload["card"]["card_id"] == raw["card"]["card_id"]
            assert payload["card"].get("display_name")
        elif delta_type == "show":
            # 票 02 的展示：几张的牌面都照发（展示本身即公开），且补好牌名；
            # ``from_zone`` 原样下发（手牌档带座位、牌堆档不带）。
            assert [card["card_id"] for card in payload["cards"]] == [
                card["card_id"] for card in raw["cards"]
            ], "展示的牌面照发（含仍在隐藏区的那一张）"
            assert all(card.get("display_name") for card in payload["cards"])
            assert payload["from_zone"] == raw["from_zone"], "展示的来源区是公开事实"
        elif delta_type == "deck_reveal":
            # 牌堆顶的公开展示：几张的牌面都照发（展示本身即公开），且补好牌名。
            assert [card["card_id"] for card in payload["cards"]] == [
                card["card_id"] for card in raw["cards"]
            ]
            assert all(card.get("display_name") for card in payload["cards"])
        elif delta_type == "pindian":
            # 拼点揭晓是公开事实：两张牌的面与结果都照发。
            assert [card["card_id"] for card in payload["cards"]] == [
                card["card_id"] for card in raw["cards"]
            ]
            assert payload["won"] == [True]
            assert payload["tied"] == [False], "平点位也是公开事实，照发"
        elif delta_type == "identity_reveal":
            # 阵亡亮明身份是公开事实（A3 的 revealed / dead 那一支）。
            assert payload["identity"] == "rebel"
        elif delta_type == "cards_created":
            # mo-caozhi 票 01：创建事实的牌面是公开的，位置不公开——载荷里只有共享区落点，
            # 没有牌堆序。两张牌的面都必须照发（藏起来反而是错）。
            assert [card["card_id"] for card in payload["cards"]] == [
                card["card_id"] for card in raw["cards"]
            ], "创建的四张牌面是公开事实"
            assert payload["to_zone"] == raw["to_zone"]
            assert "from_zone" not in payload, "创建没有来源区（不是搬运）"
        elif delta_type == "hand_swap":
            # bingshi-shi-lusu 票 04：交换的摘要**只有座位与张数**，没有牌 id / 牌面——
            # 这不是"裁剪"出来的，而是载荷类型上就没有放牌的地方。公开事实照发。
            assert payload == raw, f"hand_swap 是公开事实（只有计数），不该被裁剪：{payload}"
            assert (payload["a"], payload["b"]) == (0, 1)
            assert (
                payload["a_lost"],
                payload["a_gained"],
                payload["b_lost"],
                payload["b_gained"],
            ) == (2, 1, 1, 2), "四个计数都照发"
            text = json.dumps(payload, ensure_ascii=False)
            for key in ("card_id", '"name"', '"suit"', '"rank"'):
                assert key not in text, f"交换摘要泄露了牌面字段 {key}：{payload}"
        elif delta_type == "card_event":
            # 票 01 / spec §2.1：产物与来源在**使用 / 打出时**已经公开 ⇒ 载荷原样下发。
            # 两条判据分别钉住两档来源区：
            #   - 「公开区」：从处理区 / 装备区 / 弃牌堆出手的来源，牌面本来就在明面上；
            #   - 「仍在隐藏的区」：从**手牌**出手的来源（``from_zone`` 带座位）——牌离手
            #     即明示，故这一档也照发。将来有"未验明就被使用"的来源（蛊惑类）时，收口点
            #     就是 ``sgs.state.projection._DELTA_PAYLOAD_RULES["card_event"]`` 这一行；
            #     本票只留注释，不预造一条今天没人走的裁剪路径。
            assert payload == raw, f"card_event 是公开事实，不该被裁剪：{payload}"
            assert [source["from_zone"]["zone"] for source in payload["sources"]] == [
                "processing",
                "hand",
            ], "公开区 / 仍隐藏区的两档来源都原样下发"
            assert payload["sources"][1]["card"]["card_id"] == HIDDEN_CARD.card_id, (
                "手牌来源在使用时已公开：牌面照发（这是本票签下的口径）"
            )
            assert payload["product"]["card_id"] == REVEALED_CARD.card_id, "产物照发"
            assert payload["skill_id"] == "hero.guanyu.wusheng", "单源转化的归属照发"
        elif delta_type == "card_move":
            _assert_card_faces_absent(payload, tuple(raw["cards"]))
        elif delta_type in (
            "skill_gain",
            "skill_lose",
            "skill_suppress",
            "skill_level_change",
            "hp_max_change",
            "turn_change",
            "armor_change",
            "charge_point",
        ):
            # 技能三态（M6 票 04）/ 技能等级（bingshi-shi-zhonghui 票 05）/
            # 体力上限变化（M6 票 06）/ 回合边界（M6 票 11）/ 护甲值（W7）：座位 + 技能 id /
            # 数值 / 轮次都是公开事实（体力上限与轮次本来就在投影 / 顶栏里，护甲画在座位卡
            # 的血条上），没有可裁的隐藏面。
            assert payload == raw, f"{delta_type} 是公开事实，不该被裁剪：{payload}"
            assert payload["seat"] == 1
        else:
            assert payload == raw, f"{delta_type} 是公开事实，不该被裁剪：{payload}"
        if delta_type in ("deck_shuffle", "identity_deal"):
            # 全知通道（内部调用 / 测试）不裁剪——裁剪只发生在这一个下发口。
            assert visible_record(record, viewer=None) == raw


def test_identity_deal_visibility_follows_a3() -> None:
    """A3：身份按「本人 / 主公 / 已亮明 / 阵亡」可见；其余暗置。

    ``identity_deal`` 是**开局暗发**那一条，故只放行本人与主公；"已亮明 / 阵亡"由后一条
    公开的 ``identity_reveal`` 承载（同一份记录流里下发，不需要读者回读引擎状态）。
    """

    def deal(seat: int, identity: Identity) -> object:
        return IdentityDealRecord(
            seq=200 + seat, frame_id=0, depth=0, seat=seat, identity=identity
        )

    own = visible_record(deal(VIEWER, Identity.LOYALIST), viewer=VIEWER)
    assert own["identity"] == "loyalist", "本人身份必须可见"
    lord = visible_record(deal(2, Identity.LORD), viewer=VIEWER)
    assert lord["identity"] == "lord", "主公身份公开"
    other = visible_record(deal(1, Identity.REBEL), viewer=VIEWER)
    _assert_identity_hidden(other, "rebel")
    as_self = visible_record(deal(3, Identity.RENEGADE), viewer=3)
    assert as_self["identity"] == "renegade", "本人看自己的发放必须可见"

    reveal = IdentityRevealRecord(
        seq=210, frame_id=0, depth=0, seat=3, identity=Identity.REBEL
    )
    assert visible_record(reveal, viewer=VIEWER)["identity"] == "rebel", (
        "阵亡亮明身份必须公开（A3 的 revealed / dead）"
    )


def test_the_no_leak_assertions_bite_on_the_unredacted_payloads() -> None:
    """合成反例：把**未脱敏**的原始记录喂给判据，两条都必须抛 AssertionError。"""
    cases = _delta_records()
    raw_shuffle = json.loads(record_json(cases["deck_shuffle"]))
    with pytest.raises(AssertionError):
        _assert_card_faces_absent(raw_shuffle, tuple(raw_shuffle["cards"]))

    raw_deal = json.loads(record_json(cases["identity_deal"]))
    with pytest.raises(AssertionError):
        _assert_identity_hidden(raw_deal, "rebel")


def test_a_card_move_that_lands_on_the_deck_top_still_hides_its_faces() -> None:
    """票 02 的新记录形状（``to_top``）**不是**第二条泄露通道。

    落点只加在既有的 ``card_move`` 上（不新增 delta 类型），故牌面可见性判据仍然只有
    一条：手牌 → 牌堆的移动对旁观者只给张数。这条用例钉住两件事——``to_top`` 在人类
    载荷里**保留**（界面上"置于牌堆顶"是可读的公开事实），而 ``cards`` 照旧被抹空。
    """
    landed = CardMoveRecord(
        seq=118,
        frame_id=0,
        depth=0,
        cards=(HIDDEN_CARD,),
        from_zone=ZoneRef(Zone.HAND, 1),
        to_zone=ZoneRef(Zone.DECK),
        reason=MoveReason.PUT,
        owner=1,
        to_top=True,
    )
    raw = json.loads(record_json(landed))
    assert raw["to_top"] is True, "落点必须落在记录里（自描述）"

    payload = visible_record(landed, viewer=VIEWER)
    _assert_card_faces_absent(payload, tuple(raw["cards"]))
    assert payload["to_top"] is True, "落点不是隐藏面：人类载荷照发"
    # 全知通道（内部 / 回放）不裁剪牌面——裁剪只发生在这一个下发口。
    assert visible_record(landed, viewer=None)["cards"], "全知通道照发牌面"


# ---------------------------------------------------------------------------
# M6 票 20：**标签增删**与**武将牌上的牌区**两条新面
#
# 标签：M6 登记的三类全声明为 ``HIDDEN`` ⇒ 增删 delta **整条**裁掉（牌面与标签类型都不
# 下发），且不放宽公开的「手牌数」。区域：整个区给不给看由放置技能的**数据声明**回答
# （``PlacementDecl.visibility``），不是"HERO 一律隐藏"——数据里【谦逊】是公开区。
# ---------------------------------------------------------------------------

JIE_LUOSHEN = "hero.jie_zhenji.luoshen"
LUOSHEN_REPEAT_PREFIX = "luoshen:repeat:"


class _LuoshenSeat:
    """座位 0 的脚本：发动一次【洛神】、不重复、出牌阶段直接结束、其余放弃。"""

    def respond(self, query):  # noqa: ANN001 - Participant 协议
        if query.kind == QueryKind.SKILL_ACTIVATION and query.skill_id == JIE_LUOSHEN:
            for action in query.legal_actions:
                if getattr(action, "kind", None) == "ActivateSkill":
                    return action
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        if query.kind == QueryKind.SELECT_OPTION and str(query.skill_id).startswith(
            LUOSHEN_REPEAT_PREFIX
        ):
            return next(action for action in query.legal_actions if isinstance(action, Pass))
        if query.kind == QueryKind.PLAY_PHASE:
            return next(action for action in query.legal_actions if isinstance(action, EndPhase))
        for action in query.legal_actions:
            if isinstance(action, Pass):
                return action
        return query.legal_actions[0]


def test_hidden_card_tags_never_reach_the_human_record_stream() -> None:
    """真一局界甄姬【洛神】：标签增删进引擎记录流，人类下发面**整条都没有**。

    判据同时钉住：① 夹具真的挂过标签（否则"下发面没有"是空转）；② 引擎记录流保留全信息
    （牌面 + 标签类型）；③ 人类查看者（含**本人**）收到的记录里一条标签 delta 都没有；
    ④ 公开的「手牌数」不受标签影响（仍是 ``len(hand)``）。
    """
    from types import SimpleNamespace

    from sgs.data import Suit
    from sgs.engine import Engine

    from support import PassPlayer, run_until

    pack = load_content_pack(deck_profile="standard_108")
    black = next(
        index for index, card in enumerate(pack.deck.cards) if card.suit is Suit.SPADE
    )
    hand = (next(index for index, card in enumerate(pack.deck.cards) if card.type == "peach"),)
    fillers = [index for index in range(len(pack.deck.cards)) if index not in {black, *hand}]
    state = build_state(
        pack=pack,
        seats=[
            SeatSpec(hero="jie_zhenji", hp=3, hp_max=3, hand=hand),
            SeatSpec(),
        ],
        deck=(black, *fillers),
        turn_seat=0,
        rule_config=RuleConfig(player_count=2, first_seat=0),
    )
    engine = Engine.from_state(state, seed=7)
    players = [_LuoshenSeat(), PassPlayer()]
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.PLAY_PHASE
        and running.pending.actor == 0,
    )
    query = engine.pending
    engine.submit(next(a for a in query.legal_actions if isinstance(a, EndPhase)))
    run_until(
        engine,
        players,
        lambda running: running.pending is not None
        and running.pending.kind == QueryKind.PLAY_PHASE
        and running.pending.actor == 1,
    )

    records = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) in ("tag_add", "tag_remove")
    ]
    assert {record.delta_type for record in records} == {"tag_add", "tag_remove"}, (
        f"这一局必须真的挂过又清过标签（否则判据空转）：{records}"
    )
    raw = json.loads(record_json(records[0]))
    assert "card" in raw and "tag_type" in raw, "引擎记录流保持全信息"

    for record in engine.records:
        if record.kind == "delta" and record.delta_type in ("tag_add", "tag_remove"):
            for viewer in (0, 1, None):
                payload = visible_record(record, viewer=viewer)
                if viewer is None:
                    assert payload is not None and payload["tag_type"] == "luoshen_hand", (
                        "全知通道不裁剪"
                    )
                else:
                    assert payload is None, (
                        f"隐藏标签的下发面必须整条裁掉（viewer={viewer}）：{payload}"
                    )
    text = json.dumps(
        [visible_record(record, viewer=0) for record in engine.records],
        ensure_ascii=False,
    )
    for key in ('"tag_add"', '"tag_remove"', '"tag_type"', '"luoshen_hand"'):
        assert key not in text, f"人类记录流里仍有标签字段 {key}"

    snapshot = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=0, pack=pack)
    )
    seat_zero = snapshot["players"][0]
    assert seat_zero["hand_count"] == len(state.player(0).hand), (
        "标签不改变公开的「手牌数」：它是 len(hand)，不是手牌计数"
    )


_QIANXUN_ZONE_KEY = "1:hero.jie_luxun.qianxun"
"""【谦逊】的放置区键 = ``{owner}:{skill_id}``（owner = 放置技能实例的持有者）。"""

_JINFAN_ZONE_KEY = "1:hero.xing_ganning.jinfan"
"""【锦帆】的放置区键：唯一声明了 ``hand_equivalent_zone`` 的区（Q5A / Q7=B 的公开通道）。"""


def _hero_zone_move(from_zone: ZoneRef, to_zone: ZoneRef) -> CardMoveRecord:
    return CardMoveRecord(
        seq=301,
        frame_id=0,
        depth=0,
        cards=(HIDDEN_CARD,),
        from_zone=from_zone,
        to_zone=to_zone,
        reason=MoveReason.PUT,
        owner=1,
    )


def test_a_hero_card_zone_move_is_host_only() -> None:
    """HERO 区的牌面可见性 = **只给宿主**（2026-10 用户口径，不看旧 visibility 声明）。

    宿主 = ``ZoneRef.seat``（武将牌的主人）；非宿主（含放置技能的 owner）只拿张数；
    ``viewer=None``（全知 / 回放）不裁剪。未登记的区键同一默认：宿主可见、外人脱敏。
    """
    return_move = _hero_zone_move(
        ZoneRef(Zone.HERO, 1, _QIANXUN_ZONE_KEY), ZoneRef(Zone.HAND, 1)
    )
    put_move = _hero_zone_move(
        ZoneRef(Zone.HAND, 1), ZoneRef(Zone.HERO, 1, _QIANXUN_ZONE_KEY)
    )

    for move in (return_move, put_move):
        foreign = visible_record(move, viewer=0)
        _assert_card_faces_absent(foreign, (HIDDEN_CARD,))
        allowed = visible_record(move, viewer=1)
        assert allowed["cards"] and allowed["cards"][0]["card_id"] == HIDDEN_CARD.card_id, (
            "宿主本人（ZoneRef.seat）看得见 HERO 区的牌"
        )
        assert visible_record(move, viewer=None)["cards"], "全知通道不裁剪"

    # 未登记的区键（不是放置类技能）同一默认：宿主可见、外人脱敏。
    unregistered = _hero_zone_move(
        ZoneRef(Zone.HERO, 1, "1:hero.jie_luxun.lianying"), ZoneRef(Zone.HAND, 1)
    )
    _assert_card_faces_absent(visible_record(unregistered, viewer=0), (HIDDEN_CARD,))
    assert visible_record(unregistered, viewer=1)["cards"], (
        "未登记区的宿主仍看得见（不是整块 fail-closed）"
    )


def test_a_declared_hand_equivalent_zone_move_is_public_and_qianxun_stays_host_only() -> None:
    """HERO 移动的牌面可见性 = **宿主 ∨ 声明了 ``hand_equivalent_zone`` 的公开区**（星甘宁票 02）。

    本文件是 AGENTS 注意事项 6 指定的登记文件：新开的公开通道必须在这里有一档判据，且判据在
    **测试侧独立写**（不 import ``sgs_web.visibility``）。两条对照：

    - **铃可见**：区引用带 ``hand_equivalent: true``——那一格由**服务端**
      ``projection._decorate_hero_zone_refs`` 按 ``is_public_hero_zone`` 盖，故"下发的那条
      记录真的带了这个键"本身就是产品路径的证据；非宿主因此拿得到牌面（Q5A）。
    - **【谦逊】不可见**：数据里 ``PlacementDecl.visibility`` 写着 ``public``，但那条技能没有
      声明 ``hand_equivalent_zone`` ⇒ 同一形状下非宿主仍只拿张数、``hand_equivalent`` 键不出现
      （Q7=B 继续不读那份数据声明）。
    """
    public_move = _hero_zone_move(
        ZoneRef(Zone.HERO, 1, _JINFAN_ZONE_KEY), ZoneRef(Zone.HAND, 1)
    )
    shown = visible_record(public_move, viewer=0)
    assert shown["from_zone"]["hand_equivalent"] is True, (
        f"公开手牌等价区的区引用必须由服务端盖 `hand_equivalent`：{shown['from_zone']}"
    )
    assert [card["card_id"] for card in shown["cards"]] == [HIDDEN_CARD.card_id], (
        "声明了 hand_equivalent_zone 的区 ⇒ 非宿主也看得到牌面（Q5A）"
    )

    private_move = _hero_zone_move(
        ZoneRef(Zone.HERO, 1, _QIANXUN_ZONE_KEY), ZoneRef(Zone.HAND, 1)
    )
    hidden = visible_record(private_move, viewer=0)
    _assert_card_faces_absent(hidden, (HIDDEN_CARD,))
    assert "hand_equivalent" not in hidden["from_zone"], (
        "【谦逊】没有声明 hand_equivalent_zone ⇒ 不开口（PlacementDecl.visibility 仍不读）"
    )


# ---------------------------------------------------------------------------
# bingshi-shi-lusu 票 02：**借来的手牌**的自见载荷（来源座位的私有手牌只给持有者）
# ---------------------------------------------------------------------------


def test_a_borrowed_hand_payload_is_holder_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """借来的手牌（bingshi-shi-lusu 票 02）是**自见**通道，一公一私两条都要有判据。

    - **公开（只对持有者）**：持有者的 ``players[].borrowed_hand`` 里有来源座位的牌面，
      且带 ``source``（额外手牌区的标签读它）；
    - **仍隐藏**：来源座位自己的载荷里没有这一格（``null``）、整份载荷里也**点不到**那张
      牌——"能如手牌般用谁的手牌"是只给持有者的信息，不是公开面。

    判据只走产品路径（``visible_snapshot`` 的下发面），测试侧不另写一份可见性规则。
    """
    from types import MappingProxyType, SimpleNamespace

    from sgs.effects import CarrierKind
    from sgs.skills import CATALOG, DerivedSkill, SkillDef, attached_holders
    from sgs.skills import catalog as catalog_module
    from sgs.state import AttachedGrant
    from support import SeatSpec, build_state, cards_of_type, deck_excluding

    main_id = "test.no_leak.borrowed_main"
    borrow_id = "test.no_leak.borrowed"
    main = SkillDef(
        skill_id=main_id,
        locked=False,
        carrier=CarrierKind.HERO,
        derived_skills=(
            DerivedSkill(
                borrow_id,
                targets=lambda state, source: attached_holders(
                    state, source, main_id, borrow_id
                ),
            ),
        ),
    )
    borrow = SkillDef(
        skill_id=borrow_id,
        locked=False,
        carrier=CarrierKind.HERO,
        borrowed_hand=True,
    )
    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType({**CATALOG, main_id: main, borrow_id: borrow}),
    )

    card = cards_of_type(PACK, "slash")[0]
    state = build_state(
        pack=PACK,
        seats=[SeatSpec(hand=(card,)), SeatSpec()],
        deck=deck_excluding(PACK, card),
        turn_seat=1,
        rule_config=RuleConfig(player_count=2, first_seat=1),
    )
    state.player(0).granted_skills.append(main_id)
    state.attached_skills.append(
        AttachedGrant(
            holder=1, skill_id=borrow_id, source_owner=0, source_skill_id=main_id
        )
    )
    engine = Engine.from_state(state, seed=1)

    holder = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=1, pack=PACK)
    )
    entry = holder["players"][1]["borrowed_hand"]
    assert entry and len(entry) == 1, f"持有者必须拿到借来的手牌：{entry}"
    assert entry[0]["source"] == 0, "逐来源一条：来源座位随载荷下发"
    assert [item["card_id"] for item in entry[0]["cards"]] == [card], (
        "持有者看得见来源那张牌的牌面"
    )

    source_view = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=0, pack=PACK)
    )
    assert source_view["players"][1]["borrowed_hand"] is None, (
        "来源座位看不到「谁在借他的手牌」这一格（服务端给 null，牌面根本不下发）"
    )
    text = json.dumps(source_view["players"], ensure_ascii=False)
    assert f'"card_id": {card}' not in text, (
        f"来源座位的载荷里不能出现那张牌的牌面（借来的手牌是自见通道）：{text}"
    )


# ---------------------------------------------------------------------------
# shan-baozuoci 票 05：技能外观组件的**自见载荷**（化身牌只有自己可见，用户 2026-11-13）
# ---------------------------------------------------------------------------


AVATAR_HERO = "hero.zuoci.huashen"


def test_the_avatar_appearance_payload_has_a_no_leak_case() -> None:
    """化身的外观组件是**自见载荷**：非持有者收到的挂起载荷里一条化身数据都没有。

    化身牌只有自己可见（用户 2026-11-13，与票 04 §0 第 4 条同一条裁定）。这条询问的
    **内容整份**属于自见面，故非持有者拿到的是抹过的载荷（``projection._mask_private_ask``）：

    1. ``appearance``（新载荷：化身牌名 / 技能名 / 技能全文）——连键都没有；
    2. ``option_details`` / ``option_texts``——"武将名·技能名"，逐条点名化身牌；
    3. **``options`` / ``legal_actions`` / ``candidate_index`` / ``virtual_index``**——选项 id
       本身就是 ``hero.<化身牌 id>.<技能>``，泄露面与显示名同级（这一条是本票评审修出来的：
       只抹文本时，非持有者仍能读出"典韦移动版在左慈的化身库里"）；
    4. ``prompt_display``——提示条契约带着**超时默认动作**，里面同样是那条选项 id。

    公开事实保留：``kind`` / ``actor`` / ``seq`` / ``prompt`` / ``context``（"有人在被问什么"
    仍是可见的，界面靠它显示"等待其他座位响应…"）。

    正向对照在同一个用例里：**持有者**必须真的收到（否则反向断言全是空转）。判据按
    **查看者**（``pending_payload`` 的 ``human_seat``）而不是"这条询问属于谁"——查看者缺失
    时 fail-closed（与 ``_mask_watched_faces`` 同一条纪律）。
    """
    reader = Session(
        seed=7, ai="random", timeout_seconds=None, player_count=2, my_hero="zuoci"
    )
    owner = reader.human_seat
    pending = reader.pending
    assert pending is not None and str(pending.skill_id).startswith(AVATAR_HERO), (
        f"构造前提：化身① 的选择询问挂起中，实际 {pending and pending.skill_id}"
    )

    own = pending_payload(reader)
    appearance = own["appearance"]
    cards = appearance["cards"]
    assert cards and len(cards) == len(reader.engine.state.player(owner).avatar_cards), (
        "正向对照：持有者收到的化身牌 = 手里每一张"
    )
    private = [card["name"] for card in cards] + [
        row["text"] for card in cards for row in card["skills"]
    ]

    # 非持有者（另一个座位 / 查看者缺失）：内容一条都不可见。
    skill_ids = [
        row["skill_id"] for card in cards for row in card["skills"]
    ] + [card["hero_id"] for card in cards]
    for foreign_viewer in (1 - owner, None):
        foreign = pending_payload(pending, human_seat=foreign_viewer)
        assert "appearance" not in foreign, (
            f"查看者 {foreign_viewer} 不该收到外观组件的载荷"
        )
        assert "option_details" not in foreign, "逐行详情（武将·技能）同样不发"
        assert not foreign.get("option_texts"), "选项文本逐条点名了别人的化身牌"
        assert not foreign["options"], "选项 id 本身就是 hero.<化身牌>.<技能>，候选面整份不发"
        assert not foreign["legal_actions"], "候选同理（能提交的那一条也点名化身牌）"
        assert not foreign["candidate_index"] and not foreign["virtual_index"]
        assert not foreign.get("prompt_display"), "提示条契约里带着超时默认动作 = 那条选项 id"
        # 公开形状仍然在：这一步"有人在被问"是可见的，界面靠它显示"等待其他座位响应…"。
        # （`context` 要引擎才算得出来，裸 Query 的 409 路径给 `None`，故只断不依赖它的三项。）
        assert foreign["kind"] == str(pending.kind) and foreign["actor"] == pending.actor
        assert foreign["seq"] == pending.seq and foreign["prompt"]
        dumped = json.dumps(foreign, ensure_ascii=False)
        for text in private:
            assert text not in dumped, f"化身数据泄露给了非持有者：{text[:24]}"
        for token in skill_ids:
            assert token not in dumped, f"化身牌的技能 id 泄露给了非持有者：{token}"

    # 抹载荷不是"把数据藏起来"：持有者那条路照旧有全文（判据没有误伤自见面）。
    assert any(row["text"] for card in cards for row in card["skills"])


def test_the_jie_zuoci_avatar_pick_payload_has_a_no_leak_case() -> None:
    """界左慈【化身】② 选项 2 的多选询问同样自见（jie-shan-batch 票 04）。

    那一问是 ``SELECT_OPTIONS``，``options`` 就是**化身牌的武将名**（中文直接当选项 id
    ——前端 `optionText` 回落即显示名字）。故非持有者的挂起载荷同样要整份抹掉：
    `_appearance_kind_of_query` 认 `SELECT_OPTIONS` 这一形状（票 04 的加法），
    `_mask_private_ask` 把 `options` / `legal_actions` / `candidate_index` / `virtual_index`
    / `prompt_display` 一起清掉，只留"谁在被问、什么时机"的公开框。
    """
    reader = Session(
        seed=7, ai="random", timeout_seconds=None, player_count=2, my_hero="jie_zuoci"
    )
    owner = reader.human_seat
    query = None
    for _ in range(60):
        pending = reader.pending
        assert pending is not None, "引擎应当停在人类询问上"
        skill_id = str(getattr(pending, "skill_id", "") or "")
        if skill_id == "hero.jie_zuoci.huashen:avatar":
            query = pending
            break
        if skill_id == "jie_huashen:choice":
            action = next(
                candidate
                for candidate in pending.legal_actions
                if candidate.kind == "SelectOption" and candidate.choice == "huashen_swap"
            )
        else:
            action = pending.legal_actions[0]
        reader.submit_answer(action)
    assert query is not None, "没有推进到界左慈的「移去化身牌」多选询问"
    assert str(query.kind) == "SELECT_OPTIONS"

    own = pending_payload(reader)
    assert "appearance" not in own, "多选面不挂外观组件"
    names = list(own["options"])
    assert names, "正向对照：持有者真的收到候选（化身牌显示名）"

    for foreign_viewer in (1 - owner, None):
        foreign = pending_payload(query, human_seat=foreign_viewer)
        assert not foreign["options"], "选项就是化身牌名，候选面整份不发"
        assert not foreign["legal_actions"], "候选同理"
        assert not foreign["candidate_index"] and not foreign["virtual_index"]
        assert not foreign.get("prompt_display"), "提示条契约里带着超时默认动作"
        assert foreign["kind"] == str(query.kind) and foreign["actor"] == query.actor
        assert foreign["seq"] == query.seq and foreign["prompt"]
        dumped = json.dumps(foreign, ensure_ascii=False)
        for name in names:
            assert name not in dumped, f"化身牌名 {name} 泄露给了非持有者"


# ---------------------------------------------------------------------------
# M7 票 29：PvE（剧本战斗）的载荷同样不泄露，且没有新增 delta 类型
# ---------------------------------------------------------------------------

PVE_SEED = 0x5EED29


def _pve_rule_config():
    """一份 1v2 的剧本战斗配置：主角 + 两名模板敌人（座位表与授予都进 header）。"""
    from sgs.data import (
        Mode,
        PveConfig,
        PveSeat,
        PveVictory,
        PveVictoryKind,
        SkillGrant,
    )

    pve = PveConfig(
        identities=(Identity.ALLY, Identity.ENEMY, Identity.ENEMY),
        principal=0,
        victory=PveVictory(kind=PveVictoryKind.ROUT),
        seats=(
            PveSeat(hero="jie_liubei", hp=4, hp_max=4),
            PveSeat(hero=None, name="黄巾力士", hp=3, hp_max=3),
            PveSeat(
                hero=None,
                name="黄巾渠帅",
                hp=4,
                hp_max=4,
                hp_max_bonus=1,
                slash_damage_bonus=1,
            ),
        ),
        grants=(
            SkillGrant(seat=0, kind="skill", id="hero.liubei.rende"),
            SkillGrant(seat=0, kind="relic", id="equip.crossbow"),
        ),
    )
    return RuleConfig(player_count=3, mode=Mode.PVE, pve=pve)


def _payload_card_ids(payload) -> set[int]:
    """载荷里出现过的全部牌面 ``card_id``（递归；不按字段名猜一层）。"""
    found: set[int] = set()

    def walk(value) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("card_id"), int):
                found.add(value["card_id"])
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(payload)
    return found


def _payload_keys(payload) -> set[str]:
    keys: set[str] = set()

    def walk(value) -> None:
        if isinstance(value, dict):
            keys.update(value)
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(payload)
    return keys


def test_a_pve_script_battle_leaks_neither_hands_nor_deck_and_registers_no_new_delta() -> None:
    """A2（票 29 的兜总面）：PvE 局同样只有**张数**，席位表与授予只进 header。

    三条判据：

    1. **载荷**（逐次询问查快照 + 挂起）：对手只有 ``hand_count``、牌堆只有 ``deck_count``；
       载荷里出现过的牌面 id 与本局任一对手的手牌 id 不相交（不靠字段名猜一层）。
    2. **header**（公开事实）：``PveConfig.seats`` 与 ``grants`` 在记录流首行的
       ``rule_config.pve`` 里——玩家本来就看得见关卡编排；但它们**不进**玩家视角载荷
       （``seats`` / ``grants`` / ``global_skills`` 这几个配置键一个都不下发）。
    3. **delta-generic**：这一局产出的每一种 ``delta_type`` 都已在
       :func:`_delta_records` 里登记（PvE 没有引入新的 delta 类型）。
    """
    session = Session(
        seed=PVE_SEED, rule_config=_pve_rule_config(), timeout_seconds=None
    )
    header = session.records()[0]
    assert header.rule_config.pve is not None, "PvE 座位表必须进 header"
    assert len(header.rule_config.pve.seats) == 3
    assert {grant.kind for grant in header.rule_config.pve.grants} == {"skill", "relic"}
    dumped_header = json.dumps(record_json(header), ensure_ascii=False)
    assert "seats" in dumped_header and "grants" in dumped_header, (
        "header 里本该有座位表与授予（公开的关卡编排）"
    )

    checks = 0
    while not session.finished:
        snapshot = visible_snapshot(session)
        # 身份在 PvE 里是**公开事实**（友 / 敌，票 01 §3 / 票 23），故不套身份局那套
        # 可见性判据——这里只判手牌与牌堆这两个隐藏面。
        assert snapshot["seat"] == session.human_seat
        assert isinstance(snapshot.get("self_hand"), list), "本人手牌必须可见"
        for player in snapshot["players"]:
            if player["seat"] == session.human_seat:
                continue
            assert "self_hand" not in player and "hand" not in player
            assert "hand_cards" not in player, f"对手手牌牌面泄露：{player}"
            assert isinstance(player["hand_count"], int), "对手手牌只给数量"
            assert "known" not in player and "revealed_cards" not in player

        other = [player for player in snapshot["players"] if player["seat"] != 0]
        assert other and all(player["side"] for player in other), "对照：对手确实在载荷里"
        assert isinstance(snapshot.get("deck_count"), int)
        assert "deck" not in snapshot and "deck_cards" not in snapshot
        assert not ({"pve", "seats", "grants", "global_skills"} & _payload_keys(snapshot)), (
            "配置面只进 header，不进玩家视角载荷"
        )
        hidden_ids = {
            card_id
            for player in session.engine.state.players
            if player.seat != session.human_seat
            for card_id in player.hand
        }
        assert hidden_ids, "对照：对手手里确实有牌（否则交集判据是空转）"
        assert _payload_card_ids(snapshot).isdisjoint(hidden_ids), (
            "快照里出现了对手手牌的牌面 id"
        )

        pending = pending_payload(session)
        if pending is not None:
            checks += 1
            assert not ({"pve", "seats", "grants", "global_skills"} & _payload_keys(pending))
            assert _payload_card_ids(pending).isdisjoint(hidden_ids), (
                "挂起载荷里出现了对手手牌的牌面 id"
            )
        if session.pending is not None:
            session.submit_answer(_human_action(session.pending))
        else:
            session.drive()
        assert checks < 10_000, "驱动没有推进（活锁）"

    assert checks >= 1, "这一局至少要有一条真询问的载荷被查过"
    delta_types = {
        record.delta_type
        for record in session.records()
        if getattr(record, "kind", None) == "delta"
    }
    assert delta_types, "对照：这一局至少产出一类 delta（判据不是空转）"
    missing = sorted(delta_types - set(_delta_records()))
    assert not missing, f"PvE 局出现了未登记不泄露判据的 delta 类型：{missing}"


# ---------------------------------------------------------------------------
# ai-view 票 12：交换（鲁肃【缔盟】）的第三方不泄露
# ---------------------------------------------------------------------------

DIMENG = "hero.lu_su_mobile.dimeng"
HAOSHI = "hero.lu_su_mobile.haoshi"


def test_a_dimeng_exchange_never_leaks_the_swapped_hand_faces_to_a_third_party() -> None:
    """票 12 / 票 04 的验收：人类不是被交换的两名角色 ⇒ 只看到**摘要与张数**。

    票 04 起交换是**一次原子交换**：记录流里只有一条 ``hand_swap``（谁和谁换了、各几张），
    四步都不落 ``card_move``——所以"交换会亮出牌面"这一路在结构上就不存在（不是靠裁剪
    挡住的）。引擎记录流因此也**没有**交换的牌 id；第三方载荷里只有计数，快照里只有
    ``hand_count``。
    """
    mine = (cards_of_type(PACK, "slash")[0], cards_of_type(PACK, "dodge")[0])
    hand_a = (cards_of_type(PACK, "ex_nihilo")[0],)
    hand_b = (cards_of_type(PACK, "duel")[0], cards_of_type(PACK, "peach")[0])
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="lu_su_mobile", hp=3, hp_max=3, hand=mine),
            SeatSpec(hand=hand_a),
            SeatSpec(hand=hand_b),
            SeatSpec(),  # 座位 3 = 人类（第三方）
            SeatSpec(),  # 座位 4：**5p**（票面验收的人数）
        ],
        deck=tuple(
            card_id
            for card_id in range(len(PACK.deck.cards))
            if card_id not in set(mine) | set(hand_a) | set(hand_b)
        ),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=7)

    class _Driver:
        """座位 0：放弃两条技能，出牌阶段提交【缔盟】（1, 2）；其余最小应答。"""

        def __init__(self) -> None:
            self.pair: tuple[int, int] | None = (1, 2)
            self.done = False

        def respond(self, query):  # noqa: ANN001 - Participant 协议
            if query.kind == QueryKind.SKILL_ACTIVATION and str(query.skill_id) in (
                HAOSHI,
                DIMENG,
            ):
                return next(
                    action for action in query.legal_actions if isinstance(action, Pass)
                )
            if query.kind == QueryKind.PLAY_PHASE and self.pair is not None:
                first, second = self.pair
                self.pair = None
                self.done = True
                return ActivateSkill(
                    skill_id=DIMENG,
                    picks=(),
                    choices=(f"seat:{first}", f"seat:{second}"),
                    answers_seq=query.seq,
                )
            for action in query.legal_actions:
                if isinstance(action, Pass):
                    return action
            if query.kind == QueryKind.PLAY_PHASE:
                return next(
                    action
                    for action in query.legal_actions
                    if isinstance(action, EndPhase)
                )
            return query.legal_actions[0]

    driver = _Driver()
    for _ in range(1000):
        if (
            driver.done
            and engine.pending is not None
            and engine.pending.kind == QueryKind.PLAY_PHASE
        ):
            break
        if engine.pending is None:
            engine._step()
        else:
            engine.submit(driver.respond(engine.pending))
    assert driver.done, "没走到【缔盟】的提交点"

    # ---- 票 04 的新契约：交换 = 一次原子交换，记录流只有一条摘要、没有交换的 card_move ---
    swaps = [
        record
        for record in engine.records
        if getattr(record, "delta_type", None) == "hand_swap"
    ]
    assert len(swaps) == 1, f"一次交换恰一条 hand_swap：{swaps}"
    swapped_ids = set(hand_a) | set(hand_b)
    for record in engine.records:
        if getattr(record, "delta_type", None) != "card_move":
            continue
        assert not swapped_ids & {card.card_id for card in record.cards}, (
            f"交换的四步不许落 card_move（会亮出牌面）：{record.model_dump()}"
        )
    raw_swap = json.loads(record_json(swaps[0]))
    for key in ("cards", "card", "card_id", "name", "suit", "rank"):
        assert key not in raw_swap, f"摘要泄露了牌面字段 {key}：{raw_swap}"
    assert (
        raw_swap["a_lost"],
        raw_swap["a_gained"],
        raw_swap["b_lost"],
        raw_swap["b_gained"],
    ) == (1, 2, 2, 1)

    session = Session(
        seed=0,
        player_count=5,
        ai="random",
        human_seat=3,
        hero_pool=None,
        timeout_seconds=None,
        pack=PACK,
    )
    session.engine = engine
    payload = GameRegistry(runs_dir="/tmp/unused").view(
        session, after=-1, logs_after=0
    )
    shown = {
        record["seq"]: record
        for record in payload["records"]
        if "seq" in record
    }
    entry = shown[swaps[0].seq]
    assert (entry["a"], entry["b"]) == (1, 2), "谁和谁换了是公开事实"
    assert (
        entry["a_lost"],
        entry["a_gained"],
        entry["b_lost"],
        entry["b_gained"],
    ) == (1, 2, 2, 1), "各几张也是公开事实"
    text = json.dumps(entry, ensure_ascii=False)
    for key in ("card_id", '"name"', '"suit"', '"rank"'):
        assert key not in text, f"交换摘要下发给第三方时仍带牌面字段 {key}：{entry}"
    # 人类的整份载荷里不出现被交换的那几张牌（它们是别人手牌，只能是数量）。
    assert _payload_card_ids(payload["snapshot"]).isdisjoint(swapped_ids), (
        "第三方快照里出现了交换前后的手牌牌面"
    )
    # 数量正确变化（牌面之外的事实照发）。
    players = {player["seat"]: player for player in payload["snapshot"]["players"]}
    assert players[1]["hand_count"] == len(hand_b)
    assert players[2]["hand_count"] == len(hand_a)


# ---------------------------------------------------------------------------
# FW02 / F1：**私有**瞬时反馈（mo-caozhi 票 01）——唯一一条按查看者过滤的派生通道
# ---------------------------------------------------------------------------


def test_the_private_card_notice_reaches_only_its_recipient() -> None:
    """登记：`Engine.card_notices` → `projection.notices_after` 是**服务端过滤**的私有通道。

    与其余五条派生通道（技能 / 伤害 / 卡牌 / 失去体力 / 免疫）的差别只有一条：它们是公开
    事实、**不按视角过滤**；「区域中指定牌不足，获取失败」只该给"应得而没有得到"的那个座位
    看——旁观者收到它就等于看见"某人拿牌失败"。三条判据：接收者拿得到、旁观者一条没有、
    没有查看者（``viewer is None``）一条都不发（私有通道不退化成广播）。
    """
    notice = CardShortfallNotice(
        seq=12, notice_id=7, seat=1, wanted=2, taken=0, zones=("deck", "discard")
    )
    assets = dict(after=-1, state=None, notices=(notice,))

    mine = notices_after([], viewer=1, **assets)
    assert mine == [
        {
            "seq": 12,
            "notice_id": 7,
            "seat": 1,
            "wanted": 2,
            "taken": 0,
            "zones": ["deck", "discard"],
        }
    ], f"接收者本人拿得到（形状稳定，前端按 notice_id 去重）：{mine}"

    assert notices_after([], viewer=0, **assets) == [], "旁观者一条都收不到"
    assert notices_after([], viewer=None, **assets) == [], "没有查看者 ⇒ 不广播"
    # 游标语义与其余五条一致：after 取到它自己的 seq ⇒ 再取为空（轮询不重放红字）。
    assert (
        notices_after([], **{**assets, "after": 12}, viewer=1) == []
    )

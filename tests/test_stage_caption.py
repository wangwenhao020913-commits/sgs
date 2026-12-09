"""stage-caption（票 01–04）：舞台题名的引擎事实、投影生成器与快照路径。

三层各钉一条线：

1. **引擎**：``Engine.stage_causes`` 在每条 ``card_move`` / ``show``（票 02 前的旧档
   ``card_reveal`` 同款）上盖一条戳，
   ``stage_cause_of`` 按牌号回答"最后一次进处理区的起因"；记录流**逐字节不变**。
2. **投影**：``stage_caption`` 是封闭集判据表的唯一实现（``decisions.md`` §二 13 行）。
3. **快照 / 载荷**：``snapshot.processing`` 与 ``records`` 的牌都带上同一个 ``caption``。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    """把 ``tools/`` 与 ``src/`` 放进 ``sys.path``（与 ``test_web.py`` 同一条引导）。"""
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.agents.heuristic import HeuristicPlayer
from sgs.data import RuleConfig, enabled_hero_ids, load_content_pack, load_hero_tables
from sgs.state import CardRef
from sgs.engine import Engine
from sgs.engine.rng import ai_stream
from sgs_web.projection import (
    STAGE_CAPTION_CLASSES,
    decorate_records_captions,
    snapshot_processing_captions,
    stage_caption,
    visible_record,
)


@dataclass(frozen=True)
class FakeCause:
    """``StageCause`` 的可构造替身（投影是纯函数：只读这几格，不认类型）。"""

    seq: int = 1
    skill_id: str | None = None
    card: object | None = None
    targets: tuple[int, ...] = ()
    reason: str | None = "USE"
    from_zone: str | None = "hand"
    from_seat: int | None = 0
    to_zone: str | None = "processing"
    owner: int | None = 0
    frame_kind: str | None = "USE"


class FakeState:
    """只有"座位 → 武将 id"与 ``pack_id`` 的替身：真名与技能中文名是仅有的两个读点。"""

    pack_id = "standard"

    def __init__(self, heroes: dict[int, str]) -> None:
        self._heroes = heroes

    def player(self, seat: int):  # noqa: ANN201 - 测试替身
        class _Player:
            hero = self._heroes.get(int(seat))

        return _Player()


def cause_card(card_type: str) -> CardRef:
    """起因牌：用内容包里的**牌名级定义**造一张虚拟牌（``card_id < 0``）。

    题名只读 ``display_name`` / ``attribute``，两样都由 ``display.card_display`` 从
    ``type`` 查出来——所以这里必须给真 ``CardRef``，不许再造替身。
    """
    pack = load_content_pack()
    definition = next(one for one in pack.card_types if one.id == card_type)
    return CardRef(card_id=-1, type=card_type, name=definition.name)


def _heroes():
    return load_hero_tables()


def _state(spec: dict[int, str]) -> FakeState:
    return FakeState(spec)


def _text(segments) -> str:
    return "".join(segment["text"] for segment in segments or ())


def _classes(segments) -> list[str]:
    return [segment["cls"] for segment in segments or ()]


def test_the_caption_closed_set_is_declared_and_every_segment_uses_it() -> None:
    """类名闭集是跨线契约：投影产出的每一段的 ``cls`` 都必须在表里。"""
    assert STAGE_CAPTION_CLASSES == (
        "hero",
        "skill",
        "card",
        "card-fire",
        "card-thunder",
        "act",
    )
    caption = stage_caption(
        {"delta_type": "card_move", "reason": "USE", "from_zone": {"zone": "hand", "seat": 0},
         "to_zone": {"zone": "processing"}, "owner": 0},
        FakeCause(targets=(1,)),
        state=_state({0: "guojia", 1: "zhouyu"}),
        heroes=_heroes(),
    )
    assert caption is not None
    assert {segment["cls"] for segment in caption} <= set(STAGE_CAPTION_CLASSES)


def test_use_writes_the_target_only_when_there_is_exactly_one() -> None:
    """Q5①：0 目标 / 多目标写「使用」，恰好 1 个写「对 X」。"""
    record = {"delta_type": "card_move", "reason": "USE", "owner": 0,
              "from_zone": {"zone": "hand", "seat": 0}, "to_zone": {"zone": "processing"}}

    def caption(targets: tuple[int, ...]) -> str:
        return _text(stage_caption(
            record, FakeCause(targets=targets), state=_state({0: "guojia", 1: "zhouyu"}),
            heroes=_heroes(),
        ))

    assert caption((1,)) == "郭嘉对周瑜"
    assert caption(()) == "郭嘉使用"
    assert caption((1, 2)) == "郭嘉使用"
    assert caption((0,)) == "郭嘉使用"          # 目标是本人 ⇒ 不写「对自己」


def test_play_use_and_judge_are_told_apart_by_the_carrying_frame_kind() -> None:
    """打出与使用在记录面上同形（``reason=USE``），唯一判据是承载帧 kind。"""
    record = {"delta_type": "card_move", "reason": "USE", "owner": 0,
              "from_zone": {"zone": "hand", "seat": 0}, "to_zone": {"zone": "processing"}}
    state, heroes = _state({0: "guojia"}), _heroes()
    assert _text(stage_caption(record, FakeCause(frame_kind="PLAY"), state=state, heroes=heroes)) == "郭嘉打出"
    assert _text(stage_caption(record, FakeCause(frame_kind="USE"), state=state, heroes=heroes)) == "郭嘉使用"


def test_the_cause_segment_prefers_the_skill_and_falls_back_to_the_card() -> None:
    """Q7①：技能优先；没有技能时用「正在结算的那张牌」，两样都没有就省掉这一段。"""
    state, heroes = _state({0: "huangzhong"}), _heroes()
    reveal = {"delta_type": "card_move", "reason": "PUT", "owner": 0,
              "from_zone": {"zone": "deck", "seat": None}, "to_zone": {"zone": "processing"}}
    # 祢衡【狂才】：亮出由**技能**发起 ⇒ 技能名那一段
    assert _text(stage_caption(
        reveal, FakeCause(skill_id="hero.qunying_niheng.kuangcai", card=cause_card("slash")),
        state=state, heroes=heroes,
    )) == "黄忠狂才亮出"
    # 【五谷丰登】：亮出由**牌**发起 ⇒ 牌名那一段
    assert _text(stage_caption(
        reveal, FakeCause(card=cause_card("harvest")), state=state, heroes=heroes
    )) == "黄忠五谷丰登亮出"
    # 两样都没有 ⇒ 只剩「主体 + 动作」
    assert _text(stage_caption(reveal, FakeCause(), state=state, heroes=heroes)) == "黄忠亮出"


def test_a_delayed_trick_judgement_names_the_card_that_caused_it() -> None:
    """判定牌：起因牌 = 延时锦囊（`stage_cause_card`），这就是「曹操乐不思蜀判定」。"""
    record = {"delta_type": "card_move", "reason": "JUDGE", "owner": 1,
              "from_zone": {"zone": "deck", "seat": None}, "to_zone": {"zone": "processing"}}
    caption = stage_caption(
        record,
        FakeCause(card=cause_card("indulgence"), owner=1, frame_kind="JUDGE"),
        state=_state({1: "caocao"}),
        heroes=_heroes(),
    )
    assert _text(caption) == "曹操乐不思蜀判定"
    assert _classes(caption) == ["hero", "card", "act"]


def test_a_delayed_trick_entering_the_stage_is_captioned_as_its_own_judgement() -> None:
    """延时锦囊从判定区进处理区 = **它自己要判定**：`张春华闪电判定`，不是「扣置」。

    用户 2026-11-26 报障：转化延时锦囊（【谦逊】把一张手牌当【乐不思蜀】）原先落进
    「扣置」那一档（`LOSE` 手牌 → 处理区），因为两条腿在记录面上都是 ``reason=LOSE``；
    判据是**来源区**（判定区 vs 手牌）。
    """
    record = {"delta_type": "card_move", "reason": "LOSE", "owner": None,
              "from_zone": {"zone": "judge", "seat": 1},
              "to_zone": {"zone": "processing"}}
    caption = stage_caption(
        record,
        FakeCause(reason="LOSE", owner=None, from_zone="judge", from_seat=1,
                  to_zone="processing", card=cause_card("indulgence")),
        state=_state({1: "qunying_luxun"}),
        heroes=_heroes(),
    )
    # 延时锦囊**自己**那张只写「陆逊判定」（起因牌那一段属于下一张判定牌）；
    # 判定牌（`reason=JUDGE`）才是「陆逊乐不思蜀判定」。
    assert _text(caption) == "陆逊判定"
    assert _classes(caption) == ["hero", "act"]
    # 同一条判据下，手牌来源仍然是「扣置」（蛊惑的回退案）
    assert _text(stage_caption(
        {"delta_type": "card_move", "reason": "LOSE", "owner": 0,
         "from_zone": {"zone": "hand", "seat": 0}, "to_zone": {"zone": "processing"}},
        FakeCause(reason="LOSE", owner=0, from_zone="hand", from_seat=0,
                  to_zone="processing"),
        state=_state({0: "yuji_mobile", 1: "qunying_luxun"}),
        heroes=_heroes(),
    )) == "于吉扣置"


def test_a_judgement_frame_names_the_skill_that_opened_it() -> None:
    """判定帧自己声明的 ``skill_id`` 优先于归因作用域（实机报障：八卦阵写成「莺舞」）。"""
    record = {"delta_type": "card_move", "reason": "JUDGE", "owner": 0,
              "from_zone": {"zone": "deck", "seat": None},
              "to_zone": {"zone": "processing"}}
    caption = stage_caption(
        record,
        FakeCause(reason="JUDGE", owner=0, frame_kind="JUDGE",
                  skill_id="equip.eight_diagrams"),
        state=_state({0: "caocao"}),
        heroes=_heroes(),
    )
    assert _text(caption).endswith("判定")
    assert _text(caption).startswith("曹操")


def test_discard_is_active_passive_or_material_loss_and_never_says_discarded_by_accident() -> None:
    """弃牌三档：本人弃置 / 被别人弃置 / 装备顶替（``LOSE`` 且来源就是本人 = **不是**弃置）。"""
    state, heroes = _state({0: "caocao", 1: "sunquan"}), _heroes()

    def caption(reason: str, owner: int | None, from_seat: int | None) -> str:
        return _text(stage_caption(
            {"delta_type": "card_move", "reason": reason, "owner": owner,
             "from_zone": {"zone": "hand", "seat": from_seat}, "to_zone": {"zone": "discard"}},
            FakeCause(reason=reason, owner=owner, from_seat=from_seat, to_zone="discard"),
            state=state, heroes=heroes,
        ))

    assert caption("DISCARD", 1, 1) == "孙权弃置"
    assert caption("DISCARD", 0, 1) == "孙权被弃置"
    assert caption("LOSE", 0, 1) == "孙权被弃置"
    assert caption("LOSE", 1, 1) == "孙权失去装备"
    assert caption("REFORGE", 1, 1) == "孙权重铸"


def test_placing_into_the_discard_pile_names_the_cause_or_stays_subjectless() -> None:
    """Q5④：能拿到起因 ⇒「从讨置入弃牌堆」；拿不到 ⇒「置入弃牌堆」；**不写牌堆顶**。"""
    state, heroes = _state({0: "guanyu"}), _heroes()
    record = {"delta_type": "card_move", "reason": "PUT", "owner": None,
              "from_zone": {"zone": "processing", "seat": None}, "to_zone": {"zone": "discard"}}
    assert _text(stage_caption(
        record, FakeCause(reason="PUT", to_zone="discard", owner=None),
        state=state, heroes=heroes,
    )) == "置入弃牌堆"
    assert _text(stage_caption(
        record,
        FakeCause(reason="PUT", to_zone="discard", owner=None, skill_id="hero.shen_lvmeng.congtao"),
        state=state, heroes=heroes,
    )).endswith("置入弃牌堆")


def test_moves_that_never_show_on_the_stage_have_no_caption() -> None:
    """进手牌 / 装备区 / 判定区 / 武将牌上的牌都不出题名（它们本来就不上舞台）。"""
    state, heroes = _state({0: "guojia"}), _heroes()
    for to_zone in ("hand", "equip", "judge", "hero", "deck"):
        assert stage_caption(
            {"delta_type": "card_move", "reason": "PUT", "owner": 0,
             "from_zone": {"zone": "processing", "seat": None}, "to_zone": {"zone": to_zone}},
            FakeCause(to_zone=to_zone), state=state, heroes=heroes,
        ) is None


def test_a_missing_hero_name_degrades_to_the_seat_number() -> None:
    """Q7②：无武将模式 / 老录像缺名册 ⇒ 写「座位N」，不编名字、不留空。"""
    caption = stage_caption(
        {"delta_type": "card_move", "reason": "USE", "owner": 2,
         "from_zone": {"zone": "hand", "seat": 2}, "to_zone": {"zone": "processing"}},
        FakeCause(owner=2, targets=()),
        state=_state({}),
        heroes=_heroes(),
    )
    assert _text(caption) == "座位2使用"


def _play_one_short_game() -> Engine:
    """2 人局跑到底：够短（亚秒级），且一定产生使用 / 打出 / 弃置三类移动。"""
    seed = 7
    engine = Engine.new_game(
        seed=seed,
        rule_config=RuleConfig(player_count=2),
        pack=load_content_pack(),
        hero_pool=enabled_hero_ids(),
    )
    engine.run([HeuristicPlayer(ai_stream(seed, seat)) for seat in range(2)])
    return engine


def test_the_engine_stamps_one_cause_per_card_move_without_touching_the_record_stream() -> None:
    """引擎事实：每条 ``card_move`` / ``show`` 恰好一条戳，锚在它自己的 ``seq`` 上。"""
    engine = _play_one_short_game()
    moved = {
        record.seq
        for record in engine.records
        if getattr(record, "kind", None) == "delta"
        and getattr(record, "delta_type", None) in ("card_move", "show")
    }
    stamped = [cause.seq for cause in engine.stage_causes]
    assert stamped and len(stamped) == len(set(stamped)), "一条移动只盖一条戳"
    assert set(stamped) <= moved, "戳只锚在牌移动 / 展示记录上"
    # 记录流仍是原样的七种 kind：缓冲不进记录（金录像逐字节不变的前提）
    kinds = {record.kind for record in engine.records}
    assert kinds <= {"header", "timing", "delta", "query", "action", "frame", "game_end"}


def test_the_snapshot_path_answers_by_card_id_with_the_same_caption() -> None:
    """刷新 / 重连：``snapshot.processing`` 的牌按牌号回问引擎，题名与增量路径同形。"""
    engine = _play_one_short_game()
    heroes = _heroes()
    records = [
        payload
        for record in engine.records
        if (payload := visible_record(record, viewer=0)) is not None
    ]
    decorate_records_captions(
        records, engine.stage_causes, state=engine.state, heroes=heroes
    )
    captions = [
        card["caption"]
        for record in records
        if record.get("delta_type") == "card_move"
        for card in record.get("cards") or ()
        if card.get("caption")
    ]
    assert captions, "真局里至少有一张牌拿到题名"
    # 快照路径：把同一张牌的牌面当快照项喂进去，得到的题名与增量路径一致
    for cause in engine.stage_causes:
        if cause.to_zone != "processing" or cause.owner is None:
            continue
        moved = {
            int(card.card_id)
            for record in engine.records
            if getattr(record, "seq", None) == cause.seq
            for card in getattr(record, "cards", ())
        }
        if not moved:
            continue
        card = {"card_id": sorted(moved)[0]}
        snapshot_processing_captions(
            (card,), engine.stage_cause_of, state=engine.state, heroes=heroes
        )
        assert card.get("caption"), f"快照路径应给出题名（seq={cause.seq}）"
        assert {segment["cls"] for segment in card["caption"]} <= set(STAGE_CAPTION_CLASSES)
        return
    raise AssertionError("没找到进过处理区的牌，用例需要换种子")


def test_the_payload_shape_carries_caption_on_the_card_face() -> None:
    """载荷形状：``caption`` 贴到**牌面对象**上（与 ``tags`` 同一个姿态），不是新加一个视图键。"""
    engine = _play_one_short_game()
    heroes = _heroes()
    records = [
        payload
        for record in engine.records
        if (payload := visible_record(record, viewer=0)) is not None
    ]
    decorate_records_captions(records, engine.stage_causes, state=engine.state, heroes=heroes)
    sample = [
        card
        for record in records
        if record.get("delta_type") == "card_move"
        for card in record.get("cards") or ()
        if card.get("caption")
    ][0]
    assert isinstance(sample["caption"], list)
    assert all(set(segment) == {"text", "cls"} for segment in sample["caption"])
    assert all(isinstance(segment["text"], str) and segment["text"] for segment in sample["caption"])

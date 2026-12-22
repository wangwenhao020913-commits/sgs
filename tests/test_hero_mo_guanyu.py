"""魔·关羽：四技能与鸷烈境（mo-guanyu 票 01 / 03 / 04）。

牌面 = `01-mo-guanyu.md` §1（作者 2026-12-15 终稿；素材盘旧稿不采用）；分歧 =
`02-rulings.md` Q1–Q6 全 A；共享层（`ALL_LOCKED` / `UNTIL_OTHER_DEATH` / 强制用杀窗口）
的机械面在 `tests/test_skill_suppression.py` 与 `tests/test_card_request_windows.py`。

本文件 = 票 01 §4 的 **T01–T20**。判据走外部缝：询问种类与载荷、候选集合、记录流、
引擎公开读口（`skill_level` / `resolve_instances` / marker 列表）与终局状态；不读回调
内部结构。每组至少一条真走 `run_queries` 的挂起 → 提交 → 续跑。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# 展示面那条用例要读 `sgs_web.projection`（与 `test_hero_mo_caozhi.py` 同一布局）。
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

from sgs.data import (
    ContentPack,
    Identity,
    Kingdom,
    RuleConfig,
    hero_by_id,
    hero_skill_ids,
    load_content_pack,
)
import pytest
from sgs.engine import Engine, IllegalActionError
from sgs.agents import TapePlayer, tape_from_journal
from sgs.skills import (
    blocked_true_names,
    flow_for,
    preactivation_for,
    resolve_instances,
    validate_activation,
)
from sgs.skills.flow import preview_step
from sgs.skills.catalog import mark_round_skill_used, round_skill_uses, skill_level
from sgs.skills import RealmExitReason
from sgs.skills.hero_mo_caozhi import MO_YOUSIJING
from sgs.skills.hero_mo_guanyu import (
    DUQIN,
    MO_GUANYU,
    MO_ZHELIE,
    XIANWEI,
    XIONGBIAN,
    XIONG_MARK,
    XIONG_SOURCE,
    WUMO,
)
from sgs.skills.virtual import pure_virtual_card, transformed_card
from sgs.state import (
    ActivateSkill,
    EndPhase,
    FrameKind,
    Pass,
    Phase,
    PlayCard,
    Reforge,
    SelectCards,
    SelectOption,
    SelectOptions,
    SkillSuppressionPredicate,
    SkillSuppressionScope,
    GameState,
    UseCard,
    project,
)
from sgs.timing import Timing

from support import (
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    find_action,
    run_queries,
    run_until,
)

PACK = load_content_pack(deck_profile="standard_108")
PACK_EX = load_content_pack(deck_profile="standard_ex_160")


# ---------------------------------------------------------------------------
# 局面与驱动
# ---------------------------------------------------------------------------


def _engine(
    seats: list[SeatSpec], *, turn_seat: int = 0, pack: ContentPack = PACK
) -> Engine:
    """身份局构造：``turn_seat`` 给主公（先手）⇒ 回合从这一座起跑。"""
    rest = [Identity.REBEL, Identity.LOYALIST, Identity.RENEGADE, Identity.REBEL, Identity.LOYALIST]
    filled: list[SeatSpec] = []
    for index, spec in enumerate(seats):
        identity = spec.identity or (
            Identity.LORD if index == turn_seat else rest.pop(0)
        )
        filled.append(
            SeatSpec(
                hp=spec.hp,
                hp_max=spec.hp_max,
                hand=spec.hand,
                equip=spec.equip,
                judge=spec.judge,
                alive=spec.alive,
                identity=identity,
                gender=spec.gender,
                hero=spec.hero,
                kingdom=spec.kingdom,
                virtual_equipment=spec.virtual_equipment,
                chained=spec.chained,
            )
        )
    used = {
        int(card_id)
        for spec in filled
        for zone in (spec.hand, spec.equip, spec.judge)
        for card_id in zone
    }
    state = build_state(
        pack=pack,
        seats=filled,
        deck=deck_excluding(pack, *sorted(used)),
        turn_seat=turn_seat,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=len(filled)),
    )
    return Engine.from_state(state, seed=11)


def _guanyu_engine(
    *,
    hand: tuple[int, ...] = (),
    equip: tuple[int, ...] = (),
    judge: tuple[int, ...] = (),
    hp: int = 4,
    turn_seat: int = 0,
    others: tuple[str, ...] = ("caocao", "liubei", "sunquan"),
    pack: ContentPack = PACK,
) -> Engine:
    """座位 0 = 魔·关羽（真名关羽）；其余三座默认非蜀（避免同真名冲突）。"""
    return _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=hp, hp_max=6, hand=hand, equip=equip, judge=judge),
            *(SeatSpec(hero=hero) for hero in others),
        ],
        turn_seat=turn_seat,
        pack=pack,
    )


class _Script:
    """按「询问种类 → 应答函数」应答的脚本参与者；记录每一次询问。"""

    def __init__(self, **handlers) -> None:
        self.handlers = handlers
        self.queries: list = []

    def respond(self, query):
        self.queries.append(query)
        handler = self.handlers.get(str(query.kind))
        if handler is not None:
            action = handler(query)
            if action is not None:
                return action
        return _default(query)

    def asked(self, kind: str) -> list:
        return [query for query in self.queries if str(query.kind) == kind]


def _default(query):
    kind = str(query.kind)
    if kind == "PLAY_PHASE":
        for action in query.legal_actions:
            if isinstance(action, EndPhase):
                return action
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    if query.legal_actions:
        return query.legal_actions[0]
    transforms = tuple(getattr(query, "transform_actions", ()) or ())
    assert transforms, f"{kind} 询问没有可用候选（脚本需要显式应答）"
    return transforms[0]


def _options(query) -> list[str]:
    return [
        action.choice
        for action in query.legal_actions
        if isinstance(action, SelectOption)
    ]


def _choose(choice: str):
    """SELECT_OPTION 应答：挑 ``choice``。"""

    def handler(query):
        return find_action(
            query,
            lambda action: isinstance(action, SelectOption) and action.choice == choice,
        )

    return handler


def _choose_set(choices: tuple[str, ...]):
    """SELECT_OPTIONS 应答：挑与 ``choices`` 等集的那条候选。"""

    wanted = set(choices)

    def handler(query):
        return find_action(
            query,
            lambda action: isinstance(action, SelectOptions)
            and set(action.choices) == wanted,
        )

    return handler


def _use_action(
    query,
    *,
    source: int | None = None,
    product: str | None = None,
    targets: tuple[int, ...] | None = None,
    include_transform: bool = False,
):
    """一条 ``UseCard``：实体牌 ``source``（card id）或转化产物 ``product``。"""
    pools = [query.legal_actions]
    if include_transform:
        pools.append(tuple(getattr(query, "transform_actions", ()) or ()))
    for pool in pools:
        for action in pool:
            if not isinstance(action, UseCard):
                continue
            if targets is not None and tuple(action.targets) != tuple(targets):
                continue
            card = action.card
            if product is None:
                if source is not None and (card.is_virtual or card.card_id != source):
                    continue
            else:
                if not card.is_virtual or card.type != product:
                    continue
                if source is not None and tuple(card.virtual_sources) != (int(source),):
                    continue
            return action
    return None


def _play_action(query, *, source: int | None = None, product: str | None = None):
    """一条 ``PlayCard``（打出）：实体牌 ``source`` 或转化产物 ``product``。"""
    pools = [query.legal_actions]
    pools.append(tuple(getattr(query, "transform_actions", ()) or ()))
    for pool in pools:
        for action in pool:
            if not isinstance(action, PlayCard):
                continue
            card = action.card
            if product is None:
                if source is not None and (card.is_virtual or card.card_id != source):
                    continue
            else:
                if not card.is_virtual or card.type != product:
                    continue
                if source is not None and tuple(card.virtual_sources) != (int(source),):
                    continue
            return action
    return None


def _xiong(engine: Engine, holder: int, owner: int | None = None) -> int:
    """``holder`` 身上 ``owner`` 来源的“凶”总数（缺省 owner = holder）。"""
    owner = holder if owner is None else owner
    return sum(
        int(marker.count)
        for marker in engine.state.player(holder).markers
        if marker.name == XIONG_MARK
        and marker.source_seat == owner
        and marker.source_skill_id == XIONG_SOURCE
    )


def _add_xiong(engine: Engine, holder: int, count: int = 1, *, owner: int | None = None) -> None:
    """给 ``holder`` 加 ``owner`` 来源的“凶”（走引擎唯一写入口）。"""
    owner = holder if owner is None else owner
    engine.add_marker(
        None,
        holder,
        name=XIONG_MARK,
        source_seat=owner,
        source_skill_id=XIONG_SOURCE,
        count=count,
        description="由魔·关羽的技能产生的“凶”",
    )


def _in_realm(engine: Engine, owner: int) -> bool:
    """这个座位此刻在不在鸷烈境（mo-realm 票 02：读**引擎魔境槽**，不再是标记）。"""
    return engine.state.player(int(owner)).realm_id == MO_ZHELIE


def _enter_zhelie(engine: Engine, owner: int) -> None:
    """让这个座位进鸷烈境（**引擎唯一入境口**；进境副作用 = ① 的失效记录 + 播报）。

    旧写法是"加 `鸷烈境` 标记 + 手落一条 `ALL_LOCKED` 失效"——标记与 `MO_ZHELIE` 的
    MARKER 定义已随 mo-realm 票 02 删除，两件事现在都是引擎魔境槽 + `RealmDecl` 的进境
    副作用。
    """
    engine.enter_realm(None, int(owner), MO_ZHELIE)


def _active(engine: Engine, seat: int) -> set[str]:
    """该座位此刻解析得到的技能 id（失效的实例不在内）。"""
    return {
        instance.skill_id
        for instance in resolve_instances(engine.state)
        if instance.owner == seat
    }


def _step_through(engine: Engine, players: list) -> None:
    """推进到结算栈清空（不启动回合环）：构造的 USE / PLAY / 子帧真挂起 → 提交 → 续跑。"""
    for _ in range(4000):
        if engine.pending is not None:
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
            continue
        if not engine.stack.frames:
            return
        engine._step()
    raise AssertionError("步数上限内结算栈没有清空")


# ---------------------------------------------------------------------------
# T01 牌面与主公
# ---------------------------------------------------------------------------


def test_card_and_lord() -> None:
    """T01：非主公 4/6、主公 5/7；**魔**势力、男、真名关羽；四技能；武魔 1 级；同局排除其他关羽版本。

    势力取魔（作者 2026-12-15 验收窗口 1 报障「魔·关羽是魔势力而非蜀势力」）——与魔曹植同
    势力（`Kingdom.MO`）。真名仍是「关羽」（同局排除其他关羽版本）。
    """
    hero = hero_by_id(MO_GUANYU, pack_id="homebrew")
    assert hero is not None
    assert hero.name == "魔·关羽"
    assert hero.true_name == "关羽"
    assert hero.kingdom is Kingdom.MO and hero.gender.value == "male"
    assert (hero.hp, hero.hp_max) == (4, 6)
    assert hero.enabled is True
    assert hero_skill_ids(MO_GUANYU, pack_id="homebrew") == (
        DUQIN,
        XIANWEI,
        WUMO,
        XIONGBIAN,
    )

    lord_seats = []
    plain_seats = []
    for seed in range(1, 60):
        engine = Engine.new_game(
            seed=seed,
            rule_config=RuleConfig(player_count=4),
            pack=PACK,
            heroes=(MO_GUANYU, "caocao", "liubei", "sunquan"),
        )
        players = engine.state.players
        for player in players:
            if player.hero == MO_GUANYU:
                if player.identity is Identity.LORD:
                    lord_seats.append((player.hp, player.hp_max))
                else:
                    plain_seats.append((player.hp, player.hp_max))
    assert lord_seats and set(lord_seats) == {(5, 7)}, "身份主公 +1：魔·关羽 5/7"
    assert plain_seats and set(plain_seats) == {(4, 6)}, "非主公 4/6"

    engine = _guanyu_engine()
    assert blocked_true_names(engine.state) == {"关羽", "曹操", "刘备", "孙权"}, "在场真名占位"
    versions = {
        hero_by_id(hero_id).true_name
        for hero_id in ("guanyu", "jie_guanyu", "mou_guanyu", "feng_guanyu", MO_GUANYU)
        if hero_by_id(hero_id) is not None
    }
    assert versions == {"关羽"}, "同真名的各版本共用一个屏蔽位（同局排除其他关羽版本）"

    assert skill_level(engine.state, 0, WUMO) == 1, "武魔初始 1 级"
    active = _active(engine, 0)
    assert {DUQIN, XIANWEI, WUMO, XIONGBIAN} <= active, "四技能都在解析面"
    assert MO_ZHELIE not in active, "鸷烈境是独立状态，不占第五条可获得武将技能"


# ---------------------------------------------------------------------------
# T02 毒侵：每次使用 / 打出按产物付一次
# ---------------------------------------------------------------------------


def _duqin_asks(player: _Script) -> list:
    return [
        query
        for query in player.asked("SELECT_OPTION")
        if str(query.skill_id or "").startswith(f"{DUQIN}:")
    ]


def _drive_card(engine: Engine, card, *, play: bool = False, **kwargs) -> list[_Script]:
    """在构造局面上直接开一次使用 / 打出，驱动到结算栈清空；返回各座位脚本。"""
    players = [_Script() for _ in engine.state.players]
    if play:
        engine.play_card(card, source=0, timing=Timing.PLAY_DECLARE)
    else:
        engine.start_use(card, source=0, targets=kwargs.get("targets", (1,)))
    _step_through(engine, players)
    return players


def test_duqin_once_per_product() -> None:
    """T02：真牌 / 转化 / 纯虚拟使用与打出各付 1 次；多素材、多目标仍 1 次；无手牌不能拿装备抵。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    dodge2 = cards_of_type(PACK, "dodge")[1]
    peach = cards_of_type(PACK, "peach")[0]
    barrage = cards_of_type(PACK, "arrow_barrage")[0]
    armor = cards_of_type(PACK, "eight_diagrams")[0]

    # ① 真牌使用：一张【杀】一次。
    engine = _guanyu_engine(hand=(slash, dodge, peach))
    players = _drive_card(engine, engine.state.card(slash), targets=(1,))
    assert len(_duqin_asks(players[0])) == 1, "真牌使用只问一次毒侵"
    assert _duqin_asks(players[0])[0].option_texts == {
        "duqin:lose_hp": "失去1点体力并获得1枚“凶”",
        "duqin:discard": "弃置1张手牌",
    }, "询问载荷带中文文案"
    assert engine.state.player(0).hp == 3 and _xiong(engine, 0) == 1, "默认走 ①：失 1 体得 1 凶"

    # ② 转化使用（武魔同形：单源转化牌）：一次。
    engine = _guanyu_engine(hand=(dodge, peach))
    card = transformed_card(engine.state, (dodge,), "slash")
    players = _drive_card(engine, card, targets=(1,))
    assert len(_duqin_asks(players[0])) == 1, "转化使用只问一次毒侵"

    # ③ 纯虚拟使用：一次。
    engine = _guanyu_engine(hand=(peach,))
    players = _drive_card(engine, pure_virtual_card(engine.state, "dodge"), targets=())
    assert len(_duqin_asks(players[0])) == 1, "纯虚拟使用只问一次毒侵"

    # ④ 纯虚拟打出（PLAY 帧）：一次。
    engine = _guanyu_engine(hand=(peach,))
    players = _drive_card(engine, pure_virtual_card(engine.state, "slash"), play=True)
    assert len(_duqin_asks(players[0])) == 1, "纯虚拟打出只问一次毒侵"

    # ⑤ 多素材转化（两张来源牌）：仍只问一次。
    engine = _guanyu_engine(hand=(dodge, dodge2, peach))
    card = transformed_card(engine.state, (dodge, dodge2), "slash")
    players = _drive_card(engine, card, targets=(1,))
    assert len(_duqin_asks(players[0])) == 1, "多素材转化只问一次"

    # ⑥ 多目标使用（【万箭齐发】打三个目标）：仍只问一次。
    engine = _guanyu_engine(hand=(barrage, peach))
    players = _drive_card(engine, engine.state.card(barrage), targets=(1, 2, 3))
    assert len(_duqin_asks(players[0])) == 1, "多目标使用只问一次"

    # ⑦ 没有可弃手牌：不拿装备抵毒，直接 ①（失 1 体 + 1 凶），装备留在装备区。
    engine = _guanyu_engine(hand=(), equip=(armor,))
    players = _drive_card(engine, pure_virtual_card(engine.state, "slash"), targets=(1,))
    assert _duqin_asks(players[0]) == [], "无可弃手牌 ⇒ 不发弃牌面"
    assert engine.state.player(0).hp == 3, "只执行 ①：失 1 点体力"
    assert _xiong(engine, 0) == 1, "获得 1 枚“凶”"
    assert list(engine.state.player(0).equip) == [armor], "装备区不能拿来抵毒"


# ---------------------------------------------------------------------------
# T03 最后一张手牌：离手 → 凶变② 先摸 2 入境 → 使用时毒侵已失效
# ---------------------------------------------------------------------------


def test_last_card_before_on_use() -> None:
    """T03：最后一张非装备手牌转杀，离手触发凶变②先摸 2 入境，随后使用时毒侵已失效。

    用直接使用（``_drive_card``）把这条判定与回合末重估隔开：同一 ``TURN_END`` 里入境后
    重估到鸷烈境②③ 的路径另由 T19 / T06 ⑥ 覆盖（mo-realm 票 03）。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    engine = _guanyu_engine(hand=(dodge,), turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = _drive_card(
        engine,
        transformed_card(engine.state, (dodge,), "slash"),
        targets=(1,),
    )

    assert not _duqin_asks(players[0]), "毒侵在入境后被锁定技失效 ⇒ 不再发问"
    assert _in_realm(engine, 0), "失去最后一张手牌 ⇒ 凶变②：摸 2 并进入鸷烈境"
    assert len(engine.state.player(0).hand) == 2, "摸 2 张"
    assert _xiong(engine, 0) == 1, "毒侵没发动（没有回填）"
    assert engine.state.player(0).hp == 4, "毒侵没有收取失体的代价"
    assert engine.state.player(1).hp == 3, "那张转出的【杀】造成了 1 点伤害"
    assert DUQIN not in _active(engine, 0), "境内锁定技失效"
    assert WUMO in _active(engine, 0), "非锁定的武魔照常"

    # 对照：本轮额度已用 ⇒ 凶变② 不发动 ⇒ 毒侵照收（此处无可弃手牌 ⇒ 自动 ①）。
    engine = _guanyu_engine(hand=(dodge,))
    mark_round_skill_used(engine.state, 0, XIONGBIAN)
    players = _drive_card(
        engine,
        transformed_card(engine.state, (dodge,), "slash"),
        targets=(1,),
    )
    assert not _in_realm(engine, 0), "本轮额度已用 ⇒ 不入境"
    assert engine.state.player(0).hand == [], "没有摸 2"
    assert engine.state.player(0).hp == 3, "毒侵照收：失 1 点体力"
    assert _xiong(engine, 0) == 1, "毒侵照收：获得 1 枚“凶”"


# ---------------------------------------------------------------------------
# T04 毒侵弃牌 → 失去最后手牌 → 入境；使用最后一张装备牌（含顶替）也算
# ---------------------------------------------------------------------------


def test_duqin_discard_enters_with_equipment() -> None:
    """T04：毒侵弃牌 / 使用最后一张装备牌（含顶替）/ 重铸 / 非装备牌失最后一张手牌都触发凶变②。

    票 11（2026-12-22）改口径：「失去所有手牌」读 **hand-loss**（牌离开手牌区），故
    **使用最后一张装备牌也算**。润微 / 明哲 / 屯田 / 弘援 的「使用装备牌不算失去」是
    `loses_card` 的另一读法，不由本组改动。

    **时序取舍（票 11 明确接受，不宣称对齐）**：装备使用链保持「顶替旧装备 + 新装备落位
    = 一个操作」，其 ``MOVE_AFTER`` 仍在 ``use_after_end`` 派发 ⇒ 装备路径上【毒侵】先结算、
    凶变②后才触发（非装备牌仍在 ``use_choose_target`` 派发，凶变②先于毒侵）。拆开装备操作
    会改 47 条金录像，票 11 的裁定是保留金录像、接受这一格时序差。
    """
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0]
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    armor2 = cards_of_type(PACK, "renwang_shield")[0]
    iron_chain = cards_of_type(PACK_EX, "iron_chain")[0]

    # ① 身上有装备、手牌 2 张：用一张 → 毒侵弃另一张 → 手牌 0 → 凶变②摸 2 入境一次。
    engine = _guanyu_engine(hand=(slash, peach), equip=(armor,))
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _choose("duqin:discard")
    engine.start_use(engine.state.card(slash), source=0, targets=(1,))
    _step_through(engine, players)
    assert _in_realm(engine, 0), "失去最后一张手牌 ⇒ 凶变②：进入鸷烈境"
    assert len(engine.state.player(0).hand) == 2, "摸 2 张"
    assert list(engine.state.player(0).equip) == [armor], "装备保留"
    assert engine.state.player(0).hp == 4, "毒侵选了弃牌，没有失体"
    assert engine.state.player(1).hp == 3, "那张【杀】照常造成伤害"
    records = [
        record
        for record in engine.state.player(0).suppressed_skills
        if record.scope is SkillSuppressionScope.UNTIL_OTHER_DEATH
    ]
    assert len(records) == 1 and records[0].predicate is SkillSuppressionPredicate.ALL_LOCKED, (
        "入境落一条 ALL_LOCKED / UNTIL_OTHER_DEATH 失效记录"
    )
    assert engine.state.player(0).realm_id == MO_ZHELIE, "进境一次（引擎魔境槽上是鸷烈境）"
    assert engine.state.player(0).realm_order > 0, "入境取了一个全局递增的入境序号"
    assert not [
        marker for marker in engine.state.player(0).markers if marker.name == "鸷烈境"
    ], "鸷烈境不再是标记（mo-realm 票 02 去标记化）"

    # ② 只把最后一张装备牌当装备穿上：牌离开手牌区 ⇒ hand-loss ⇒ 凶变②触发；
    #    装备路径的派发仍在 use_after_end ⇒ 【毒侵】先结算（票 11 明确接受的时序差）。
    engine = _guanyu_engine(hand=(armor,))
    players = _drive_card(engine, engine.state.card(armor), targets=())
    assert _in_realm(engine, 0), "使用最后一张装备牌离开手牌区 ⇒ 凶变②入境"
    assert list(engine.state.player(0).equip) == [armor], "装备落位"
    assert len(engine.state.player(0).hand) == 2, "凶变②摸 2"
    assert engine.state.player(0).hp == 3, "装备路径：【毒侵】仍先结算，失 1 点体力"
    assert _xiong(engine, 0) == 1, "毒侵先结算：获得 1 枚凶"
    assert not _duqin_asks(players[0]), "手牌已空 ⇒ 毒侵没有可弃的手牌（不发弃牌面）"

    # ③ 把同一张装备牌从手中转杀：是失去手牌 ⇒ 凶变②先摸 2 入境，毒侵失效。
    engine = _guanyu_engine(hand=(armor,))
    players = _drive_card(
        engine,
        transformed_card(engine.state, (armor,), "slash"),
        targets=(1,),
    )
    assert _in_realm(engine, 0), "从手中转杀 ⇒ 失去最后一张手牌 ⇒ 入境"
    assert len(engine.state.player(0).hand) == 2, "先摸 2 张"
    assert engine.state.player(0).hp == 4, "毒侵已被锁定技失效，没有失体"
    assert list(engine.state.player(0).equip) == [], "那张牌是当杀用掉的，没有上装备"
    assert engine.state.player(1).hp == 3, "转出的【杀】造成 1 点伤害"

    # ④ 顶替：最后一张手牌装备顶掉同槽旧装备 ⇒ 新装备离手 ⇒ hand-loss ⇒ 凶变②；
    #    同样在 use_after_end 派发 ⇒ 【毒侵】先结算；旧装备照常进弃牌堆。
    engine = _guanyu_engine(hand=(armor2,), equip=(armor,))
    players = _drive_card(engine, engine.state.card(armor2), targets=())
    assert _in_realm(engine, 0), "顶替用出的最后一张装备牌离开手牌区 ⇒ 凶变②入境"
    assert list(engine.state.player(0).equip) == [armor2], "新装备落位"
    assert armor in engine.state.discard, "被顶替的旧装备进弃牌堆"
    assert len(engine.state.player(0).hand) == 2, "凶变②摸 2"
    assert engine.state.player(0).hp == 3, "装备路径：【毒侵】仍先结算，失 1 点体力"
    assert _xiong(engine, 0) == 1, "毒侵先结算：获得 1 枚凶"
    assert not _duqin_asks(players[0]), "手牌已空 ⇒ 毒侵没有可弃的手牌（不发弃牌面）"

    # ⑤ 重铸：最后一张牌重铸照旧触发（重铸是失去，不是使用）。
    engine = _guanyu_engine(hand=(iron_chain,), pack=PACK_EX)
    engine.start_reforge(
        Reforge(card=engine.state.card(iron_chain), answers_seq=0), source=0
    )
    _step_through(engine, [_Script() for _ in engine.state.players])
    assert _in_realm(engine, 0), "重铸最后一张手牌 ⇒ 凶变②入境"
    assert len(engine.state.player(0).hand) == 3, "凶变②摸 2 + 重铸摸 1"
    assert iron_chain in engine.state.discard, "重铸的牌进了弃牌堆"

    # ⑥ 非装备牌：最后一张【杀】离手照旧先触发凶变②，毒侵失效（对照）。
    engine = _guanyu_engine(hand=(slash,))
    players = _drive_card(engine, engine.state.card(slash), targets=(1,))
    assert _in_realm(engine, 0), "最后一张非装备手牌离手 ⇒ 凶变②入境"
    assert not _duqin_asks(players[0]), "非装备牌时序不变：凶变②先于毒侵"
    assert engine.state.player(0).hp == 4 and len(engine.state.player(0).hand) == 2
    assert engine.state.player(1).hp == 3, "那张【杀】造成 1 点伤害"


def _use_handler(*, source: int | None = None, product: str | None = None,
                 targets: tuple[int, ...] | None = None):
    """RESPOND / DODGE 应答：提交一条 UseCard（实体来源牌或转化产物）。"""

    def handler(query):
        return _use_action(
            query, source=source, product=product, targets=targets, include_transform=True
        )

    return handler


# ---------------------------------------------------------------------------
# T05 陷围：出刀 → 结算后移凶 → 现查余凶 → 减上限 → 火伤
# ---------------------------------------------------------------------------


def test_xianwei_rereads_marks() -> None:
    """T05：出刀后移凶；毒侵弃牌且还有牌 ⇒ 余 0 无火伤；改付体力再得 1 凶 ⇒ 减上限 + 火伤。"""
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0]
    dodge = cards_of_type(PACK, "dodge")[0]

    # ① 毒侵弃手牌（弃完还有牌）：凶 0 ⇒ 不扣上限、不点火。
    engine = _guanyu_engine(hand=(slash, peach, dodge), turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = _use_handler(source=slash, targets=(1,))
    players[0].handlers["SELECT_OPTION"] = _choose("duqin:discard")
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(e.pending.kind) == "PLAY_PHASE"
        and e.pending.actor == 2,
    )
    assert _xiong(engine, 0) == 0, "出刀结算后移去 1 凶（毒侵弃牌没有再得凶）"
    assert _duqin_asks(players[0]), "毒侵发问过（给出了弃牌面）"
    assert engine.state.player(0).hp == 4 and engine.state.player(0).hp_max == 6, "不扣上限"
    assert not [q for q in players[0].asked("SELECT_OPTION") if str(q.skill_id).startswith(f"{XIANWEI}:")], (
        "余 0 ⇒ 不发火伤目标询问"
    )
    assert [(e.source, e.target, e.amount, e.nature.value) for e in engine.damage_events] == [
        (0, 1, 1, "NORMAL")
    ], "只有那张【杀】的 1 点伤害"

    # ② 毒侵改付体力：凶回来 1 枚 ⇒ 结算后减 1 上限、另点一名角色吃 1 点火焰伤害。
    engine = _guanyu_engine(hand=(slash, peach), turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = _use_handler(source=slash, targets=(1,))
    players[0].handlers["SELECT_OPTION"] = lambda query: (
        _choose("duqin:lose_hp")(query)
        if str(query.skill_id or "").startswith(f"{DUQIN}:")
        else _choose("seat:2")(query)
        if str(query.skill_id or "").startswith(f"{XIANWEI}:")
        else None
    )
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(e.pending.kind) == "PLAY_PHASE"
        and e.pending.actor == 2,
    )
    assert _xiong(engine, 0) == 1, "付体力得 1 凶 ⇒ 结算后仍有凶"
    assert engine.state.player(0).hp == 3, "毒侵失 1 点体力"
    assert engine.state.player(0).hp_max == 5, "结算后仍有凶 ⇒ 减 1 点体力上限"
    assert [(e.source, e.target, e.amount, e.nature.value) for e in engine.damage_events] == [
        (0, 1, 1, "NORMAL"),
        (0, 2, 1, "FIRE"),
    ], "火伤是另一条伤害事件（不是记到那张【杀】上）"
    assert engine.state.player(1).hp == 3 and engine.state.player(2).hp == 3
    fire = engine.damage_events[1]
    assert getattr(fire, "card", None) is None, "技能火伤没有渠道牌"


def _stop_at_play(actor: int):
    """推进器停止条件：下一个到达这一座位的出牌阶段询问。"""
    return lambda e: e.pending is not None and str(e.pending.kind) == "PLAY_PHASE" and e.pending.actor == actor


# ---------------------------------------------------------------------------
# T06 陷围：边界（无牌 / 空城 / 距离 / 被闪 / 上限 1 / 出刀中入境）
# ---------------------------------------------------------------------------


def test_xianwei_corner_cases() -> None:
    """T06：Q1 A 改（**此【杀】结算后**才移凶；无杀结束且不移凶）在六类边界上成立；⑥ 出刀中入境按 mo-realm 票 03 重估。"""
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    armor = cards_of_type(PACK, "eight_diagrams")[0]

    # ① 无牌：没真的出杀 ⇒ **不移凶**，直接结束，不点火。
    engine = _guanyu_engine(hand=(), turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_play(2))
    assert _xiong(engine, 0) == 1, "没出杀就不移凶（新牌面：此杀结算后才移）"
    assert not [q for q in players[0].asked("RESPOND")], "没有合法候选不发死询问"
    assert not players[0].asked("SELECT_OPTION"), "没有火伤目标询问"
    assert engine.damage_events == () and engine.state.player(0).hp_max == 6

    # ② 空城（无手牌、有装备）：武魔把装备转成【杀】⇒ 强制窗口仍成立。
    engine = _guanyu_engine(hand=(), equip=(armor,), turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = _use_handler(product="slash", targets=(1,))
    players[0].handlers["SELECT_OPTION"] = _choose("seat:2")
    run_queries(engine, players, _stop_at_play(2))
    asks = [q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.XIANWEI"]
    assert asks, "武魔能把装备转成【杀】⇒ 窗口必须发出"
    assert _xiong(engine, 0) == 1, "毒侵（自动 ①，无手牌可弃）补回 1 凶"
    assert engine.state.player(0).hp == 3, "毒侵失 1 点体力"
    assert engine.state.player(0).hp_max == 5, "出刀结算后仍有凶 ⇒ 减 1 点上限"
    assert [(e.target, e.nature.value) for e in engine.damage_events] == [
        (1, "NORMAL"),
        (2, "FIRE"),
    ]
    assert engine.state.player(1).hp == 3, "装备转出的【杀】打中该回合角色"

    # ③ 距离外：4 人局另一座位（距离 2）的回合末，陷围的【杀】无距离限制照常出。
    engine = _guanyu_engine(hand=(slash, peach, dodge), turn_seat=2)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = _use_handler(source=slash, targets=(2,))
    players[0].handlers["SELECT_OPTION"] = _choose("duqin:discard")
    run_queries(engine, players, _stop_at_play(3))
    assert engine.state.player(2).hp == 3, "距离 2 也能出【杀】并命中（无距离限制）"

    # ④ 被闪：杀被【闪】抵消，仍检查余凶 ⇒ 减上限 + 火伤照旧（座位 1 用**另一张**【闪】，
    #    不能与 G 手里的那张同 id：重复 card id 会被引擎判成 G 失去最后手牌 ⇒ 凶变②入境）。
    engine = _guanyu_engine(hand=(slash, peach, dodge), turn_seat=1)
    seat1_dodge = cards_of_type(PACK, "dodge")[1]
    engine.state.player(1).hand.append(seat1_dodge)
    _add_xiong(engine, 0, 2)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = _use_handler(source=slash, targets=(1,))
    players[1].handlers["DODGE"] = _use_handler(source=seat1_dodge)
    players[0].handlers["SELECT_OPTION"] = lambda query: (
        _choose("duqin:discard")(query)
        if str(query.skill_id or "").startswith(f"{DUQIN}:")
        else _choose("seat:2")(query)
        if str(query.skill_id or "").startswith(f"{XIANWEI}:")
        else None
    )
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(1).hp == 4, "【闪】抵消了那张【杀】"
    assert engine.state.player(0).hp_max == 5, "被闪后仍看余凶（1 枚）⇒ 减 1 上限"
    assert [(e.target, e.nature.value) for e in engine.damage_events] == [(2, "FIRE")], (
        "只有火伤一条伤害事件（杀被抵消）"
    )

    # ⑤ 上限 1：减到 0 ⇒ 直接死亡（不进濒死、不求桃、不点火、凶变②救不了）。
    engine = _guanyu_engine(hand=(slash, peach, dodge), turn_seat=1)
    engine.state.player(0).hp = 1
    engine.state.player(0).hp_max = 1
    _add_xiong(engine, 0, 2)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = _use_handler(source=slash, targets=(1,))
    players[0].handlers["SELECT_OPTION"] = _choose("duqin:discard")
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(0).alive is False, "上限降至 0 ⇒ 直接死亡"
    assert not [q for q in players[0].asked("PEACH")], "直接死亡不进濒死、不求桃"
    assert not players[0].asked("SELECT_OPTION")[1:], "死亡后不再发火伤目标询问"
    assert [e.nature.value for e in engine.damage_events] == ["NORMAL"], "没有火伤"
    assert not _in_realm(engine, 0), "凶变②没有以濒死救援（本来就绕开了濒死）"

    # ⑥ 出刀中入境（mo-realm 票 03：通用重估）：最后一手牌出【杀】⇒ 凶变②先摸 2 入境；
    #    陷围整段跑完（收尾照旧），**同一回合末**重估到鸷烈境②（③ 随 T 的凶数起）。
    engine = _guanyu_engine(hand=(slash,), turn_seat=1)
    _add_xiong(engine, 0, 2)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(1,))
        if str(query.cause) == "WindowCause.XIANWEI"
        else _use_action(query, product="slash", targets=(1,), include_transform=True)
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    players[0].handlers["SELECT_OPTION"] = _choose("seat:3")
    players[1].handlers["SELECT_OPTIONS"] = _choose_set(("zhelie:1",))
    run_queries(engine, players, _stop_at_play(2))
    assert _in_realm(engine, 0), "出刀途中入境"
    assert engine.state.player(0).hp_max == 5, "陷围收尾照旧：仍减 1 上限"
    assert [(e.target, e.nature.value) for e in engine.damage_events] == [
        (1, "NORMAL"),
        (3, "FIRE"),
        (1, "NORMAL"),
    ], "陷围那一刀 + 火伤照旧；同一回合末重估到鸷烈境②那一刀"
    assert [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.ZHELIE"
    ], "同一回合末重估到鸷烈境②"
    assert len(_stop_at_realm_clear_queries(players)) == 1, "鸷烈境③只清算一次"


# ---------------------------------------------------------------------------
# T07 武魔：来源与产物
# ---------------------------------------------------------------------------


def _wumo_actions(query) -> list:
    return [
        action
        for action in (getattr(query, "transform_actions", ()) or ())
        if isinstance(action, (UseCard, PlayCard))
        and getattr(action.card, "is_virtual", False)
    ]


def test_wumo_sources_and_products() -> None:
    """T07：手牌 / 装备各三种产物；拒判定区与假来源；五扇窗口都能转；一级受距离约束。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    peach = cards_of_type(PACK, "peach")[0]
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    crossbow = cards_of_type(PACK, "crossbow")[0]
    indulgence = cards_of_type(PACK, "indulgence")[0]
    barbarian = cards_of_type(PACK, "barbarian_invasion")[0]
    duel = cards_of_type(PACK, "duel")[0]
    borrowed = cards_of_type(PACK, "borrowed_sword")[0]

    # ① 出牌阶段：来源 = 手牌 ∪ 装备区（不含判定区 / 别人的牌 / 牌堆）；产物三种【杀】。
    engine = _guanyu_engine(hand=(dodge,), equip=(armor,))
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_play(0))
    query = engine.pending
    assert str(query.kind) == "PLAY_PHASE"
    transforms = _wumo_actions(query)
    assert transforms, "出牌阶段应铺出武魔转化候选"
    given = {dodge, armor}
    assert {int(a.card.virtual_sources[0]) for a in transforms} == set(engine.state.player(0).hand) | given, (
        "来源 = 手牌 ∪ 装备区（含摸牌阶段摸到的两张）"
    )
    assert {a.card.type for a in transforms} == {"slash", "fire_slash", "thunder_slash"}
    assert {int(t) for a in transforms for t in a.targets} == {1, 3}, "一级：只能到距离 1 的座位"
    assert not [a for a in transforms if len(a.targets) != 1], "【杀】每次一个目标"

    # ② 判定区不算来源、别的手牌不算假来源：在陷围的强制窗口里看同一份候选。
    engine = _guanyu_engine(hand=(dodge,), judge=(indulgence,), turn_seat=1)
    engine.state.player(2).hand.append(peach)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(e.pending.kind) == "RESPOND"
        and str(e.pending.cause) == "WindowCause.XIANWEI",
    )
    query = engine.pending
    sources = {int(a.card.virtual_sources[0]) for a in _wumo_actions(query)}
    assert sources == {dodge}, "判定区 / 别人的手牌都不是来源"
    assert list(engine.state.player(0).judge) == [indulgence], "判定区的牌还在，只是不能当来源"

    # ③ 南蛮入侵：武魔可把最后一张手牌转【杀】**打出** ⇒ 离手入境；同一回合末魔境②也铺转化候选。
    engine = _guanyu_engine(hand=(dodge,), turn_seat=1)
    engine.state.player(1).hand.append(barbarian)
    players = [_Script() for _ in range(4)]
    players[1].handlers["PLAY_PHASE"] = lambda query: _use_action(
        query, source=barbarian
    )
    players[0].handlers["RESPOND"] = lambda query: (
        _play_action(query, product="slash")
        if str(query.cause) == "WindowCause.BARBARIAN_INVASION"
        else None
    )
    run_queries(engine, players, _stop_at_play(2))
    barbarian_asks = [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.BARBARIAN_INVASION"
    ]
    assert barbarian_asks and _wumo_actions(barbarian_asks[0]), "南蛮窗口铺出转化的【杀】"
    assert _in_realm(engine, 0), "把最后一张手牌转【杀】打出 ⇒ 凶变②入境"
    zhelie_asks = [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.ZHELIE"
    ]
    assert zhelie_asks, "魔境②的强制窗口"
    zhelie = _wumo_actions(zhelie_asks[0])
    assert zhelie, "魔境②也铺武魔转化候选"
    assert {int(t) for a in zhelie for t in a.targets} <= {1, 3}, "魔境②遵守实际距离（一级）"

    # ④ 决斗：武魔把一张牌转【杀】打出响应。
    engine = _guanyu_engine(hand=(dodge, peach), turn_seat=1)
    engine.state.player(1).hand.append(duel)
    players = [_Script() for _ in range(4)]
    players[1].handlers["PLAY_PHASE"] = lambda query: _use_action(
        query, source=duel, targets=(0,)
    )
    players[0].handlers["RESPOND"] = lambda query: (
        _play_action(query, source=dodge, product="slash")
        if str(query.cause) == "WindowCause.DUEL"
        else None
    )
    run_queries(engine, players, _stop_at_play(2))
    duel_asks = [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.DUEL"
    ]
    assert duel_asks and _wumo_actions(duel_asks[0]), "决斗窗口铺出转化的【杀】"
    assert dodge not in engine.state.player(0).hand, "那张【闪】当作【杀】打出，离开了手牌"

    # ⑤ 借刀杀人：被迫使用的窗口同样铺武魔转化候选（固定目标 = Bn）。
    engine = _guanyu_engine(hand=(dodge, peach), equip=(crossbow,), turn_seat=0)
    engine.start_use(
        engine.state.card(borrowed), source=1, targets=(0,), designations=(1,)
    )
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=dodge, product="slash", include_transform=True)
        if str(query.cause) == "WindowCause.BORROWED_SWORD"
        else None
    )
    _step_through(engine, players)
    borrowed_asks = [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.BORROWED_SWORD"
    ]
    assert borrowed_asks, "借刀窗口问持刀者"
    assert _wumo_actions(borrowed_asks[0]), "借刀窗口铺出转化的【杀】"
    assert engine.state.player(1).hp == 3, "转化的【杀】打中了被指定的 Bn"
    assert list(engine.state.player(0).equip) == [crossbow], "没有交出武器"


# ---------------------------------------------------------------------------
# T08 武魔二级：本回合使用序号与第二次摸 1
# ---------------------------------------------------------------------------


def _level(engine: Engine, level: int) -> None:
    assert engine.upgrade_skill(0, WUMO, level - 1) is True
    assert skill_level(engine.state, 0, WUMO) == level


def _play_next(engine: Engine, players: list, handler) -> None:
    """在当前 PLAY_PHASE 询问上提交 ``handler`` 的答案，再驱动回下一个 PLAY_PHASE。"""
    query = engine.pending
    assert query is not None and str(query.kind) == "PLAY_PHASE"
    players[0].handlers["PLAY_PHASE"] = handler
    engine.submit(players[0].respond(query))
    run_queries(engine, players, _stop_at_play(0))


def _use_card(source: int, targets: tuple[int, ...]):
    return lambda query: _use_action(query, source=source, targets=targets)


def _convert(source: int, targets: tuple[int, ...]):
    return lambda query: _use_action(
        query, source=source, product="slash", targets=targets, include_transform=True
    )


def _pick_card(card_id: int):
    """SELECT_CARDS 应答：挑包含实体 ``card_id`` 的那条候选。"""

    def handler(query):
        for action in query.legal_actions:
            if not isinstance(action, SelectCards):
                continue
            for index in action.picks:
                card = getattr(query.slots[index], "card", None)
                if card is not None and card.card_id == card_id:
                    return action
        return None

    return handler


def test_wumo_second_use_by_identity() -> None:
    """T08：第 1/2/3 次转化使用只在第 2 张整次结束摸 1；打出 / 原生杀不计；换回合重置。"""
    dodge = cards_of_type(PACK, "dodge")
    dodge_a, dodge_b, dodge_c, dodge_d = dodge[:4]
    peach = cards_of_type(PACK, "peach")[0]
    crossbow = cards_of_type(PACK, "crossbow")[0]

    # ① 三次转化使用（连弩解除出牌次数限制）：只有第二张整次结束摸 1。
    engine = _guanyu_engine(hand=(dodge_a, dodge_b, dodge_c, dodge_d), equip=(crossbow,), hp=6)
    _level(engine, 2)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _choose("duqin:lose_hp")
    run_queries(engine, players, _stop_at_play(0))
    assert len(engine.state.player(0).hand) == 6, "起始 4 + 摸牌阶段 2"
    counts = []
    for source, target in ((dodge_a, 1), (dodge_b, 2), (dodge_c, 3)):
        _play_next(engine, players, _convert(source, (target,)))
        counts.append(len(engine.state.player(0).hand))
    assert counts == [5, 5, 4], (
        "第 1 次不摸（-1）、第 2 次摸 1（-1+1）、第 3 次不摸（-1）"
    )

    # ② 换回合：序号重计 —— 新回合的第 1 次不摸、第 2 次才摸。
    engine.state.turn_seq += 1
    _play_next(engine, players, _convert(dodge_d, (1,)))
    assert len(engine.state.player(0).hand) == 3, "换回合后的第 1 次：不摸"
    fresh = [card for card in engine.state.player(0).hand if card != dodge_d]
    _play_next(engine, players, _convert(fresh[0], (2,)))
    assert len(engine.state.player(0).hand) == 3, "换回合后的第 2 次：摸 1"

    # ③ 转化打出与原生【杀】都不计入：同回合里先打出、再用原生杀，随后两次转化
    #    仍按第 1 / 第 2 次算（后者才摸 1）。
    slash = cards_of_type(PACK, "slash")[0]
    slash2 = cards_of_type(PACK, "slash")[1]
    duel = cards_of_type(PACK, "duel")[0]
    engine = _guanyu_engine(
        hand=(slash, duel, dodge_a, dodge_b, dodge_c, dodge_d, peach),
        equip=(crossbow,),
        hp=6,
        turn_seat=0,
    )
    _level(engine, 2)
    engine.state.player(1).hand.append(slash2)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _choose("duqin:lose_hp")
    players[1].handlers["RESPOND"] = lambda query: _play_action(query, source=slash2)
    players[0].handlers["RESPOND"] = lambda query: (
        _play_action(query, source=dodge_a, product="slash")
        if str(query.cause) == "WindowCause.DUEL"
        else None
    )
    run_queries(engine, players, _stop_at_play(0))
    assert len(engine.state.player(0).hand) == 9, "起始 7 + 摸牌阶段 2"
    # ① 出【决斗】：被决斗者出【杀】后，G 用武魔把一张手牌转【杀】**打出**（不计入）。
    _play_next(engine, players, _use_card(duel, (1,)))
    assert len(engine.state.player(0).hand) == 7, "决斗 -1；转化的【杀】打出 -1"
    assert engine.state.player(1).hp == 3, "被决斗者没再出【杀】⇒ 受 1 点伤害"
    # ② 原生【杀】：不计入。
    _play_next(engine, players, _use_card(slash, (1,)))
    assert len(engine.state.player(0).hand) == 6, "原生【杀】 -1"
    # ③ 两次转化：第 1 次不摸、第 2 次摸 1。
    _play_next(engine, players, _convert(dodge_b, (2,)))
    assert len(engine.state.player(0).hand) == 5, "第 1 次转化：不摸（打出与原生杀都不计入）"
    _play_next(engine, players, _convert(dodge_c, (3,)))
    assert len(engine.state.player(0).hand) == 5, "第 2 次转化：摸 1"

    # ④ 第二刀嵌套第三刀：摸牌时点在外层（第二刀）整次结束，不在内层（第三刀）结束。
    engine = _guanyu_engine(
        hand=(dodge_a, dodge_b, dodge_c, dodge_d, slash),
        equip=(crossbow,),
        hp=6,
    )
    _level(engine, 3)
    engine.state.player(1).hand.extend(dodge[4:7])
    _add_xiong(engine, 1, 2, owner=0)
    players = [_Script() for _ in range(4)]
    chase_prompts: list = []

    def choose(query):
        skill = str(query.skill_id or "")
        if skill.startswith(f"{WUMO}:chase"):
            chase_prompts.append(query)
            if len(chase_prompts) == 1:
                return find_action(query, lambda a: isinstance(a, Pass))
            return _choose("wumo:chase")(query)
        return _choose("duqin:lose_hp")(query)

    players[0].handlers["SELECT_OPTION"] = choose
    players[0].handlers["SELECT_CARDS"] = _pick_card(slash)
    players[1].handlers["DODGE"] = lambda query: _use_action(query)
    run_queries(engine, players, _stop_at_play(0))
    assert len(engine.state.player(0).hand) == 7, "起始 5 + 摸牌阶段 2"
    _play_next(engine, players, _convert(dodge_a, (1,)))
    assert len(engine.state.player(0).hand) == 6, "第一刀：不摸"
    before = len(engine.records)
    _play_next(engine, players, _convert(dodge_b, (1,)))
    assert len(chase_prompts) == 2, "第二刀被闪后问过追杀（接受一次、拒绝一次）"
    assert len(engine.state.player(0).hand) == 5, "第二刀：-1 来源、-1 追杀供牌、+1 摸牌"
    stepped = list(engine.records[before:])
    use_pushes = [
        record.frame_id
        for record in stepped
        if getattr(record, "kind", "") == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.USE
    ]
    use_pops = {
        record.frame_id: record.seq
        for record in stepped
        if getattr(record, "kind", "") == "frame"
        and record.op == "pop"
        and record.frame_kind is FrameKind.USE
    }
    draws = [
        record
        for record in stepped
        if getattr(record, "kind", "") == "delta"
        and getattr(record, "delta_type", "") == "card_move"
        and record.to_zone.zone.value == "hand"
        and record.from_zone.zone.value == "deck"
        and record.owner == 0
    ]
    assert use_pushes and len(draws) == 1, "恰好一次摸牌"
    outer_id = use_pushes[0]
    draw = draws[0]
    assert draw.frame_id == outer_id, "摸牌挂在第二刀那一层 USE 帧上"
    nested = [frame_id for frame_id in use_pops if frame_id != outer_id]
    assert nested, "第二刀里嵌套了第三刀（USE 帧）"
    assert any(use_pops[frame_id] < draw.seq for frame_id in nested), (
        "内层（第三刀）在摸牌之前就已结束，但摸牌没有在那时发生"
    )
    assert draw.seq < use_pops[outer_id], "摸牌在外层（第二刀）整次结束之前"


# ---------------------------------------------------------------------------
# T09 武魔三级：追杀只在真被闪且目标有“凶”时给
# ---------------------------------------------------------------------------


def _chase_script(
    accept: bool,
    card: int | None = None,
    *,
    product: str | None = None,
    target: int | None = None,
) -> dict:
    """SELECT_OPTION / RESPOND 的追杀应答：拒绝，或确认并在追杀的【杀】窗口交出一张牌。

    追杀的【杀】那一步是响应窗口（``WindowCause.WUMO_CHASE``）：实体牌直选（``product``
    缺省）与武魔转化清单（``product`` = ``slash`` / ``fire_slash`` / ``thunder_slash``）
    都由这条应答覆盖。
    """
    handlers: dict = {}

    def choose(query):
        skill = str(query.skill_id or "")
        if skill.startswith(f"{WUMO}:chase"):
            if accept:
                return _choose("wumo:chase")(query)
            return find_action(query, lambda a: isinstance(a, Pass))
        if skill.startswith(f"{DUQIN}:"):
            return _choose("duqin:lose_hp")(query)
        if skill.startswith(f"{XIANWEI}:"):
            return _choose("seat:2")(query)
        return None

    handlers["SELECT_OPTION"] = choose
    if accept and card is not None:

        def respond(query):
            if str(getattr(query, "cause", "")) != "WindowCause.WUMO_CHASE":
                return None
            return _use_action(
                query,
                source=card,
                product=product,
                targets=None if target is None else (target,),
                include_transform=True,
            )

        handlers["RESPOND"] = respond
    return handlers


def test_chase_uses_targets_mark() -> None:
    """T09：真被闪 + 目标有“凶”才给追杀；取消不扣，确认扣目标 1；续杀是新刀。"""
    dodge = cards_of_type(PACK, "dodge")
    dodge_a, dodge_b, dodge_c = dodge[:3]
    seat1_dodge = dodge[4]
    seat2_dodge = dodge[5]
    slash = cards_of_type(PACK, "slash")[0]

    # ① 取消：不扣“凶”、不再出刀、也不多付牌。
    engine = _guanyu_engine(hand=(dodge_a, slash), hp=6)
    _level(engine, 3)
    engine.state.player(1).hand.append(seat1_dodge)
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    for key, value in _chase_script(accept=False).items():
        players[0].handlers[key] = value
    players[1].handlers["DODGE"] = lambda query: _use_action(query)
    run_queries(engine, players, _stop_at_play(0))
    _play_next(engine, players, _convert(dodge_a, (1,)))
    assert _xiong(engine, 1, owner=0) == 1, "取消追杀：不扣目标的“凶”"
    assert len(engine.state.player(0).hand) == 3, "起始 2 + 摸牌 2，只付了转化来源 1 张（没有供牌）"
    assert engine.state.player(1).hp == 4, "被【闪】抵消，没有伤害"

    # ② 确认：扣目标 1 枚“凶”，并真的再出刀（新刀）。
    engine = _guanyu_engine(hand=(dodge_b, slash), hp=6)
    _level(engine, 3)
    engine.state.player(1).hand.append(dodge[6])
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    for key, value in _chase_script(accept=True, card=slash).items():
        players[0].handlers[key] = value
    players[1].handlers["DODGE"] = lambda query: _use_action(query)
    run_queries(engine, players, _stop_at_play(0))
    before = len(engine.records)
    _play_next(engine, players, _convert(dodge_b, (1,)))
    assert _xiong(engine, 1, owner=0) == 0, "确认追杀 ⇒ 移去目标 1 枚“凶”"
    assert engine.state.player(1).hp == 3, "新的一刀造成 1 点伤害"
    assert len(engine.state.player(0).hand) == 2, "转化来源 + 追杀供牌各 1 张"
    stepped = list(engine.records[before:])
    use_pushes = [
        record.frame_id
        for record in stepped
        if getattr(record, "kind", "") == "frame"
        and record.op == "push"
        and record.frame_kind is FrameKind.USE
    ]
    assert len([fid for fid in use_pushes if fid]) >= 3, "原刀 / 闪 / 续杀各是一层 USE"

    # ③ 目标没有“凶”：被闪也不问追杀。
    engine = _guanyu_engine(hand=(dodge_c, slash), hp=6)
    _level(engine, 3)
    engine.state.player(1).hand.append(seat1_dodge)
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_play(0))
    _play_next(engine, players, _convert(dodge_c, (1,)))
    assert not [
        q
        for q in players[0].asked("SELECT_OPTION")
        if str(q.skill_id or "").startswith(f"{WUMO}:chase")
    ], "目标没有“凶” ⇒ 不问追杀"

    # ④ 续杀是新刀：鸷烈境②的出刀被闪 → 追杀那一刀不再继承魔境的“给凶”。
    engine = _guanyu_engine(hand=(dodge_a, slash), hp=6, turn_seat=1)
    _level(engine, 3)
    _enter_zhelie(engine, 0)
    engine.state.player(2).hand.append(seat2_dodge)
    _add_xiong(engine, 2, 2, owner=0)
    players = [_Script() for _ in range(4)]
    for key, value in _chase_script(accept=True, card=slash).items():
        players[0].handlers[key] = value
    players[2].handlers["DODGE"] = lambda query: _use_action(query)
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=dodge_a, product="slash", targets=(2,), include_transform=True)
        if str(query.cause) == "WindowCause.ZHELIE"
        else _use_action(query, source=slash, include_transform=True)
        if str(query.cause) == "WindowCause.WUMO_CHASE"
        else None
    )
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(2).hp == 3, "追杀的新刀造成 1 点伤害"
    assert _xiong(engine, 2, owner=0) == 1, (
        "魔境②只在它自己那一刀造成伤害后给凶：追杀的续杀没有魔境标记 ⇒ 不再给凶"
    )
    assert not _duqin_asks(players[0]), "境内毒侵失效（也是新刀没有额外特权的一面）"


def test_the_chase_slash_can_choose_its_wumo_product_and_chain() -> None:
    """用户 2026-12-15 报障：追杀的【杀】选不了武魔属性；第二刀乃至后续追杀也要能自选属性。

    旧实现把 W6 做成 `SELECT_CARDS` 的“提供一张 B”面：一张来源牌只映射到第一个产物
    （普通杀）⇒ 追杀的杀没有属性可选。现在 W6 是响应窗口 `WindowCause.WUMO_CHASE`（与
    陷围 / 鸷烈境②同一个 `_mandatory_slash` 面，`count_exempt` + `counts=False` 豁免次数）：
    转化清单里普通 / 火 / 雷三样都在，且每一刀被【闪】抵消后都能再追（Q4：若再次通过武魔
    转化，可再触发三级）。
    """
    dodge = cards_of_type(PACK, "dodge")
    slash = cards_of_type(PACK, "slash")[0]

    engine = _guanyu_engine(hand=(dodge[0], slash), hp=6)
    _level(engine, 3)
    engine.state.player(1).hand.extend((dodge[4], dodge[5]))
    _add_xiong(engine, 1, 2, owner=0)
    players = [_Script() for _ in range(4)]
    for key, value in _chase_script(accept=True).items():
        players[0].handlers[key] = value
    players[1].handlers["DODGE"] = lambda query: _use_action(query)
    run_queries(engine, players, _stop_at_play(0))

    picked: list[str] = []

    def respond(query):
        if str(getattr(query, "cause", "")) != "WindowCause.WUMO_CHASE":
            return None
        wanted = ("fire_slash", "thunder_slash")[len(picked)]
        transforms = tuple(getattr(query, "transform_actions", ()) or ())
        kinds = {
            action.card.type
            for action in transforms
            if isinstance(action, UseCard) and action.card.is_virtual
        }
        assert {"slash", "fire_slash", "thunder_slash"} <= kinds, (
            f"追杀窗口要铺出武魔的三种产物（普通 / 火 / 雷）：{sorted(kinds)}"
        )
        pool = [
            action
            for action in transforms
            if isinstance(action, UseCard)
            and action.card.is_virtual
            and action.card.type == wanted
            and tuple(action.targets) == (1,)
        ]
        assert pool, f"追杀窗口缺 {wanted} 的转化候选"
        picked.append(wanted)
        return pool[0]

    players[0].handlers["RESPOND"] = respond
    _play_next(engine, players, _convert(dodge[0], (1,)))

    assert picked == ["fire_slash", "thunder_slash"], (
        f"第一刀（武魔转化）被闪 → 追杀用火杀；第二刀（也是转化）被闪 → 再用雷杀：{picked}"
    )
    assert engine.state.player(1).hp == 3, "雷杀那刀命中（1 点伤害）"
    assert _xiong(engine, 1, owner=0) == 0, "两次追杀各移去目标 1 枚“凶”"
    assert engine.state.player(0).card_use_counts.get("slash", 0) == 1, (
        "追杀豁免次数：两刀 chasing 都不记入出牌阶段【杀】次数"
    )
    assert [(e.source, e.target, e.amount, e.nature.value) for e in engine.damage_events] == [
        (0, 1, 1, "THUNDER")
    ], "只有第三刀（雷杀）命中"


def test_qinglong_manifest_offers_wumo_products() -> None:
    """【青龙偃月刀】的提供清单：同一来源能转出武魔三种【杀】时，多出产物步（可自选属性）。

    用户 2026-12-16 报障：青龙刀续杀选不了武魔的属性。根因是 `PickProvide` 的提供面在
    预发动清单里按来源只保留一个产物（普通【杀】）；现在产物维（token = 产物牌名 id）
    由清单 / 复合动作校验 / 运行时追问三处共用。
    """
    dodge = cards_of_type(PACK, "dodge")[0]
    green = cards_of_type(PACK, "green_dragon_blade")[0]
    engine = _guanyu_engine(hand=(dodge,), equip=(green,))

    steps = preactivation_for(
        engine.state,
        0,
        "equip.green_dragon_blade",
        timing=Timing.RESOLVE_BEFORE_EFFECT,
    )
    assert [step.name for step in steps] == ["card", "product"], (
        "青龙刀提供步要带上“选产物”的第二步"
    )
    product = steps[1]
    row = next((pool for pool in product.pool if pool.when == (str(dodge),)), None)
    assert row is not None, f"产物步要按来源牌 id 分行：{product.pool}"
    assert set(row.options) == {"slash", "fire_slash", "thunder_slash"}, (
        f"武魔的三种【杀】都要可选：{row.options}"
    )
    assert validate_activation(
        engine.state,
        0,
        "equip.green_dragon_blade",
        (dodge,),
        ("fire_slash",),
        timing=Timing.RESOLVE_BEFORE_EFFECT,
    ) is None, "选火【杀】之后的复合动作必须被放行"
    bad = validate_activation(
        engine.state,
        0,
        "equip.green_dragon_blade",
        (dodge,),
        ("bogus",),
        timing=Timing.RESOLVE_BEFORE_EFFECT,
    )
    assert bad and "产物" in bad, f"产物不在该来源的闭集内要被拒：{bad}"
    missing = validate_activation(
        engine.state,
        0,
        "equip.green_dragon_blade",
        (dodge,),
        (),
        timing=Timing.RESOLVE_BEFORE_EFFECT,
    )
    assert missing and "产物" in missing, "多产物来源不给产物 choice 要被拒，不能默认普通杀"

    # 预览端点（前端逐步填清单时读它）：产物步要能列出三种产物，填完能提交。
    flow = flow_for(
        "equip.green_dragon_blade",
        Timing.RESOLVE_BEFORE_EFFECT,
        state=engine.state,
        owner=0,
    )
    assert flow is not None
    editing = preview_step(
        flow,
        engine.state,
        0,
        [("card", (dodge,)), ("product", ())],
        steps=steps,
    )
    assert editing.name == "product" and set(editing.options) == {
        "slash",
        "fire_slash",
        "thunder_slash",
    }, f"预览的产物步候选：{editing}"
    filled = preview_step(
        flow,
        engine.state,
        0,
        [("card", (dodge,)), ("product", ("fire_slash",))],
        steps=steps,
    )
    assert filled.can_submit, f"选完来源与产物后清单应可提交：{filled}"


def _qinglong_engine(hand: tuple[int, ...], equip: tuple[int, ...]):
    """构造可以在出牌链里触发青龙偃月刀接缝的局面：座位 1 有一张【闪】。"""
    green = cards_of_type(PACK, "green_dragon_blade")[0]
    slash = cards_of_type(PACK, "slash")[0]
    engine = _guanyu_engine(hand=hand, equip=(green, *equip))
    engine.state.player(1).hand = [cards_of_type(PACK, "dodge")[1]]
    return engine, slash


def test_qinglong_uses_selected_wumo_product() -> None:
    """青龙刀续杀走**预发动清单**时，选火【杀】就真的打出火【杀】（而不是普通【杀】）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, slash = _qinglong_engine((cards_of_type(PACK, "slash")[0], dodge), ())
    players = [_Script() for _ in range(4)]

    def actor0(query):
        kind = str(query.kind)
        if kind == "SELECT_OPTION" and "duqin:lose_hp" in tuple(query.options or ()):
            return find_action(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "duqin:lose_hp",
            )
        if kind == "SKILL_ACTIVATION" and query.skill_id == "equip.green_dragon_blade":
            return ActivateSkill(
                skill_id="equip.green_dragon_blade",
                picks=(dodge,),
                choices=("fire_slash",),
                answers_seq=query.seq,
            )
        return None

    players[0].handlers["SELECT_OPTION"] = actor0
    players[0].handlers["SKILL_ACTIVATION"] = actor0
    players[1].handlers["DODGE"] = lambda query: find_action(
        query, lambda action: isinstance(action, UseCard)
    )
    engine.start_use(engine.state.card(slash), source=0, targets=(1,))
    _step_through(engine, players)

    assert [(e.target, e.nature.value) for e in engine.damage_events] == [
        (1, "FIRE")
    ], "青龙续杀应是以武魔转化的火【杀】，不是普通【杀】"
    assert _in_realm(engine, 0), "最后一张手牌离手 ⇒ 凶变②进入鸷烈境"


def test_qinglong_runtime_provide_asks_for_product() -> None:
    """未走预发动清单时：提供面的来源牌有多产物 ⇒ 引擎再问一次产物（运行时同一口径）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    engine, slash = _qinglong_engine((cards_of_type(PACK, "slash")[0], dodge), ())
    players = [_Script() for _ in range(4)]
    seen: dict[str, object] = {}

    def actor0(query):
        kind = str(query.kind)
        if kind == "SELECT_OPTION" and "duqin:lose_hp" in tuple(query.options or ()):
            return find_action(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "duqin:lose_hp",
            )
        if kind == "SKILL_ACTIVATION" and query.skill_id == "equip.green_dragon_blade":
            return find_action(query, lambda action: isinstance(action, ActivateSkill))
        if kind == "SELECT_CARDS" and getattr(query, "provide_type", None) == "slash":
            from sgs_web.projection import virtual_index

            seen["aliases"] = virtual_index(query, engine.state)
            index = next(
                i
                for i, slot in enumerate(query.slots)
                if slot.card is not None and tuple(slot.card.virtual_sources) == (dodge,)
            )
            return find_action(
                query,
                lambda action: isinstance(action, SelectCards)
                and tuple(action.picks) == (index,),
            )
        if kind == "SELECT_OPTION" and "fire_slash" in tuple(query.options or ()):
            return find_action(
                query,
                lambda action: isinstance(action, SelectOption)
                and action.choice == "fire_slash",
            )
        return None

    for key in ("SELECT_OPTION", "SKILL_ACTIVATION", "SELECT_CARDS"):
        players[0].handlers[key] = actor0
    players[1].handlers["DODGE"] = lambda query: find_action(
        query, lambda action: isinstance(action, UseCard)
    )
    engine.start_use(engine.state.card(slash), source=0, targets=(1,))
    _step_through(engine, players)

    asks = [
        query
        for query in players[0].queries
        if str(query.kind) == "SELECT_OPTION"
        and "fire_slash" in tuple(query.options or ())
    ]
    assert asks, "同一来源的三个武魔产物必须在运行时追一次产物选择"
    aliases = seen.get("aliases") or {}
    assert aliases.get(str(dodge)) and all(
        WUMO in alias["skill_ids"] for alias in aliases[str(dodge)]
    ), f"提供面上的武魔别名必须归属武魔（技能按钮才点得亮）：{aliases.get(str(dodge))}"
    assert [(e.target, e.nature.value) for e in engine.damage_events] == [
        (1, "FIRE")
    ], "运行时选火【杀】也真的打出火【杀】"


# ---------------------------------------------------------------------------
# T10 武魔四级：移自己的“凶”令伤害 +1
# ---------------------------------------------------------------------------


def _damage_choice(query, duqin: str = "duqin:discard"):
    """四级增伤确认（每个直接目标各问一次）；毒侵走 ``duqin``（缺省弃牌，免得白得“凶”）。"""
    skill = str(query.skill_id or "")
    if skill.startswith(f"{WUMO}:damage"):
        return _choose("wumo:damage")(query)
    if skill.startswith(f"{DUQIN}:"):
        return _choose(duqin)(query)
    return None


def test_wumo_damage_spends_own_mark() -> None:
    """T10：多目标逐一询问、各减本人 1 凶、花完不再问；普通杀 / 传导 / 防止不加。"""
    dodge = cards_of_type(PACK, "dodge")
    dodge_a = dodge[0]
    peach = cards_of_type(PACK, "peach")[0]
    slash = cards_of_type(PACK, "slash")[0]

    # ① 两个直接目标、两枚“凶”：逐一询问，各减本人 1 枚，两次都 +1。
    engine = _guanyu_engine(hand=(dodge_a, peach, peach), hp=6)
    _level(engine, 4)
    _add_xiong(engine, 0, 2)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _damage_choice
    engine.start_use(
        transformed_card(engine.state, (dodge_a,), "slash"), source=0, targets=(1, 2)
    )
    _step_through(engine, players)
    asks = [q for q in players[0].asked("SELECT_OPTION") if str(q.skill_id).startswith(f"{WUMO}:damage")]
    assert len(asks) == 2, "每个直接目标各问一次"
    assert _xiong(engine, 0) == 0, "两次确认各移去自己的 1 枚“凶”"
    assert [(e.target, e.amount) for e in engine.damage_events] == [(1, 2), (2, 2)], "各 +1"

    # ② 只有 1 枚“凶”：第一目标问过就花完，第二目标不再问（伤害 1）。
    engine = _guanyu_engine(hand=(dodge_a, peach, peach), hp=6)
    _level(engine, 4)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _damage_choice
    engine.start_use(
        transformed_card(engine.state, (dodge_a,), "slash"), source=0, targets=(1, 2)
    )
    _step_through(engine, players)
    asks = [q for q in players[0].asked("SELECT_OPTION") if str(q.skill_id).startswith(f"{WUMO}:damage")]
    assert len(asks) == 1, "花完不再问"
    assert [(e.target, e.amount) for e in engine.damage_events] == [(1, 2), (2, 1)]

    # ③ 普通【杀】（不是武魔转出的）：不问、不花“凶”、不加伤。
    engine = _guanyu_engine(hand=(slash, peach, peach), hp=6)
    _level(engine, 4)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _damage_choice
    engine.start_use(engine.state.card(slash), source=0, targets=(1,))
    _step_through(engine, players)
    assert not [
        q for q in players[0].asked("SELECT_OPTION") if str(q.skill_id).startswith(f"{WUMO}:damage")
    ], "普通杀没有武魔特权"
    assert _xiong(engine, 0) == 0 and engine.damage_events[0].amount == 1

    # ④ 传导（连环）不随链再增伤、也不再问。
    engine = _guanyu_engine(hand=(dodge_a, peach, peach), hp=6)
    _level(engine, 4)
    _add_xiong(engine, 0, 2)
    engine.state.player(1).chained = True
    engine.state.player(2).chained = True
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _damage_choice
    engine.start_use(
        transformed_card(engine.state, (dodge_a,), "fire_slash"), source=0, targets=(1,)
    )
    _step_through(engine, players)
    asks = [q for q in players[0].asked("SELECT_OPTION") if str(q.skill_id).startswith(f"{WUMO}:damage")]
    assert len(asks) == 1, "只有直接目标那一发被问；传导那一发不再问"
    assert _xiong(engine, 0) == 1, "只花 1 枚"
    assert [(e.target, e.amount, e.nature.value) for e in engine.damage_events] == [
        (1, 2, "FIRE"),
        (2, 2, "FIRE"),
    ], "传导照原数值（2 点）传走，不再加 +1"

    # ⑤ 酒（+1）先兑现，再叠武魔 +1；防止伤害 ⇒ 不问、不花“凶”。
    engine = _guanyu_engine(hand=(dodge_a, peach, peach), hp=6)
    _level(engine, 4)
    _add_xiong(engine, 0, 1)
    engine.state.player(0).wine_stacks = 1
    engine.state.player(0).wine_active = True
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _damage_choice
    engine.start_use(
        transformed_card(engine.state, (dodge_a,), "slash"), source=0, targets=(1,)
    )
    _step_through(engine, players)
    assert engine.damage_events[0].amount == 3, "1 点基础 + 酒 1 + 武魔四级 1"
    assert _xiong(engine, 0) == 0

    from sgs.resolution import Tag, add_tag

    engine = _guanyu_engine(hand=(peach,), hp=6)
    _level(engine, 4)
    _add_xiong(engine, 0, 1)
    card = transformed_card(engine.state, (peach,), "slash")
    frame = engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 0,
            "targets": (1,),
            "target": 1,
            "card": card,
            "channel": card,
            "nature": "NORMAL",
            "chain": False,
            "amount": 1,
            "choose": [],
        },
        timing=Timing.DAMAGE_DEAL,
    )
    add_tag(frame, Tag.PREVENTED)
    players = [_Script() for _ in range(4)]
    for _ in range(400):
        if engine.pending is not None:
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
            continue
        if not engine.stack.frames:
            break
        engine._step()
    assert not [
        q for q in players[0].asked("SELECT_OPTION") if str(q.skill_id).startswith(f"{WUMO}:damage")
    ], "被防止的伤害不问"
    assert _xiong(engine, 0) == 1, "没有花掉“凶”"
    assert not engine.damage_events, "防止 ⇒ 不是伤害事件"


# ---------------------------------------------------------------------------
# T11 凶变①：攻击范围内包含 G 的角色依次二选一
# ---------------------------------------------------------------------------


def _end_guan_yu_play_and_stop(
    engine: Engine, players: list, next_actor: int | None = 1
) -> None:
    """结束魔·关羽的出牌阶段，驱动到下一个回合所在座位的出牌阶段询问。"""
    query = engine.pending
    assert query is not None and str(query.kind) == "PLAY_PHASE" and query.actor == 0
    end = find_action(query, lambda action: isinstance(action, EndPhase))
    assert end is not None
    engine.submit(end)
    stop = (
        _stop_at_play(next_actor)
        if next_actor is not None
        else lambda e: e.pending is not None
        and str(e.pending.kind) == "PLAY_PHASE"
        and e.pending.actor != 0
    )
    run_queries(engine, players, stop)


def test_xiongbian_reverse_range() -> None:
    """T11：单向距离（攻击范围包含 G）、多应答者、装备可弃、无牌强制失体、跳过出牌阶段。"""
    dodge = cards_of_type(PACK, "dodge")
    armor = cards_of_type(PACK, "eight_diagrams")[0]
    weapon = cards_of_type(PACK, "double_sword")[0]

    # ① 多应答者：② 弃装备 → 自己得凶；① 失体 → G 得凶；无牌者直接 ①。
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6),
            SeatSpec(hero="caocao", hand=(dodge[0],), equip=(armor,)),
            SeatSpec(hero="liubei", hand=(dodge[1],), equip=(weapon,)),
            SeatSpec(hero="sunquan"),
        ],
        turn_seat=0,
    )
    players = [_Script() for _ in range(4)]
    players[1].handlers["SELECT_OPTION"] = _choose("xiongbian:discard")
    players[1].handlers["SELECT_CARDS"] = _pick_card(armor)
    players[2].handlers["SELECT_OPTION"] = _choose("xiongbian:lose_hp")
    run_queries(engine, players, _stop_at_play(0))
    _end_guan_yu_play_and_stop(engine, players, next_actor=1)
    assert engine.state.player(1).hp == 4 and list(engine.state.player(1).equip) == [], (
        "座位 1 选 ②：弃掉装备区的牌（装备可弃）"
    )
    assert _xiong(engine, 1, owner=0) == 1, "② 的“凶”归弃牌者自己"
    assert engine.state.player(2).hp == 3, "座位 2 选 ①：失去 1 点体力"
    assert engine.state.player(3).hp == 3, "无牌者只能 ①（强制失体，不询问）"
    assert _xiong(engine, 0) == 2, "① 的“凶”归 G（两项的归属相反）"
    assert _xiong(engine, 3, owner=0) == 0
    asked_1 = [
        q for q in players[1].asked("SELECT_OPTION") if str(q.skill_id) == f"{XIONGBIAN}:choose"
    ]
    assert len(asked_1) == 1, "有牌者被问一次 ①/②"
    assert asked_1[0].option_texts["xiongbian:lose_hp"] == "失去1点体力，令关羽获得1枚“凶”", (
        "选项文案用公开名称（关羽）"
    )
    assert not [
        q for q in players[3].asked("SELECT_OPTION") if str(q.skill_id) == f"{XIONGBIAN}:choose"
    ], "无牌者不询问"

    # ② 单向距离：距离 2 的座位要有攻击范围（武器）才被问到。
    def _seat2_asks(*, with_weapon: bool) -> tuple[list[int], int]:
        engine = _engine(
            [
                SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6),
                SeatSpec(hero="caocao", hand=(dodge[3],)),
                SeatSpec(hero="liubei", hand=(dodge[4],), equip=(weapon,) if with_weapon else ()),
                SeatSpec(hero="sunquan", hand=(dodge[5],)),
            ],
            turn_seat=0,
        )
        players = [_Script() for _ in range(4)]
        run_queries(engine, players, _stop_at_play(0))
        _end_guan_yu_play_and_stop(engine, players, next_actor=1)
        queries = [
            q
            for player in players
            for q in player.asked("SELECT_OPTION")
            if str(q.skill_id) == f"{XIONGBIAN}:choose"
        ]
        return sorted({q.actor for q in queries}), _xiong(engine, 0)

    actors_with, _ = _seat2_asks(with_weapon=True)
    actors_without, _ = _seat2_asks(with_weapon=False)
    assert 2 in actors_with, "持攻击范围 2 的武器后，距离 2 的座位会被问"
    assert 2 not in actors_without, "没有攻击范围 2 时，距离 2 的座位不在名单里"
    assert 2 not in actors_without and 1 in actors_without and 3 in actors_without, "距离 1 的座位恒在名单"

    # ③ 前一人死亡：名单只在阶段末定一次，后面的座位照问。
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6),
            SeatSpec(hero="caocao", hp=1, hp_max=4, hand=(dodge[0],)),
            SeatSpec(hero="liubei", hand=(dodge[1],), equip=(weapon,)),
            SeatSpec(hero="sunquan", hand=(dodge[2],)),
        ],
        turn_seat=0,
    )
    players = [_Script() for _ in range(4)]
    players[1].handlers["SELECT_OPTION"] = _choose("xiongbian:lose_hp")
    players[2].handlers["SELECT_OPTION"] = _choose("xiongbian:lose_hp")
    players[3].handlers["SELECT_OPTION"] = _choose("xiongbian:lose_hp")
    run_queries(engine, players, _stop_at_play(0))
    _end_guan_yu_play_and_stop(engine, players, next_actor=None)
    assert engine.state.player(1).alive is False, "座位 1 选 ① 失体到 0 ⇒ 死亡"
    assert engine.state.player(2).hp == 3, "前一人死亡不影响后面的座位继续被问"
    assert engine.state.player(3).hp == 3
    assert _xiong(engine, 0) == 3, "三位 ① 各给 G 1 枚凶（死者那枚照给）"

    # ④ 前一人换装 / 失去武器：名单已定，后面的座位照问，名单外的仍然不问。
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6),
            SeatSpec(hero="caocao", hand=(dodge[0],), equip=(weapon,)),
            SeatSpec(hero="liubei", hand=(dodge[1],), equip=(weapon,)),
            SeatSpec(hero="sunquan", hand=(dodge[2],)),
        ],
        turn_seat=0,
    )
    players = [_Script() for _ in range(4)]
    players[1].handlers["SELECT_OPTION"] = _choose("xiongbian:discard")
    players[1].handlers["SELECT_CARDS"] = _pick_card(weapon)
    players[2].handlers["SELECT_OPTION"] = _choose("xiongbian:lose_hp")
    players[3].handlers["SELECT_OPTION"] = _choose("xiongbian:lose_hp")
    run_queries(engine, players, _stop_at_play(0))
    _end_guan_yu_play_and_stop(engine, players, next_actor=1)
    assert list(engine.state.player(1).equip) == [], "座位 1 弃掉了武器"
    assert engine.state.player(2).hp == 3, "后面的座位照问"
    assert engine.state.player(3).hp == 3

    # ⑤ 跳过出牌阶段：没有「出牌阶段结束」这个时点 ⇒ 凶变① 不触发。
    indulgence = cards_of_type(PACK, "indulgence")[0]
    black = next(
        index
        for index, card in enumerate(PACK.deck.cards)
        if card.suit.value in ("spade", "club") and card.type == "slash"
    )
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, judge=(indulgence,)),
            SeatSpec(hero="caocao", hand=(dodge[3],)),
            SeatSpec(hero="liubei", hand=(dodge[4],), equip=(weapon,)),
            SeatSpec(hero="sunquan", hand=(dodge[5],)),
        ],
        turn_seat=0,
    )
    used = {int(card) for card in (indulgence, dodge[3], dodge[4], dodge[5], weapon)}
    # 判定阶段先于摸牌阶段：第一张（黑桃【杀】，非红桃）判乐不思蜀，后面两张才是摸牌。
    engine.state.deck = [black, 0, 1, *[c for c in range(len(PACK.deck.cards)) if c not in used | {0, 1, black}]]
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_play(1))
    assert len(engine.state.player(0).hand) == 2, "判定阶段抽走的不是手牌"
    assert not [
        q
        for player in players
        for q in player.asked("SELECT_OPTION")
        if str(q.skill_id) == f"{XIONGBIAN}:choose"
    ], "跳过出牌阶段 ⇒ 没有凶变①（该时点不存在）"


# ---------------------------------------------------------------------------
# T12 凶变②：每轮限一次（两个入口共用）
# ---------------------------------------------------------------------------


def _damage_frame(engine: Engine, target: int, amount: int, source: int | None = None) -> None:
    """压一条与引擎同形的伤害子帧（无渠道牌）。"""
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": source,
            "targets": (target,),
            "target": target,
            "card": None,
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": amount,
            "choose": [],
        },
        timing=Timing.DAMAGE_DEAL,
    )


def _drive_all(engine: Engine, players: list) -> None:
    """驱动到结算栈清空（构造局面 / 压帧用）。"""
    for _ in range(4000):
        if engine.pending is not None:
            query = engine.pending
            engine.submit(players[query.actor].respond(query))
            continue
        if engine.finished or not engine.stack.frames:
            return
        engine._step()
    raise AssertionError("步数上限内没有收尾")


def _kill(engine: Engine, seat: int) -> None:
    """走真实死亡入口把 ``seat`` 打死，并驱动到死亡收尾。"""
    from support import declare_death

    players = [_Script() for _ in engine.state.players]
    declare_death(engine, seat)
    _drive_all(engine, players)


def test_one_allowance_and_dying() -> None:
    """T12：空手入境与濒死入境共用每轮一次；退境后同轮不再触发；额外回合不刷新。"""
    dodge = cards_of_type(PACK, "dodge")
    peach = cards_of_type(PACK, "peach")[0]

    # ① 空手入境 → 同轮被别人死亡带出境 → 再进濒死不再触发。
    engine = _guanyu_engine(hand=(dodge[0],), hp=6, turn_seat=1)
    players = [_Script() for _ in range(4)]
    engine.start_use(
        transformed_card(engine.state, (dodge[0],), "slash"), source=0, targets=(1,)
    )
    _drive_all(engine, players)
    assert _in_realm(engine, 0), "失去最后手牌 ⇒ 凶变②入境（摸 2）"
    assert _xiong(engine, 0) == 0 and len(engine.state.player(0).hand) == 2
    _kill(engine, 3)
    assert not _in_realm(engine, 0), "别人确认死亡 ⇒ 退境"
    assert round_skill_uses(engine.state, 0, XIONGBIAN) == 1, "本轮额度已占"
    engine.state.player(0).hp = 1
    _damage_frame(engine, 0, 1)
    _drive_all(engine, players)
    assert engine.state.player(0).alive is False, "同轮再进濒死：凶变②不触发（没有回复）"
    assert not _in_realm(engine, 0), "没有再入境（同轮额度已用）"

    # ② 反向：濒死入境 → 退境 → 同轮再失去所有手牌不再触发。
    engine = _guanyu_engine(hand=(dodge[1],), hp=1, turn_seat=1)
    players = [_Script() for _ in range(4)]
    _damage_frame(engine, 0, 1)
    _drive_all(engine, players)
    assert engine.state.player(0).hp == 1 and engine.state.player(0).alive, "濒死回复 1 点"
    assert _in_realm(engine, 0), "濒死止血也入境"
    assert round_skill_uses(engine.state, 0, XIONGBIAN) == 1
    _kill(engine, 3)
    assert not _in_realm(engine, 0)
    players = [_Script() for _ in range(4)]
    engine.start_use(
        transformed_card(engine.state, (dodge[1],), "slash"), source=0, targets=(1,)
    )
    _drive_all(engine, players)
    assert not _in_realm(engine, 0), "同轮额度已用 ⇒ 失去最后手牌也不入境"
    assert len(engine.state.player(0).hand) == 0, "也没有摸 2 张"

    # ③ 由 −1 回至 0 仍须求桃：凶变②只回 1 点。
    engine = _guanyu_engine(hand=(dodge[2],), hp=1, turn_seat=1)
    engine.state.player(2).hand.append(peach)
    players = [_Script() for _ in range(4)]
    players[2].handlers["PEACH"] = lambda query: _use_action(query, source=peach, targets=(0,))
    _damage_frame(engine, 0, 2)
    _drive_all(engine, players)
    peach_asks = [q for q in players[2].asked("PEACH")]
    assert peach_asks, "从 −1 回到 0 仍须求桃"
    assert engine.state.player(0).alive and engine.state.player(0).hp == 1, "被【桃】救回 1 点"
    assert engine.state.player(0).hand == [dodge[2]], "凶变②没有摸 2（这是濒死分支）"
    assert _in_realm(engine, 0)

    # ④ 其他人濒死不触发。
    engine = _guanyu_engine(hand=(dodge[3],), hp=6, turn_seat=1)
    players = [_Script() for _ in range(4)]
    _damage_frame(engine, 1, 5)
    _drive_all(engine, players)
    assert engine.state.player(1).alive is False, "别人没被救 ⇒ 死亡"
    assert not _in_realm(engine, 0), "其他人濒死不触发凶变②"
    assert round_skill_uses(engine.state, 0, XIONGBIAN) == 0, "额度没有被占"
    assert len(engine.state.player(0).hand) == 1, "也没有摸 2"

    # ⑤ 额外回合不刷新每轮额度。
    engine = _guanyu_engine(hand=(), hp=6, turn_seat=0)
    engine.schedule_extra_turn(0)
    players = [_Script() for _ in range(4)]
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(e.pending.kind) == "PLAY_PHASE"
        and e.pending.actor == 0
        and e.state.turn_extra,
    )
    assert round_skill_uses(engine.state, 0, XIONGBIAN) == 0
    # 在这个额外回合里已经用过凶变②（占掉本轮额度）⇒ 濒死不再触发。
    mark_round_skill_used(engine.state, 0, XIONGBIAN)
    engine.state.player(0).hp = 1
    _damage_frame(engine, 0, 1)
    _drive_all(engine, players)
    assert engine.state.player(0).alive is False, "额外回合里用过额度 ⇒ 濒死也不触发凶变②"
    assert not _in_realm(engine, 0)


# ---------------------------------------------------------------------------
# T13 境内只封锁定武将技；与魔曹植的幽思境互不干扰
# ---------------------------------------------------------------------------


def test_locked_only_and_isolation() -> None:
    """T13：境内毒侵 / 陷围 / 凶变与后获锁定技失效；装备 / 武魔 / 境自身照常；两境独立。"""
    dodge = cards_of_type(PACK, "dodge")
    armor = cards_of_type(PACK, "eight_diagrams")[0]

    # ① 入境：用最后一张手牌转【杀】 ⇒ 凶变②摸 2 入境。
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, hand=(dodge[0],), equip=(armor,)),
            SeatSpec(hero="caocao"),
            SeatSpec(hero="liubei"),
            SeatSpec(hero="sunquan"),
        ],
        turn_seat=1,
    )
    players = [_Script() for _ in range(4)]
    engine.start_use(
        transformed_card(engine.state, (dodge[0],), "slash"), source=0, targets=(1,)
    )
    _drive_all(engine, players)
    assert _in_realm(engine, 0)
    active = _active(engine, 0)
    assert {DUQIN, XIANWEI, XIONGBIAN} & active == set(), "三条锁定武将技失效"
    assert WUMO in active, "非锁定的武魔照常"
    assert MO_ZHELIE in active, "鸷烈境（标记自身效果）照常"
    assert "equip.eight_diagrams" in active, "装备技能照常"

    # 后获的锁定武将技也失效（非锁定获得技照常）。
    assert engine.grant_skill(0, "hero.jie_machao.mashu") is True
    assert engine.grant_skill(0, "hero.jie_machao.tieqi") is True
    active = _active(engine, 0)
    assert DUQIN not in active and XIONGBIAN not in active and XIANWEI not in active
    assert WUMO in active and MO_ZHELIE in active and "equip.eight_diagrams" in active
    assert "hero.jie_machao.mashu" not in active, "后获锁定技也失效"
    assert "hero.jie_machao.tieqi" in active, "后获非锁定技不受影响"
    assert DUQIN in {
        instance.skill_id
        for instance in resolve_instances(engine.state, include_suppressed=True)
        if instance.owner == 0
    }, "失效不是失去"

    # ② 退境：别人死亡立即恢复。
    _kill(engine, 3)
    active = _active(engine, 0)
    assert {DUQIN, XIANWEI, XIONGBIAN} <= active, "退出鸷烈境后锁定技复原"
    assert "hero.jie_machao.mashu" in active

    # ③ 与魔曹植同桌（mo-realm 票 02 的新规则：**每座位一个魔境槽**，取代旧「两境互相
    #    独立」的断言）：不同座位可以各持一种，彼此不干扰。
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, hand=(dodge[1],)),
            SeatSpec(hero="mo_caozhi"),
            SeatSpec(hero="liubei"),
            SeatSpec(hero="sunquan"),
        ],
        turn_seat=1,
    )
    players = [_Script() for _ in range(4)]
    engine.start_use(
        transformed_card(engine.state, (dodge[1],), "slash"), source=0, targets=(1,)
    )
    _drive_all(engine, players)
    assert _in_realm(engine, 0)
    assert engine.state.player(0).realm_id == MO_ZHELIE, "鸷烈境占的是自己的魔境槽"
    assert engine.state.player(1).realm_id is None, "魔曹植没有因为旁人入境而入境"

    engine.enter_realm(None, 1, MO_YOUSIJING)
    assert engine.state.player(1).realm_id == MO_YOUSIJING, "不同座位可以各持一种魔境"
    assert _in_realm(engine, 0), "旁人入境不动鸷烈境"
    assert engine.set_flipped(None, 1, not engine.state.player(1).flipped) is True
    assert engine.state.player(1).realm_id is None, "幽思境由拥有者自己的翻面退出"
    assert _in_realm(engine, 0), "魔曹植翻面不影响鸷烈境"

    engine.enter_realm(None, 1, MO_YOUSIJING)
    _kill(engine, 3)
    assert not _in_realm(engine, 0), "鸷烈境因别人确认死亡退出"
    assert engine.state.player(1).realm_id == MO_YOUSIJING, "幽思境不被旁人死亡清掉"

    # ④ 魔境随拥有者**死亡**清理（死亡清理那一档，与「别人死亡」不同）。
    engine = _realm_engine(hand=())
    _kill(engine, 0)
    assert engine.state.player(0).realm_id is None, "拥有者本人死亡 ⇒ 魔境清理"
    assert engine.state.player(0).realm_order == 0


# ---------------------------------------------------------------------------
# T14 鸷烈境②：魔境那一刀造成伤害后给“凶”
# ---------------------------------------------------------------------------


def _realm_engine(
    *,
    hand: tuple[int, ...] = (),
    equip: tuple[int, ...] = (),
    hp: int = 6,
    turn_seat: int = 1,
    others: tuple[str, ...] = ("caocao", "liubei", "sunquan"),
) -> Engine:
    """座位 0 已入鸷烈境（标记 + `ALL_LOCKED` / `UNTIL_OTHER_DEATH` 失效记录）。"""
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=hp, hp_max=6, hand=hand, equip=equip),
            *(SeatSpec(hero=hero) for hero in others),
        ],
        turn_seat=turn_seat,
    )
    _enter_zhelie(engine, 0)
    return engine


def _stop_at_realm_clear(engine: Engine) -> bool:
    return (
        engine.pending is not None
        and str(engine.pending.kind) == "SELECT_OPTIONS"
        and str(engine.pending.skill_id).startswith(f"{MO_ZHELIE}:clear")
    )


def _realm_clear_queries(engine: Engine) -> int:
    """记录流里落过几条鸷烈境③的清算询问。"""
    return sum(
        1
        for record in engine.records
        if getattr(record, "kind", "") == "query"
        and str(record.query.kind) == "SELECT_OPTIONS"
        and str(record.query.skill_id).startswith(f"{MO_ZHELIE}:clear")
    )


def _stop_at_realm_clear_queries(players: list) -> list:
    return [
        q
        for player in players
        for q in player.asked("SELECT_OPTIONS")
        if str(q.skill_id).startswith(f"{MO_ZHELIE}:clear")
    ]


def test_realm_mark_from_named_use() -> None:
    """T14：直伤 2 加 2；被闪 / 防止不加；传导按 Q5；击杀他人立即退境、不重启陷围。"""
    dodge = cards_of_type(PACK, "dodge")
    slash = cards_of_type(PACK, "slash")[0]
    ice_sword = cards_of_type(PACK, "ice_sword")[0]
    peek = cards_of_type(PACK, "peach")[0]

    # ① 直伤害 2 ⇒ 受伤角色得 2 枚凶。
    engine = _realm_engine(hand=(slash,))
    engine.state.player(0).wine_stacks = 1
    engine.state.player(0).wine_active = True
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(1,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    run_queries(engine, players, _stop_at_realm_clear)
    assert [(e.target, e.amount) for e in engine.damage_events] == [(1, 2)]
    assert _xiong(engine, 1, owner=0) == 2, "等于伤害值的“凶”"

    # ② 被【闪】抵消 ⇒ 没有伤害、也没有凶（③ 也不清算：T 没凶）。
    engine = _realm_engine(hand=(slash,))
    engine.state.player(1).hand.append(dodge[4])
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(1,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    players[1].handlers["DODGE"] = lambda query: _use_action(query)
    run_queries(engine, players, _stop_at_play(2))
    assert _xiong(engine, 1, owner=0) == 0, "被闪 ⇒ 不给凶"
    assert not any(_stop_at_realm_clear_queries(players)), "0 凶 ⇒ 不清算"

    # ③ 防止（寒冰剑）⇒ 不加凶。
    engine = _realm_engine(hand=(dodge[0],), equip=(ice_sword,))
    engine.state.player(1).hand.extend((peek, dodge[5]))
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(
            query,
            source=dodge[0],
            product="slash",
            targets=(1,),
            include_transform=True,
        )
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    players[0].handlers["SKILL_ACTIVATION"] = lambda query: find_action(
        query, lambda action: isinstance(action, ActivateSkill)
    )
    run_queries(engine, players, _stop_at_play(2))
    assert not engine.damage_events, "寒冰剑防止了这次伤害"
    assert _xiong(engine, 1, owner=0) == 0, "防止 ⇒ 不给凶"

    # ④ 传导（Q5 A）：同渠道的实际伤害事件逐一给凶。
    engine = _realm_engine(hand=(dodge[1],))
    engine.state.player(1).chained = True
    engine.state.player(2).chained = True
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(
            query,
            source=dodge[1],
            product="fire_slash",
            targets=(1,),
            include_transform=True,
        )
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    run_queries(engine, players, _stop_at_realm_clear)
    assert [(e.target, e.amount) for e in engine.damage_events] == [(1, 1), (2, 1)]
    assert _xiong(engine, 1, owner=0) == 1 and _xiong(engine, 2, owner=0) == 1, (
        "传导的实际伤害事件也给凶（Q5 A）"
    )

    # ⑤ 护甲吸收仍按伤害值算凶。
    engine = _realm_engine(hand=(slash,))
    engine.state.player(0).wine_stacks = 1
    engine.state.player(0).wine_active = True
    engine.state.player(1).armor = 1
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(1,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    run_queries(engine, players, _stop_at_realm_clear)
    assert engine.damage_events[0].amount == 2, "护甲吸收：伤害值仍是 2"
    assert engine.state.player(1).hp == 3, "护甲吃掉 1 点，体力只掉 1"
    assert _xiong(engine, 1, owner=0) == 2, "按伤害值（2）给凶"

    # ⑥ 击杀他人：立即退境；同一回合末不重启陷围、也不清算。
    engine = _realm_engine(hand=(slash,))
    engine.state.player(0).wine_stacks = 1
    engine.state.player(0).wine_active = True
    engine.state.player(1).hp = 1
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(1,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(1).alive is False, "2 点伤害击杀 1 血目标"
    assert not _in_realm(engine, 0), "其他角色死亡 ⇒ 立即退境"
    assert not any(_stop_at_realm_clear_queries(players)), "退境即停止未执行的境内步骤"
    assert not [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.XIANWEI"
    ], "不追加陷围"


# ---------------------------------------------------------------------------
# T15 鸷烈境③：先出刀再定 X；恰选 X 项
# ---------------------------------------------------------------------------


def _clear_query(engine: Engine, players: list):
    run_queries(engine, players, _stop_at_realm_clear)
    return engine.pending


def test_fixed_x_and_choices() -> None:
    """T15：先杀再定 X；0/1/2/3/4/5 凶分别 0/4/6/4/1/1 组合法组合；拒重复 / 少选 / 多选 / 放弃。"""
    slash = cards_of_type(PACK, "slash")[0]

    # ① 先杀再定 X：T 起手 0 凶，魔境那一刀造成 1 点伤害 ⇒ 得 1 凶 ⇒ X = 1。
    engine = _realm_engine(hand=(slash,))
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(1,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    query = _clear_query(engine, players)
    assert query.actor == 1, "由回合角色 T 作答（不是 G）"
    assert _xiong(engine, 1, owner=0) == 1
    assert query.min_selected == query.max_selected == 1, "X 在出刀后锁定 = 1"
    combos = [a.choices for a in query.legal_actions if isinstance(a, SelectOptions)]
    assert len(combos) == 4, "1 凶 ⇒ 4 组合法组合"
    assert query.option_texts["zhelie:1"] == (
        "移去你的1枚“凶”，关羽回复1点体力。若你不是关羽，关羽获得1枚“凶”"
    ), "多选面逐项带中文文案（前端读 OPTION_LABELS，同一份）"
    assert query.option_texts["zhelie:4"] == "你死亡"

    # ② 0 / 1 / 2 / 3 / 4 / 5 凶的组合数（G 无杀可出 ⇒ 不动 T 的凶）。
    expected = {1: 4, 2: 6, 3: 4, 4: 1, 5: 1}
    for count, combos_expected in expected.items():
        engine = _realm_engine(hand=())
        _add_xiong(engine, 1, count, owner=0)
        players = [_Script() for _ in range(4)]
        query = _clear_query(engine, players)
        assert query.min_selected == query.max_selected == min(count, 4), f"{count} 凶 ⇒ X = min(4, n)"
        assert len([a for a in query.legal_actions if isinstance(a, SelectOptions)]) == combos_expected
    engine = _realm_engine(hand=())
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_play(2))
    assert not _stop_at_realm_clear_queries(players), "0 凶 ⇒ 不询问"

    # ③ 含自己回合：T = G。
    engine = _realm_engine(hand=(), turn_seat=0)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_realm_clear)
    query = engine.pending
    assert query.actor == 0 and query.min_selected == query.max_selected == 1, "G 是自己的回合角色也问"

    # ④ 拒重复 / 少选 / 多选 / 放弃 / 池外项。
    engine = _realm_engine(hand=())
    _add_xiong(engine, 1, 2, owner=0)
    players = [_Script() for _ in range(4)]
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(e.pending.kind) == "SELECT_OPTIONS"
        and str(e.pending.skill_id).startswith(f"{MO_ZHELIE}:clear"),
    )
    query = engine.pending
    assert query.min_selected == query.max_selected == 2
    for bad in (
        SelectOptions(choices=("zhelie:1",), answers_seq=query.seq),
        SelectOptions(choices=("zhelie:1", "zhelie:2", "zhelie:3"), answers_seq=query.seq),
        SelectOptions(choices=("zhelie:1", "zhelie:1"), answers_seq=query.seq),
        SelectOptions(choices=("zhelie:1", "zhelie:5"), answers_seq=query.seq),
        Pass(answers_seq=query.seq),
    ):
        with pytest.raises(IllegalActionError):
            engine.submit(bad)
    assert engine.pending is query, "被拒的应答不动待答询问"

    # ⑤ 勾选 ① 不降低已锁定项数：X=2 选 ①+② 两项都照常结算。
    legal = next(
        a
        for a in query.legal_actions
        if isinstance(a, SelectOptions) and set(a.choices) == {"zhelie:1", "zhelie:2"}
    )
    engine.submit(legal)
    run_queries(engine, players, _stop_at_play(2))
    assert _xiong(engine, 1, owner=0) == 0, "① 移去 T 的 1 凶；清算末 T 的剩余凶也清掉"
    assert len(engine.state.player(0).hand) == 1, "② 让 G 摸 1 张"
    assert _xiong(engine, 0) == 2, "① 给 G 1 凶 + ② 的扩散选了 G 自己"


# ---------------------------------------------------------------------------
# T16 鸷烈境③第 1 项（最新修订）：G=T 与 G≠T 两个方向
# ---------------------------------------------------------------------------


def _answer_clear(engine: Engine, players: list, choices: tuple[str, ...], *, next_actor: int) -> None:
    query = engine.pending
    assert query is not None and str(query.kind) == "SELECT_OPTIONS"
    action = find_action(
        query,
        lambda a: isinstance(a, SelectOptions) and set(a.choices) == set(choices),
    )
    assert action is not None, f"候选里没有 {choices!r}"
    engine.submit(action)
    run_queries(engine, players, _stop_at_play(next_actor))


def test_first_choice_self_and_other() -> None:
    """T16：①「其移去1枚凶，你回复1点体力。若其不为你，你获得1枚凶」——G=T 与 G≠T。"""
    # ① G=T：3/6、一凶；选 ① 后 4/6、零凶且没有回添。
    engine = _realm_engine(hand=(), turn_seat=0)
    engine.state.player(0).hp = 3
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    _clear_query(engine, players)
    assert engine.pending.actor == 0
    _answer_clear(engine, players, ("zhelie:1",), next_actor=1)
    assert engine.state.player(0).hp == 4, "回复 1 点体力"
    assert engine.state.player(0).hp_max == 6
    assert _xiong(engine, 0) == 0, "移去 1 枚凶；G=T 不回添"

    # ② G≠T：G 3/6、两凶，T 一凶；选 ① 后 G 4/6、三凶，T 零。
    engine = _realm_engine(hand=())
    engine.state.player(0).hp = 3
    _add_xiong(engine, 0, 2)
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    _clear_query(engine, players)
    _answer_clear(engine, players, ("zhelie:1",), next_actor=2)
    assert engine.state.player(0).hp == 4, "G 回复 1 点"
    assert _xiong(engine, 0) == 3, "G 原有 2 + 因 T 不是 G 而回添 1"
    assert _xiong(engine, 1, owner=0) == 0, "T 移去 1 枚凶、清算末清掉剩余凶"

    # ③ G 已满体力：仍移标、仍收标，只是回复不涨体力。
    engine = _realm_engine(hand=())
    _add_xiong(engine, 0, 1)
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    _clear_query(engine, players)
    _answer_clear(engine, players, ("zhelie:1",), next_actor=2)
    assert (engine.state.player(0).hp, engine.state.player(0).hp_max) == (6, 6), "满体力不溢出"
    assert _xiong(engine, 0) == 2, "G 原有 1 + 回添 1（满体力也照给）"
    assert _xiong(engine, 1, owner=0) == 0, "T 移标 + 收标"


# ---------------------------------------------------------------------------
# T17 鸷烈境③ 第 2 / 第 3 项
# ---------------------------------------------------------------------------


def test_spread_and_upgrade_fallback() -> None:
    """T17：② 只有 G 摸 1 和选人（可叠加）；③ 覆盖 1→2、3→4、4 级与没有武魔。"""
    # ① ②：G 摸 1 张、由 G 选一名 T 以外的角色获得 1 枚凶（已有凶可叠加）。
    engine = _realm_engine(hand=())
    _add_xiong(engine, 1, 1, owner=0)
    _add_xiong(engine, 3, 1, owner=0)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _choose("seat:3")
    _clear_query(engine, players)
    _answer_clear(engine, players, ("zhelie:2",), next_actor=2)
    assert len(engine.state.player(0).hand) == 1, "只有 G 摸 1 张"
    assert _xiong(engine, 3, owner=0) == 2, "已有凶的角色能叠加"
    assert _xiong(engine, 1, owner=0) == 0, "T 的凶在清算末被清掉"
    spread = [q for q in players[0].asked("SELECT_OPTION") if str(q.skill_id) == f"{MO_ZHELIE}:spread"]
    assert spread and spread[0].actor == 0, "由 G 选人"
    assert {action.choice for action in spread[0].legal_actions} == {"seat:0", "seat:2", "seat:3"}, (
        "池 = T 以外的存活角色"
    )

    # ② ③ 升级：1→2、3→4；武魔新效果（用户 2026-12-15）「当此技能升级时，你摸1张牌」。
    for before in (1, 3):
        engine = _realm_engine(hand=())
        if before > 1:
            _level(engine, before)
        _add_xiong(engine, 1, 1, owner=0)
        players = [_Script() for _ in range(4)]
        _clear_query(engine, players)
        _answer_clear(engine, players, ("zhelie:3",), next_actor=2)
        assert skill_level(engine.state, 0, WUMO) == before + 1, f"{before}→{before + 1}"
        assert len(engine.state.player(0).hand) == 1, "武魔升级 ⇒ 摸 1 张牌"

    # ③ 已满级：只让 T 失去 1 点体力（不是伤害），升级没发生 ⇒ 不摸牌。
    engine = _realm_engine(hand=())
    _level(engine, 4)
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    _clear_query(engine, players)
    _answer_clear(engine, players, ("zhelie:3",), next_actor=2)
    assert engine.state.player(1).hp == 3, "T 失去 1 点体力"
    assert engine.damage_events == (), "失去体力不是伤害"
    assert skill_level(engine.state, 0, WUMO) == 4
    assert len(engine.state.player(0).hand) == 0, "满级没升级 ⇒ 不摸牌"

    # ④ 没有武魔：同样只让 T 失去 1 点体力；没有升级 ⇒ 不摸牌。
    engine = _realm_engine(hand=())
    assert engine.lose_skill(0, WUMO) is True
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    _clear_query(engine, players)
    _answer_clear(engine, players, ("zhelie:3",), next_actor=2)
    assert engine.state.player(1).hp == 3
    assert engine.damage_events == ()
    assert len(engine.state.player(0).hand) == 0, "没有武魔 ⇒ 没有升级，不摸牌"


# ---------------------------------------------------------------------------
# T18 四凶必含死亡；直接死亡绕过濒死；退境清别人同源凶
# ---------------------------------------------------------------------------


def test_four_marks_and_death_exit() -> None:
    """T18：T 有 4+ 凶必含死亡；T=G 也可死；直接死亡绕过濒死；退境清同源凶。"""
    # ① T 有 4 / 5 凶：X=4，唯一合法组合就是四项全选（必含「你死亡」）。
    for count in (4, 5):
        engine = _realm_engine(hand=())
        _add_xiong(engine, 1, count, owner=0)
        players = [_Script() for _ in range(4)]
        query = _clear_query(engine, players)
        combos = [a for a in query.legal_actions if isinstance(a, SelectOptions)]
        assert len(combos) == 1, f"{count} 凶 ⇒ X=4 ⇒ 1 组合法组合"
        assert set(combos[0].choices) == {"zhelie:1", "zhelie:2", "zhelie:3", "zhelie:4"}, (
            "必含「你死亡」"
        )

    # ② 选含死亡的那一组：T 直接死亡，绕过濒死 / 求桃。
    engine = _realm_engine(hand=())
    _add_xiong(engine, 1, 4, owner=0)
    players = [_Script() for _ in range(4)]
    query = _clear_query(engine, players)
    combo = next(a for a in query.legal_actions if isinstance(a, SelectOptions))
    engine.submit(combo)
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(1).alive is False, "T 死亡"
    assert not [q for q in players[1].asked("PEACH")], "直接死亡不进濒死"
    assert not any(
        q for player in players for q in player.asked("PEACH")
    ), "没有任何求桃窗口"
    assert not _in_realm(engine, 0), "死亡 ⇒ 退境"

    # ③ T=G：G 也可以自己选死。
    engine = _realm_engine(hand=(), turn_seat=0)
    _add_xiong(engine, 0, 4)
    players = [_Script() for _ in range(4)]
    query = _clear_query(engine, players)
    combo = next(a for a in query.legal_actions if isinstance(a, SelectOptions))
    engine.submit(combo)
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(e.pending.kind) == "PLAY_PHASE"
        and e.pending.actor != 0,
    )
    assert engine.state.player(0).alive is False, "T=G 也能选「你死亡」"
    assert not any(q for player in players for q in player.asked("PEACH"))

    # ④ 其他来源的死亡同样退境：清别人同源凶，不误清 G 自己的凶 / 别的标记。
    for kind in ("damage", "life_loss"):
        engine = _realm_engine(hand=())
        _add_xiong(engine, 0, 1)
        _add_xiong(engine, 2, 1, owner=0)
        engine.add_marker(
            None, 2, name="试炼", source_seat=2, source_skill_id="hero.test.mark", count=1
        )
        engine.state.player(3).hp = 1
        players = [_Script() for _ in range(4)]
        if kind == "damage":
            _damage_frame(engine, 3, 1)
        else:
            engine.push_frame(
                FrameKind.LIFE_DECREASE,
                {"target": 3, "source": None, "amount": 1},
                timing=Timing.LIFE_DECREASE_BEFORE,
            )
        _drive_all(engine, players)
        assert engine.state.player(3).alive is False, f"{kind}：座位 3 死亡"
        assert not _in_realm(engine, 0), f"{kind}：任何来源的死亡都退境"
        assert _xiong(engine, 2, owner=0) == 0, "别人身上的同源凶被清"
        assert _xiong(engine, 0) == 1, "G 自己的凶保留"
        assert any(m.name == "试炼" for m in engine.state.player(2).markers), "别的标记不动"


# ---------------------------------------------------------------------------
# T19 回合末通用重估（mo-realm 票 03：推翻 02 Q2 A 的「一套独占」）；转换保留额度与武魔等级
# ---------------------------------------------------------------------------


def test_turn_end_reevaluates_after_a_forced_flow() -> None:
    """T19（mo-realm 票 03）：同一 `TURN_END` 每轮重估 —— 陷围收尾后重估到鸷烈境②③。

    ① 用户复现场景：别人回合末，G（座 0）1 体力、1 枚“凶”、3 张手牌。陷围移凶出【杀】⇒
    毒侵选失 1 点体力 ⇒ 进濒死 ⇒ 凶变②回复 1 并进鸷烈境 ⇒ 陷围收尾（上限 6→5、火伤）
    ⇒ **同一回合末**重估到鸷烈境②（`WindowCause.ZHELIE` 的出【杀】窗口）与③
    （`SELECT_OPTIONS` 清算）；②③各只跑一次（每技能每次时机最多一次 = `pass_used`）。
    ② 境内杀第三人退境 / ③ 回合角色死亡 / ④ ③ 中途退境 —— 退境即停未执行步骤。
    """
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0]
    dodge = cards_of_type(PACK, "dodge")[0]

    # ① 陷围中入境：陷围整段跑完，之后同一回合末重估到鸷烈境②③（不再「只跑一套」）。
    engine = _guanyu_engine(hand=(slash, peach, dodge), hp=1, turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]

    def respond(query):
        cause = str(getattr(query, "cause", ""))
        if cause == "WindowCause.XIANWEI":
            return _use_action(query, source=slash, targets=(1,))
        if cause == "WindowCause.ZHELIE":
            return _use_action(query, product="slash", targets=(1,), include_transform=True)
        return None

    players[0].handlers["RESPOND"] = respond
    players[0].handlers["SELECT_OPTION"] = lambda query: (
        _choose("duqin:lose_hp")(query)
        if str(query.skill_id or "").startswith(f"{DUQIN}:")
        else _choose("seat:3")(query)
    )
    players[1].handlers["SELECT_OPTIONS"] = _choose_set(("zhelie:1",))
    run_queries(engine, players, _stop_at_play(2))

    assert _in_realm(engine, 0), "毒侵失体进濒死 ⇒ 凶变②入境（同一回合末中途入境）"
    assert round_skill_uses(engine.state, 0, XIONGBIAN) == 1, "凶变②额度记录保留"
    assert skill_level(engine.state, 0, WUMO) == 1, "武魔等级保留"
    assert engine.state.player(0).hp_max == 5, "陷围收尾照旧：减 1 点体力上限"
    assert [(e.source, e.target, e.nature.value) for e in engine.damage_events] == [
        (0, 1, "NORMAL"),
        (0, 3, "FIRE"),
        (0, 1, "NORMAL"),
    ], "陷围那一刀 → 火伤收尾 → 同一回合末重估到的鸷烈境②那一刀"
    zhelie = [q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.ZHELIE"]
    assert len(zhelie) == 1, "鸷烈境②（出【杀】窗口）同一回合末重估出现，且只问一次"
    assert len(_stop_at_realm_clear_queries(players)) == 1, "鸷烈境③ 清算只问一次"

    # ② 境内杀第三人退境：退境即停；G 没有“凶” ⇒ 重估时陷围条件不成立，不追加。
    engine = _realm_engine(hand=(slash,))
    engine.state.player(3).hp = 1
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(3,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(3).alive is False
    assert not _in_realm(engine, 0), "杀第三人 ⇒ 立即退境"
    assert not [q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.XIANWEI"]
    assert not _stop_at_realm_clear_queries(players)
    assert skill_level(engine.state, 0, WUMO) == 1

    # ③ 回合角色死亡（③ 第 4 项）：流程停在这里，不重跑、不追加。
    engine = _realm_engine(hand=())
    _add_xiong(engine, 1, 4, owner=0)
    players = [_Script() for _ in range(4)]
    query = _clear_query(engine, players)
    combo = next(a for a in query.legal_actions if isinstance(a, SelectOptions))
    engine.submit(combo)
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(1).alive is False
    assert _realm_clear_queries(engine) == 1, "清算只问一次"
    assert not _in_realm(engine, 0)
    assert not [q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.XIANWEI"]
    assert skill_level(engine.state, 0, WUMO) == 2, "组合里的 ③ 已把武魔升到 2 级"

    # ④ ③ 中途退境：③ 的备用失血打死 T ⇒ 立即退境、余下步骤不再执行。
    engine = _realm_engine(hand=())
    _level(engine, 4)
    engine.state.player(1).hp = 1
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    _clear_query(engine, players)
    _answer_clear(engine, players, ("zhelie:3",), next_actor=2)
    assert engine.state.player(1).alive is False, "满级 ⇒ T 失去 1 点体力到 0 死亡"
    assert not _in_realm(engine, 0), "中途死亡 ⇒ 退境"
    assert _realm_clear_queries(engine) == 1, "不重跑清算"
    assert engine.state.player(1).hp <= 0


def test_turn_end_reevaluates_back_after_the_realm_ends() -> None:
    """T19（mo-realm 票 03，反向）：鸷烈境②中途退境后，同一 `TURN_END` 重估回陷围。

    - 陷围本次时机**没跑过** ⇒ 补跑（**没牌出不了杀 ⇒ 不移凶**，新牌面：此【杀】结算后才移）；
    - 陷围本次时机**已跑过** ⇒ 不重复（`pass_used` 每技能一次），陷围那一刀不重出。
    """
    slash = cards_of_type(PACK, "slash")[0]

    # ① 没跑过：鸷烈境②杀第三人（1 血）⇒ 退境停 ③ ⇒ 重估到陷围：手上没牌、不出杀，**不移凶**。
    engine = _realm_engine(hand=(slash,))
    _add_xiong(engine, 0, 1)
    engine.state.player(3).hp = 1
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, targets=(3,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(3).alive is False, "② 那一刀打死第三人"
    assert not _in_realm(engine, 0), "其他角色确认死亡 ⇒ 立即退境"
    assert _xiong(engine, 0) == 1, "退境后重估到陷围：没出杀就不移 G 的“凶”"
    assert not [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.XIANWEI"
    ], "手上没牌 ⇒ 陷围不发死询问"
    assert not _stop_at_realm_clear_queries(players), "退境立刻中止没执行的 ③"

    # ② 已跑过：陷围先跑（入境）→ 鸷烈境②杀第三人退境 ⇒ 陷围条件又成立但不重复。
    slashes = cards_of_type(PACK, "slash")
    engine = _guanyu_engine(hand=(slashes[0], slashes[1]), hp=1, turn_seat=1)
    _add_xiong(engine, 0, 1)
    engine.state.player(3).hp = 2
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slashes[0], targets=(1,))
        if str(query.cause) == "WindowCause.XIANWEI"
        else _use_action(query, source=slashes[1], targets=(3,))
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    players[0].handlers["SELECT_OPTION"] = lambda query: (
        _choose("duqin:lose_hp")(query)
        if str(query.skill_id or "").startswith(f"{DUQIN}:")
        else _choose("seat:3")(query)
    )
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(3).alive is False, "② 那一刀打死第三人（陷围火伤只削到 1 血）"
    assert not _in_realm(engine, 0), "退境"
    assert _xiong(engine, 0) == 1, "陷围本次时机已经跑过 ⇒ 不重复移凶"
    xianwei = [q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.XIANWEI"]
    assert len(xianwei) == 1, "陷围那一刀只出一次"
    assert [
        q for q in players[0].asked("RESPOND") if str(q.cause) == "WindowCause.ZHELIE"
    ], "鸷烈境②仍在同一回合末跑了一次"
    assert [(e.target, e.nature.value) for e in engine.damage_events] == [
        (1, "NORMAL"),
        (3, "FIRE"),
        (3, "NORMAL"),
    ], "陷围一刀 → 陷围火伤 → 鸷烈境②一刀（次序照记录流）"
    assert not _stop_at_realm_clear_queries(players), "退境中止 ③ 清算"


def test_the_zhelie_candidate_is_one_row_and_runs_through(monkeypatch) -> None:
    """②③ 是一个候选（mo-realm 票 03 / Q12）：同档同面只占一行，选中就连续跑完 ②③。

    合成一条同档（HERO 载体）的强制 ``TURN_END`` 技能：面里两行（合成 + 鸷烈境），
    鸷烈境只有**一行**（②③ 同属一个候选）；选中它之后 ② 的出【杀】窗口 → ③ 的清算
    **连续**跑完，期间不弹新的 ``SKILL_ACTIVATION`` 面（没有别的同档候选插进来），
    合成那条留到 ②③ 都跑完才轮到（``events`` 的次序即记录流次序）。
    """
    from types import MappingProxyType

    from sgs.effects import CarrierKind
    from sgs.skills import CATALOG, Hook, SkillDef
    from sgs.skills import catalog as catalog_module

    fake_id = "hero.fake.t03_other_turn_end"
    events: list[str] = []

    def other_handler(host, frame):
        del host, frame
        events.append("other")
        return None

    monkeypatch.setattr(
        catalog_module,
        "CATALOG",
        MappingProxyType(
            {
                **CATALOG,
                fake_id: SkillDef(
                    skill_id=fake_id,
                    locked=False,
                    carrier=CarrierKind.HERO,
                    hooks=(Hook(Timing.TURN_END, handler=other_handler, forced=True),),
                ),
            }
        ),
    )

    slash = cards_of_type(PACK, "slash")[0]
    engine = _realm_engine(hand=(slash,))
    engine.grant_skill(0, fake_id)
    faces: list[tuple[str, ...]] = []
    players = [_Script() for _ in range(4)]

    def activate(query):
        faces.append(
            tuple(
                action.skill_id
                for action in query.legal_actions
                if isinstance(action, ActivateSkill)
            )
        )
        events.append("face")
        return find_action(
            query,
            lambda action: isinstance(action, ActivateSkill) and action.skill_id == MO_ZHELIE,
        )

    def respond(query):
        events.append(f"respond:{query.cause}")
        return _use_action(query, product="slash", targets=(1,), include_transform=True)

    def clear(query):
        events.append("clear")
        return _choose_set(("zhelie:1",))(query)

    players[0].handlers["SKILL_ACTIVATION"] = activate
    players[0].handlers["RESPOND"] = respond
    players[1].handlers["SELECT_OPTIONS"] = clear
    run_queries(engine, players, _stop_at_play(2))

    assert faces == [(fake_id, MO_ZHELIE)], (
        f"同档同面：按 id 序两行、鸷烈境只有一行（实得 {faces}）"
    )
    assert events == ["face", "respond:WindowCause.ZHELIE", "clear", "other"], (
        "选中鸷烈境 ⇒ ② → ③ 连续跑完，中途不弹新的面；合成那条在 ②③ 之后才轮上："
        f"实得 {events}"
    )
    assert _realm_clear_queries(engine) == 1, "③ 只清算一次"


# ---------------------------------------------------------------------------
# T20 挂起 / 续跑只变一次；重放与存读档一致；旁观视图不泄漏
# ---------------------------------------------------------------------------


def _stop_at_suspended(kind: str, predicate=None):
    def stop(engine: Engine) -> bool:
        return (
            engine.pending is not None
            and str(engine.pending.kind) == kind
            and (predicate is None or predicate(engine.pending))
        )

    return stop


def test_resume_visibility_and_replay() -> None:
    """T20：弃牌 / 选杀 / 多选后转交 / 濒死 四处挂起再续跑只变一次；重放与存读档一致。"""
    dodge = cards_of_type(PACK, "dodge")
    slash = cards_of_type(PACK, "slash")[0]
    peach = cards_of_type(PACK, "peach")[0]

    # ① 毒侵弃牌面挂起 → 提交 → 续跑：手牌只少一张、状态只变一次。
    engine = _guanyu_engine(hand=(dodge[0], peach, dodge[1]), hp=6)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _choose("duqin:discard")
    run_queries(engine, players, _stop_at_play(0))
    engine.submit(
        _use_action(
            engine.pending, source=dodge[0], product="slash", targets=(1,), include_transform=True
        )
    )
    run_queries(engine, players, _stop_at_suspended("SELECT_CARDS", lambda q: "duqin" in str(q.skill_id)))
    query = engine.pending
    assert query is not None and query.actor == 0, "弃牌面挂起"
    ids = [slot.card.card_id for slot in query.slots if slot.card is not None]
    assert dodge[0] not in ids, "已付来源不在弃牌面里"
    before_hand = len(engine.state.player(0).hand)
    action = next(a for a in query.legal_actions if isinstance(a, SelectCards))
    engine.submit(action)
    run_queries(engine, players, _stop_at_play(0))
    assert len(engine.state.player(0).hand) == before_hand - 1, "续跑只弃一张"
    assert engine.state.player(0).hp == 6, "毒侵选②没有失体"

    # ② 选杀窗口挂起：旁观方视图不泄漏主角手牌；提交后续跑只出一刀。
    #    手上留一张牌（不触发凶变②回合末中途入境）：同一回合末重估到鸷烈境②的路径
    #    由 T19 / T06 ⑥ 覆盖，这里只判挂起续跑本身（mo-realm 票 03）。
    engine = _guanyu_engine(hand=(slash, dodge[0]), turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_suspended("RESPOND"))
    query = engine.pending
    assert str(query.cause) == "WindowCause.XIANWEI", "陷围的强制用杀窗口挂起"
    observer = project(engine.state, 1)
    assert "hand" not in observer.players[0].model_dump(), "公开视图不含别人的手牌"
    assert all(card.card_id != slash for card in observer.self_hand), "旁观方 self_hand 是座位 1 自己的手牌"
    engine.submit(
        _use_action(query, source=slash, targets=(1,), include_transform=True)
    )
    run_queries(engine, players, _stop_at_play(2))
    assert engine.state.player(1).hp == 3, "只结算了一刀"

    # ③ 多选之后转交给 G：G 被问选人时先挂起，续跑后只摸一张、只给一枚凶。
    engine = _realm_engine(hand=())
    _add_xiong(engine, 1, 1, owner=0)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SELECT_OPTION"] = _choose("seat:3")
    _clear_query(engine, players)
    assert engine.pending.kind == "SELECT_OPTIONS" and engine.pending.actor == 1, "多选面挂起"
    action = next(
        a
        for a in engine.pending.legal_actions
        if isinstance(a, SelectOptions) and set(a.choices) == {"zhelie:2"}
    )
    engine.submit(action)
    run_queries(
        engine,
        players,
        _stop_at_suspended("SELECT_OPTION", lambda q: str(q.skill_id) == f"{MO_ZHELIE}:spread"),
    )
    assert engine.pending.actor == 0, "选人这一步转交给 G"
    assert len(engine.state.player(0).hand) == 1, "挂起时 G 已经只摸了 1 张"
    engine.submit(_choose("seat:3")(engine.pending))
    run_queries(engine, players, _stop_at_play(2))
    assert len(engine.state.player(0).hand) == 1, "续跑不重复摸牌"
    assert _xiong(engine, 3, owner=0) == 1, "续跑只给一枚凶"
    assert _xiong(engine, 1, owner=0) == 0, "T 的凶在清算末清掉"

    # ④ 濒死中挂起再续跑：凶变②回 1 后仍求桃；全程只入境一次、只回 1 点。
    engine = _guanyu_engine(hand=(dodge[2],), hp=1, turn_seat=1)
    engine.state.player(2).hand.append(peach)
    players = [_Script() for _ in range(4)]
    players[2].handlers["PEACH"] = lambda query: _use_action(query, source=peach, targets=(0,))
    _damage_frame(engine, 0, 2)
    run_queries(engine, players, _stop_at_suspended("PEACH"))
    assert engine.pending.kind == "PEACH", "濒死求桃窗口挂起"
    assert engine.state.player(0).hp == 0, "凶变②回到 0 点，仍需桃"
    assert _in_realm(engine, 0)
    run_queries(engine, players, _stop_at_play(1))
    assert engine.state.player(0).hp == 1, "续跑后只回 1 点（没有重复回血）"
    assert engine.state.player(0).realm_id == MO_ZHELIE, "只入境一次（引擎魔境槽）"
    assert engine.state.player(2).hand == [], "那张桃用掉了"

    # ⑤ 重放（磁带）与存读档一致。
    def build() -> Engine:
        engine = _realm_engine(hand=())
        _add_xiong(engine, 1, 1, owner=0)
        return engine

    engine = build()
    players = [_Script() for _ in range(4)]
    _clear_query(engine, players)
    _answer_clear(engine, players, ("zhelie:2",), next_actor=2)
    seed, tape = tape_from_journal(engine.records)
    replay = build()
    run_until(replay, [TapePlayer(tape)] * len(engine.state.players), _stop_at_play(2))
    assert replay.journal() == engine.journal(), "重放的记录流必须逐字节相等"

    dump = engine.state.model_dump_json()
    loaded = GameState.model_validate_json(dump)
    # `public_surface` 是只增缓冲（事件对象往返后形状不同），比对存读档要看**玩局事实**。
    for field in ("players", "turn_seat", "round", "turn_seq", "deck", "discard", "processing", "round_use_counts"):
        assert loaded.model_dump()[field] == engine.state.model_dump()[field], f"{field} 往返一致"
    assert [
        (p.markers, p.suppressed_skills, p.skill_levels, p.hp, p.hp_max)
        for p in loaded.players
    ] == [
        (p.markers, p.suppressed_skills, p.skill_levels, p.hp, p.hp_max)
        for p in engine.state.players
    ], "标记 / 失效 / 等级 / 体力都随档保存"


# ---------------------------------------------------------------------------
# 04 / T13 的展示面：鸷烈境座位标签（投影读口，与 `visible_snapshot` 同一条路径）
# ---------------------------------------------------------------------------


def test_zhelie_badge_shows_on_the_owner_seat_only() -> None:
    """魔境标签（mo-realm 票 02 的统一 `realm` 标签）挂在拥有者座位上；退境即消失。

    旧断言查的是 `zhelie` / `in_realm` 两条**分开的** tag（一条靠标记实例、一条靠布尔）：
    本票把它们合并成一条引擎魔境读口，带 `realm_id` 与入境序号（常驻层单槽的契约）。
    """
    from sgs_web.projection import seat_hero_tags

    engine = _realm_engine(hand=())
    tags = {tag["tag"]: tag for tag in seat_hero_tags(engine.state, 0)}
    assert tags["realm"]["label"] == "鸷烈境", "标签名 = 魔境的中文短名"
    assert tags["realm"]["realm_id"] == MO_ZHELIE
    assert tags["realm"]["realm_order"] == engine.state.player(0).realm_order > 0
    assert not any(tag["tag"] == "in_realm" for tag in seat_hero_tags(engine.state, 0)), (
        "旧 `in_realm` 布尔标签已删"
    )
    assert not any(tag["tag"] == "realm" for tag in seat_hero_tags(engine.state, 1)), (
        "魔境标签只画在拥有者座位上"
    )

    _kill(engine, 3)
    assert not any(tag["tag"] == "realm" for tag in seat_hero_tags(engine.state, 0)), (
        "退境后标签消失"
    )


# ---------------------------------------------------------------------------
# 按钮文案：毒侵 / 凶变① / 鸷烈境③ 的选项中文（用户 2026-12-15 验收窗口 1 报障）
# ---------------------------------------------------------------------------


def test_the_mo_guanyu_option_labels_are_chinese_on_both_sides() -> None:
    """按钮文案：前端 `options.js:OPTION_LABELS` 与引擎 `option_texts` 逐字同文。

    用户 2026-12-15 实机报障：毒侵的两个按钮显示选项 id 原文；鸷烈境③的多选弹窗只剩
    数字。本仓纪律是"中文按钮文案住 `options.js:OPTION_LABELS`"，同时引擎随询问下发的
    `option_texts` 也要有同一份——两份缺一不可、逐字一致（与【霆威】/【义云】同一条纪律）。
    `{name}` 那几项按公开名称（魔·关羽 = 「关羽」）填。
    """
    from sgs.skills.hero_mo_guanyu import (
        DUQIN_OPTION_TEXTS,
        XIONGBIAN_OPTION_TEMPLATES,
        ZHELIE_OPTION_TEMPLATES,
    )

    source = (
        REPO_ROOT / "tools" / "sgs_web" / "static" / "options.js"
    ).read_text(encoding="utf-8")
    labels = dict(re.findall(r'"([A-Za-z0-9_:]+)":\s*"([^"]+)"', source))

    expected = {
        **DUQIN_OPTION_TEXTS,
        **{option: text.format(name="关羽") for option, text in XIONGBIAN_OPTION_TEMPLATES.items()},
        **{option: text.format(name="关羽") for option, text in ZHELIE_OPTION_TEMPLATES.items()},
    }
    assert set(expected) == {
        "duqin:lose_hp",
        "duqin:discard",
        "xiongbian:lose_hp",
        "xiongbian:discard",
        "zhelie:1",
        "zhelie:2",
        "zhelie:3",
        "zhelie:4",
    }
    for option, text in expected.items():
        assert option in labels, f"前端 OPTION_LABELS 缺 {option}（按钮会回落成 id 原文）"
        assert labels[option] == text, "前端与引擎的按钮文案必须逐字一致"
        assert text != option and re.search(r"[\u4e00-\u9fff]", text), "按钮上应是中文"


# ---------------------------------------------------------------------------
# 语音 / 墨字：四技能 + 鸷烈境都真的公告，变体目录对齐素材分组（用户 2026-12-15）
# ---------------------------------------------------------------------------


def _voice_pairs(engine: Engine) -> list[tuple[str, str | None]]:
    """这次账本里的 (技能 id, 变体目录) 序列（`skill_activations` 的公开读口）。"""
    return [(str(item.skill_id), item.variant) for item in engine.skill_activations]


def test_every_skill_announces_ink_on_the_real_action() -> None:
    """「墨字全部补上」：毒侵 / 陷围 / 武魔 / 凶变 / 鸷烈境 真的发生时都有公告（语音同源）。"""
    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    peach = cards_of_type(PACK, "peach")[0]

    # 毒侵：用一张真牌 ⇒ 一次公告（平铺 `voice/毒侵/`，没有变体目录）。
    engine = _guanyu_engine(hand=(slash, dodge))
    _drive_card(engine, engine.state.card(slash), targets=(1,))
    assert _voice_pairs(engine) == [(DUQIN, None)], f"毒侵要出一次墨字/语音：{_voice_pairs(engine)}"

    # 陷围：别人回合末移去 1 凶并出刀 ⇒ 一段播一次；结算后仍有凶（二段：减上限 + 火伤）
    # ⇒ 再播一次（用户 2026-12-15「限围二段效果补上语音」）。`voice/陷围/` 平铺。
    engine = _guanyu_engine(hand=(slash, peach, dodge), turn_seat=1)
    _add_xiong(engine, 0, 2)
    players = [_Script() for _ in range(4)]
    players[0].handlers["RESPOND"] = _use_handler(source=slash, targets=(1,))
    run_queries(engine, players, _stop_at_play(2))
    pairs = _voice_pairs(engine)
    assert [skill for skill, _variant in pairs].count(XIANWEI) == 2, (
        f"陷围一段（移凶出刀）与二段（减上限 + 火伤）各播一次：{pairs}"
    )

    # 凶变①：出牌阶段结束（有人在范围内）⇒ `①` 分组（`voice/凶变/①/`）。
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, hand=(dodge,)),
            SeatSpec(hero="caocao", hand=(peach,)),
            SeatSpec(hero="liubei"),
            SeatSpec(hero="sunquan"),
        ],
    )
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_play(0))
    _end_guan_yu_play_and_stop(engine, players)
    pairs = _voice_pairs(engine)
    assert (XIONGBIAN, "①") in pairs, f"凶变① 要带 ① 分组：{pairs}"

    # 凶变② + 入境：失去所有手牌 ⇒ `②` 分组（还没素材 ⇒ 只亮字）+ 入境 `开启` 分组。
    engine = _guanyu_engine(hand=(dodge,), turn_seat=1)
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    run_queries(engine, players, _stop_at_play(2))
    pairs = _voice_pairs(engine)
    assert (XIONGBIAN, "②") in pairs, f"凶变② 要带 ② 分组（素材缺，仍亮字）：{pairs}"
    assert ("hero.mo_guanyu.zhelie_enter", "开启") in pairs, (
        f"进入鸷烈境要带 开启 分组（`voice/鸷烈境/开启/`）：{pairs}"
    )


def test_wumo_takes_the_in_realm_voice_on_the_moment_of_the_conversion() -> None:
    """【武魔】入境后走 `voice/武魔/境内/`：变体在**发动那一刻**由引擎算（不按读取时状态重读）。"""
    dodge = cards_of_type(PACK, "dodge")[0]
    peach = cards_of_type(PACK, "peach")[0]

    def _convert_in_play(engine: Engine) -> None:
        players = [_Script() for _ in range(4)]
        run_queries(
            engine,
            players,
            lambda e: e.pending is not None
            and str(e.pending.kind) == "PLAY_PHASE"
            and e.pending.actor == 0,
        )
        players[0].handlers["PLAY_PHASE"] = lambda query: _use_action(
            query, source=dodge, product="slash", include_transform=True
        )
        run_queries(engine, players, _stop_at_play(2))

    # 未入境：平铺那一层（variant 缺省）。
    engine = _guanyu_engine(hand=(dodge, peach))
    _convert_in_play(engine)
    plain = [variant for skill, variant in _voice_pairs(engine) if skill == WUMO]
    assert plain and set(plain) == {None}, f"未入境的武魔不带变体：{_voice_pairs(engine)}"

    # 入境（境内窗口里也会出刀 / 清算）：全部 `境内`——**即使同一批后面已经退境**。
    engine = _realm_engine(hand=(dodge, peach))
    _convert_in_play(engine)
    realm = [variant for skill, variant in _voice_pairs(engine) if skill == WUMO]
    assert realm and set(realm) == {"境内"}, f"境内的武魔都走 境内 分组：{_voice_pairs(engine)}"
    assert not _in_realm(engine, 0), "这批里已经退境（变体必须在发动那刻取样，不能读当前状态）"


def test_the_zhelie_events_map_to_the_chinese_name_and_material_variants() -> None:
    """接入层：鸷烈境三条事件 = 名字「鸷烈境」+ `开启` / `②`（出刀）/ `③`（清算）三个分组。"""
    from sgs_web.projection import _skill_display_name, skill_events_after

    dodge = cards_of_type(PACK, "dodge")[0]
    peach = cards_of_type(PACK, "peach")[0]
    engine = _realm_engine(hand=(dodge, peach))
    state = engine.state
    assert _skill_display_name(state, MO_ZHELIE) == "鸷烈境", "不是整段牌面文本"
    assert _skill_display_name(state, "hero.mo_guanyu.zhelie_enter") == "鸷烈境"
    assert _skill_display_name(state, "hero.mo_guanyu.zhelie_exit") == "退出鸷烈境"

    players = [_Script() for _ in range(4)]
    run_queries(
        engine,
        players,
        lambda e: e.pending is not None
        and str(e.pending.kind) == "PLAY_PHASE"
        and e.pending.actor == 0,
    )
    players[0].handlers["PLAY_PHASE"] = lambda query: _use_action(
        query, source=dodge, product="slash", include_transform=True
    )
    run_queries(engine, players, _stop_at_play(2))

    events = skill_events_after(
        engine.records,
        after=-1,
        state=engine.state,
        activations=engine.skill_activations,
    )
    pairs = [(event.get("name"), event.get("variant")) for event in events]
    assert ("鸷烈境", "②") in pairs, f"境内②出刀要带 ② 分组：{pairs}"
    assert ("鸷烈境", "③") in pairs, f"境内③清算要带 ③ 分组：{pairs}"
    assert all(event.get("hero") == "魔·关羽" for event in events if event["name"] == "鸷烈境"), (
        "语音按显示名「魔·关羽」查表"
    )


def test_the_spread_option_draws_an_extra_card_when_no_seat_qualifies() -> None:
    """鸷烈境③ 第 2 项新文（用户 2026-12-15）：「若没有符合的角色，你摸 1 张牌」。

    ② 的池子 = T 以外的存活角色（Q3）。池空的唯一边界 = T=G 且已无其他存活者 ⇒ 改成
    G 再摸 1 张（合计 2 张：先摸 1，再因池空补摸 1）。
    """
    engine = _realm_engine(hand=(), turn_seat=0)
    for seat in (1, 2, 3):
        engine.state.player(seat).alive = False
    _add_xiong(engine, 0, 1)
    players = [_Script() for _ in range(4)]
    query = _clear_query(engine, players)
    assert query.actor == 0
    engine.submit(
        next(
            action
            for action in query.legal_actions
            if isinstance(action, SelectOptions) and set(action.choices) == {"zhelie:2"}
        )
    )
    run_queries(
        engine,
        players,
        lambda e: e.pending is None or str(e.pending.kind) != "SELECT_OPTIONS",
    )
    assert len(engine.state.player(0).hand) == 2, "第 2 项：摸 1 张 + 没有符合的角色再摸 1 张"


def test_cuifeng_and_zhelie_resolve_one_at_a_time() -> None:
    """用户 2026-12-15 报障：势赵云【摧锋】还在结算，鸷烈境②的用杀窗口就插进来。

    根因：`_cuifeng_effect` 在 `start_use` 之后**没有让出控制权**（`return "stay"`）——
    `TURN_END` 派发环把同一次派发里剩下的候选（鸷烈境）接着跑，它的 USE 帧压在【决斗】之上。
    修好后每条候选整次结算完才轮到下一条：先【摧锋】（含它的【决斗】响应窗口），再鸷烈境②。
    """
    from sgs.skills.hero_bingshi import CUIFENG

    slash = cards_of_type(PACK, "slash")[0]
    dodge = cards_of_type(PACK, "dodge")[0]
    engine = _engine(
        [
            SeatSpec(hero="shi_zhaoyun"),
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6, hand=(slash, dodge)),
            SeatSpec(hero="liubei"),
            SeatSpec(hero="sunquan"),
        ],
        turn_seat=3,
    )
    _enter_zhelie(engine, 1)
    players = [_Script() for _ in range(4)]
    players[0].handlers["SKILL_ACTIVATION"] = lambda query: find_action(
        query,
        lambda action: isinstance(action, ActivateSkill) and action.skill_id == CUIFENG,
    )
    players[1].handlers["RESPOND"] = lambda query: (
        _use_action(query, source=slash, include_transform=True)
        if str(query.cause) == "WindowCause.ZHELIE"
        else None
    )
    run_queries(engine, players, _stop_at_play(3))
    end = find_action(engine.pending, lambda action: isinstance(action, EndPhase))
    assert end is not None
    engine.submit(end)
    run_queries(engine, players, _stop_at_play(0))

    queried = [
        (record.seq, str(record.query.kind), str(getattr(record.query, "cause", "")))
        for record in engine.records
        if record.kind == "query"
    ]
    duel = [
        seq
        for seq, kind, cause in queried
        if kind == "RESPOND" and cause == "WindowCause.DUEL"
    ]
    zhelie = [
        seq
        for seq, kind, cause in queried
        if kind == "RESPOND" and cause == "WindowCause.ZHELIE"
    ]
    assert duel and zhelie, f"两扇窗口都要出现：{queried}"
    assert max(duel) < min(zhelie), (
        f"【摧锋】的【决斗】整次结算完（含它的响应窗口）之后才轮到鸷烈境②："
        f"duel={duel} zhelie={zhelie}"
    )
    assert [(event.source, event.target, event.amount) for event in engine.damage_events] == [
        (0, 3, 1),
        (1, 0, 1),
    ], "伤害顺序也是先【摧锋】的【决斗】（0→3），再鸷烈境那一刀（1→0）"
    assert engine.state.player(0).hp == 3, "鸷烈境那刀打中座位 0（1 点伤害）"


# ---------------------------------------------------------------------------
# mo-realm 票 02：每座位一个魔境槽 · 后进替换先进 · 进退境副作用（Q1 A / Q17）
# ---------------------------------------------------------------------------


def test_one_realm_per_seat_and_a_new_realm_replaces_the_old() -> None:
    """同座位后进**替换**先进：旧境按正常退境流程结束（①失效撤销 + ④清凶跑掉），再进新境。

    这是 mo-realm 票 02 取代旧「两境互相独立」的那一半：一个座位同时只能有一种魔境，
    替换走**同一个退境出口**（`Engine.leave_realm`，reason=REPLACED），各自只跑一次。
    """
    engine = _engine(
        [
            SeatSpec(hero=MO_GUANYU, hp=6, hp_max=6),
            SeatSpec(hero="caocao"),
            SeatSpec(hero="liubei"),
            SeatSpec(hero="sunquan"),
        ],
        turn_seat=1,
    )
    _enter_zhelie(engine, 0)
    _add_xiong(engine, 0, 1)
    _add_xiong(engine, 2, 1, owner=0)
    first_order = engine.state.player(0).realm_order
    assert DUQIN not in _active(engine, 0), "①：拥有者的锁定技失效"

    # 同一座位的另一种魔境入境 ⇒ 旧境（鸷烈境）按正常退境流程结束。
    assert engine.enter_realm(None, 0, MO_YOUSIJING) is True

    assert engine.state.player(0).realm_id == MO_YOUSIJING, "槽上只剩后进的那一种"
    assert engine.state.player(0).realm_order > first_order, "后进的那一份取新的更大序号"
    active = _active(engine, 0)
    assert DUQIN in active, "旧境的①失效被撤销（退境副作用跑掉）"
    assert MO_ZHELIE not in active, "旧境的 REALM 实例不在解析里"
    assert MO_YOUSIJING in active, "新境的 REALM 实例在解析里"
    assert _xiong(engine, 2, owner=0) == 0, "旧境的④：清其他座位同源「凶」"
    assert _xiong(engine, 0) == 1, "④ 保留拥有者自己的「凶」"
    assert [
        item for item in engine.skill_activations if item.skill_id == "hero.mo_guanyu.zhelie_exit"
    ], "旧境退境照旧播一句退境"

    # 反向：新境（幽思境）本身没有进 / 退境副作用，被替换时只清槽。
    assert engine.enter_realm(None, 0, MO_ZHELIE) is True
    assert engine.state.player(0).realm_id == MO_ZHELIE
    assert DUQIN not in _active(engine, 0), "新境的①重新落下"
    assert MO_YOUSIJING not in _active(engine, 0), "幽思境的 REALM 实例随退境消失"


def test_entering_the_same_realm_twice_is_idempotent() -> None:
    """同 id 幂等：已经在同一种魔境里 ⇒ 不再取新号、不重播进境、不重落失效。"""
    engine = _realm_engine(hand=())
    before = engine.state.player(0).realm_order
    activations = len(engine.skill_activations)
    suppressions = len(engine.state.player(0).suppressed_skills)

    assert engine.enter_realm(None, 0, MO_ZHELIE) is False
    assert engine.state.player(0).realm_id == MO_ZHELIE
    assert engine.state.player(0).realm_order == before, "幂等不动入境序号"
    assert len(engine.skill_activations) == activations, "不重播进境"
    assert len(engine.state.player(0).suppressed_skills) == suppressions


def test_a_dead_seat_cannot_enter_a_realm() -> None:
    """已阵亡的座位不获得魔境（与 `grant_skill` 同姿态的授予口门）。"""
    engine = _realm_engine(hand=())
    assert engine.leave_realm(None, 0, reason=RealmExitReason.REPLACED) is True
    engine.state.player(0).alive = False
    assert engine.enter_realm(None, 0, MO_ZHELIE) is False
    assert engine.state.player(0).realm_id is None


# ---------------------------------------------------------------------------
# mo-realm 票 04：鸷烈境② × 武魔 × 方天 —— 转化清单的目标行带产物答案
# ---------------------------------------------------------------------------


def _stop_at_zhelie_window(engine: Engine) -> bool:
    return (
        engine.pending is not None
        and str(engine.pending.kind) == "RESPOND"
        and str(getattr(engine.pending, "cause", "")) == "WindowCause.ZHELIE"
    )


def test_the_zhelie_wumo_manifest_keys_its_target_rows_by_product_and_submits() -> None:
    """mo-realm 票 04：固定目标窗口 + 多产物（武魔）——目标步的行按 (来源, 产物) 分列。

    方天画戟 + 最后一张手牌：手牌那一源（武魔转化后仍是"最后一张手牌"）逐行 ``max=3``，
    装备区的方天自己 ``max=1``。前端 `preactivationPoolRow` 拿**全部前序答案**（来源牌 +
    产物）精确匹配 ``when``——只按来源分行的行永远命中不到 ⇒ 座位一个都点不了（实机「直接
    卡死，没法选择任何目标」）。两 / 三目标组合走既有确认路径都能提交成功（不是"界面能点、
    服务端拒"）。
    """
    halberd = cards_of_type(PACK, "halberd")[0]
    peach = cards_of_type(PACK, "peach")[0]

    for combo, why in (
        (("seat:2", "seat:1"), "2 目标组合"),
        (("seat:1", "seat:2", "seat:3"), "3 目标组合"),
    ):
        engine = _realm_engine(hand=(peach,), equip=(halberd,))
        players = [_Script() for _ in range(4)]
        run_queries(engine, players, _stop_at_zhelie_window)
        query = engine.pending
        assert query is not None and str(query.cause) == "WindowCause.ZHELIE"

        steps = tuple(query.transform_preactivations[WUMO])
        assert [step.name for step in steps] == ["card", "product", "seat"], (
            f"来源 / 产物 / 目标三步：{[step.name for step in steps]}"
        )
        seat = steps[2]
        assert (seat.min, seat.max) == (1, 3)
        rows = {tuple(row.when): row for row in seat.pool}
        for product in ("slash", "fire_slash", "thunder_slash"):
            hand_row = rows[(str(peach), product)]
            assert hand_row.options == ("seat:1", "seat:2", "seat:3")
            assert hand_row.max == 3, f"手牌是最后一张手牌 ⇒ 方天放宽到 3 个目标：{product}"
            equip_row = rows[(str(halberd), product)]
            assert equip_row.options == ("seat:1", "seat:2", "seat:3")
            assert equip_row.max == 1, f"装备区的方天自己不是手牌 ⇒ 方天不成立：{product}"

        engine.submit(
            ActivateSkill(
                skill_id=WUMO,
                picks=(peach,),
                choices=("slash", *combo),
                answers_seq=query.seq,
            )
        )
        accepted = engine.records[-1]
        assert accepted.kind == "action" and accepted.accepted is True, (
            f"{why}：服务端必须接受（不是「界面能点、服务端拒」）"
        )
        resolved = accepted.action
        assert isinstance(resolved, UseCard)
        assert resolved.card.type == "slash", "选的是普通【杀】"
        assert tuple(resolved.card.virtual_sources) == (peach,)
        assert len(resolved.targets) == len(combo), why
        assert sorted(resolved.targets) == sorted(
            int(choice.split(":")[1]) for choice in combo
        )

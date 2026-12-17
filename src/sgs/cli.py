"""命令行门面：跑一局、打印人类可读的**全知**记录流、退出码 0。

参数有 ``--seed``（票 02 §2）与 ``--players``（票 23：2/4/5/6/7/8、默认 2），
武将发放的 ``--heroes a,b,c`` / ``--hero-pool x,y,z``（票 02：显式指定 / 换启用池），
参与者档位 ``--ai random|heuristic``（票 13：**缺省仍是随机**——默认参与者不动，
M2 的 34 条基准磁带一行不改），以及牌堆档位 ``--deck-profile``（M5-01b：缺省 = 内容包
默认档 ``standard_ex_160``；``standard_108`` 要显式选，非法档位照加载器报错退出 1）。
种子省略时按票 08 现生成 64 位种子、写进 header 并在 stdout 打印，事后可原样重跑。
坏数据、非法人数与非法行动都走 stderr + 退出码 1。
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from sgs.agents import HeuristicPlayer, Participant, RandomPlayer
from sgs.data import (
    IDENTITY_LABELS,
    DataLoadError,
    HeroDealError,
    load_content_pack,
    validate_rule_config,
)
from sgs.engine import (
    Engine,
    IllegalActionError,
    JournalRecord,
    ai_stream,
    new_seed,
)
from sgs.state import CardRef, Zone, ZoneRef

__all__ = ["main", "render"]


def _csv(raw: str) -> tuple[str, ...]:
    """``a,b,c`` → ``("a", "b", "c")``；空白与空项一律剔除。"""
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _player(name: str, stream) -> Participant:
    """按档位名造一个参与者；传进来的是该座位自己的 ``ai:<seat>`` 子流（票 12）。"""
    if name == "heuristic":
        return HeuristicPlayer(stream)
    return RandomPlayer(stream)


def main(argv: list[str] | None = None) -> int:
    """解析命令行参数、跑完整局并返回进程退出码。"""
    parser = argparse.ArgumentParser(
        prog="sgs",
        description="跑一局《三国杀》（M1 引擎骨架）并打印事件流。",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="随机种子；省略时现生成一个 64 位种子。",
    )
    parser.add_argument(
        "--players",
        type=int,
        default=2,
        help="座位数：2/4/5/6/7/8；默认 2（2 人局是无身份 1v1）。",
    )
    parser.add_argument(
        "--heroes",
        type=_csv,
        default=(),
        help="显式指定武将（逗号分隔、按座位序）；给出时跳过随机发放。",
    )
    parser.add_argument(
        "--hero-pool",
        type=_csv,
        default=None,
        help="随机发放用的启用池（逗号分隔）；省略 = 无武将模式。",
    )
    parser.add_argument(
        "--ai",
        choices=("random", "heuristic"),
        default="random",
        help="参与者档位：random（缺省，均匀随机）或 heuristic（规则启发式）。",
    )
    parser.add_argument(
        "--deck-profile",
        default=None,
        help="牌堆档位（内容包 decks 的键）；省略 = 内容包默认档（standard_ex_160）。",
    )
    args = parser.parse_args(argv)

    # 人数值域只在规则配置里有第二份；这里直接用它的加载期校验，不再抄一遍 2/4/5/6/7/8。
    try:
        rule_config = validate_rule_config({"player_count": args.players})
    except DataLoadError as error:
        details = "；".join(f"{item.loc} {item.got}" for item in error.errors)
        print(f"人数非法：{details}", file=sys.stderr)
        return 1

    seed = args.seed if args.seed is not None else new_seed()
    # 种子闸门只在唯一随机源里有第二份；这里借 ai_stream 的报错（不另抄值域），
    # 顺便把每座位的子流一次建好。
    try:
        streams = [
            ai_stream(seed, seat) for seat in range(rule_config.player_count)
        ]
    except ValueError as error:
        print(f"种子非法：{error}", file=sys.stderr)
        return 1

    try:
        pack = load_content_pack(deck_profile=args.deck_profile)
    except DataLoadError as error:
        print(error.report(), file=sys.stderr)
        return 1

    try:
        engine = Engine.new_game(
            seed=seed,
            rule_config=rule_config,
            pack=pack,
            heroes=args.heroes,
            hero_pool=args.hero_pool,
        )
    except HeroDealError as error:
        print(f"武将发放非法：{error}", file=sys.stderr)
        return 1
    participants: list[Participant] = [
        _player(args.ai, stream) for stream in streams
    ]
    try:
        engine.run(participants)
    except IllegalActionError as error:
        print(f"非法行动：{error}", file=sys.stderr)
        return 1

    print(f"seed = {seed}")
    for record in engine.records:
        print(render(record))
    return 0


def render(record: JournalRecord) -> str:
    """把一条记录渲染成人类可读的一行（表现层只渲染事件流，引擎不产出表现文本）。"""
    kind = record.kind
    if kind == "header":
        config = record.rule_config.model_dump(mode="json")
        return (
            f"header 种子={record.seed} 内容包={record.pack_id} "
            f"牌堆档位={record.deck_profile} 事件版本={record.event_schema_version} "
            f"规则配置={config}"
        )
    if kind == "timing":
        who = f" 座位={record.actor}" if record.actor is not None else ""
        cards = f" 牌={_cards(record.cards)}" if record.cards else ""
        return f"#{record.seq:<4} 时机 {record.timing.label}{who}{cards}"
    if kind == "delta":
        if record.delta_type == "card_move":
            return (
                f"#{record.seq:<4} 牌移动 {_zone_label(record.from_zone)}→"
                f"{_zone_label(record.to_zone)} 来源={record.reason.value} "
                f"{_cards(record.cards)}"
            )
        if record.delta_type == "hp_change":
            return (
                f"#{record.seq:<4} 体力 座位={record.seat} "
                f"{record.before}→{record.after}（{record.amount:+d}）"
            )
        if record.delta_type == "chained_change":
            # 横置 / 解除横置（M5-03）：只作调试转写；面向玩家的措辞归 M5-08d。
            state = "横置" if record.chained else "解除横置"
            return f"#{record.seq:<4} 连环 座位={record.seat} {state}"
        if record.delta_type == "flipped_change":
            # 翻面：只作调试转写；面向玩家的措辞归网页叙事 / 事件流。
            state = "翻面（背面朝上）" if record.flipped else "翻回正面"
            return f"#{record.seq:<4} 翻面 座位={record.seat} {state}"
        if record.delta_type == "wine_change":
            # 【酒】加伤（M5-04）：只作调试转写；面向玩家的措辞归 M5-08d。
            state = "加伤生效" if record.active else "加伤解除"
            return f"#{record.seq:<4} 酒 座位={record.seat} {state}"
        if record.delta_type == "show":
            # 展示（票 02；火攻 1 张 / 润微牌堆顶 N 张）：公开事实、牌不移动。
            # 旧录像的 ``card_reveal`` / ``deck_reveal`` 仍按下面两条转写。
            where = "展示牌堆顶" if record.from_zone.zone.value == "deck" else "亮牌"
            return f"#{record.seq:<4} {where} 座位={record.seat} {_cards(tuple(record.cards))}"
        if record.delta_type == "card_reveal":
            # 火攻亮牌（M5-06，票 02 前的旧录像）：公开事实；面向玩家的措辞归 M5-08a。
            return f"#{record.seq:<4} 亮牌 座位={record.seat} {_cards((record.card,))}"
        if record.delta_type == "deck_reveal":
            # 牌堆顶展示（bingshi-jie-lu-yusheng 票 02，票 02 前的旧录像）：不移动、不动牌序。
            return f"#{record.seq:<4} 展示牌堆顶 座位={record.seat} {_cards(tuple(record.cards))}"
        if record.delta_type == "identity_deal":
            return (
                f"#{record.seq:<4} 身份 座位={record.seat} "
                f"{IDENTITY_LABELS[record.identity]}"
            )
        if record.delta_type == "identity_reveal":
            return (
                f"#{record.seq:<4} 亮明身份 座位={record.seat} "
                f"{IDENTITY_LABELS[record.identity]}"
            )
        if record.delta_type == "hp_max_change":
            # 体力上限变化（觉醒技的"减 1 点体力上限"）：只作调试转写。
            return (
                f"#{record.seq:<4} 体力上限 座位={record.seat} "
                f"{record.before}→{record.after}（{record.amount:+d}）"
            )
        if record.delta_type == "deck_shuffle":
            return (
                f"#{record.seq:<4} 洗牌 {_zone_label(record.from_zone)}→牌堆 "
                f"{_cards(record.cards)}"
            )
        # 其余 delta（标记 / 技能授予与失去 / 帧标签 / 轮次…）不专门转写：只报类型与序号，
        # **不猜字段**。这里是旧的 `deck_shuffle` 兜底分支，任何未覆盖的 delta 都会在读
        # `from_zone` 时炸掉——换池后 seed 7 的 5 人局出现觉醒技，才把它暴露出来。
        return f"#{record.seq:<4} {record.delta_type}"
    if kind == "query":
        candidates = "、".join(action.kind for action in record.query.legal_actions)
        return (
            f"#{record.seq:<4} 询问 {record.query.kind} → 座位={record.query.actor} "
            f"候选[{candidates}] {record.query.prompt}"
        )
    if kind == "action":
        state = "接受" if record.accepted else f"拒绝（{record.reason}）"
        return f"#{record.seq:<4} 应答 {record.action.kind} → {state}"
    if kind == "frame":
        label = f" return_to={record.return_to}" if record.return_to else ""
        return (
            f"#{record.seq:<4} 帧 {record.op} {record.frame_kind.value} "
            f"id={record.frame_id} 深度={record.depth}{label}"
        )
    winners = "、".join(str(seat) for seat in record.winners)
    if record.side is not None:
        # 身份局没有单一获胜座位：读获胜方 + 该侧全部座位（含阵亡者，票 25）。
        who = f"胜方={record.side} 获胜者=[{winners}]"
    else:
        who = f"胜者={record.winner} 获胜者=[{winners}]"
    return (
        f"#{record.seq:<4} 终局 结果={record.result} {who} "
        f"原因={record.reason} 检测点序号={record.check_seq}"
    )


def _cards(cards: Sequence[CardRef]) -> str:
    return "、".join(f"{card.name}{card.suit}{card.rank}" for card in cards)


def _zone_label(ref: ZoneRef | None) -> str:
    if ref is None:
        return "（初次）"
    label = {
        Zone.DECK: "牌堆",
        Zone.HAND: "手牌",
        Zone.DISCARD: "弃牌堆",
        Zone.PROCESSING: "处理区",
        Zone.EQUIP: "装备区",
        Zone.JUDGE: "判定区",
    }.get(ref.zone, ref.zone.value)
    if ref.seat is None:
        return label
    return f"座位{ref.seat} {label}"

"""U4-01 / spec D3：飞行分类表必须对引擎的每个 ``reason × to_zone`` 给出裁定。

失败模式（本文件的判据）：**引擎多出一个 reason / 一个去向区，而前端分类表没登记**。
形状照 ``tests/test_m5_no_leak.py::test_every_delta_type_has_a_no_leak_case`` 的"新类型
必须登记"：登记表不是测试里另抄一份，而是从产品文件 ``tools/sgs_web/static/anim.js`` 的
``const ANIM_FLIGHT_RULES = [...]`` 字面量解析出来；期望面从**引擎真源**来：

- reason 清单 = :class:`sgs.state.models.MoveReason`（新增枚举值 ⇒ 这里变红）；
- 去向区清单 = :class:`sgs.state.models.Zone`（新增区 ⇒ 这里变红）；
- 真记录里的 ``(reason, to_zone, from_zone)`` 组合 = ``tests/replays/*.jsonl`` 的 47 条
  标准录像（引擎唯一写出的组合面）。每条都必须解析到一条**非空**裁定——不飞的裁定只有两条：

  1. ``processing → discard``（D3：使用 / 判定收尾不飞，舞台淡出已表达离场）；
  2. ``USE → processing`` 且**载荷牌面是装备**（shan-shenzhaoyun 票 06 / spec D9：使用
     装备牌那一段不飞，置入装备区从手牌起跑）。

  第 2 条是**专用抑制**（规则上带 ``equipment: true``，不是按牌名名单），故本文件把契约
  扩成"**抑制也算已登记**"：装备段必须解析到那条抑制，其余记录的移动仍各有一条飞行。

匹配规则与产品同一条：按 ``anim.js`` 里的**文件顺序**取第一条命中的规则；``reason: "*"``
是"任意 reason"的通配（只用于 ``processing → discard`` 这一条不放行的裁定）；
``equipment: true`` 只在该条移动的载荷牌面是装备时命中（票 06 的唯一判据轴）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from sgs.state.models import MoveReason, Zone

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "tools" / "sgs_web" / "static"
REPLAYS_DIR = REPO_ROOT / "tests" / "replays"

_RULES_BLOCK = re.compile(r"const ANIM_FLIGHT_RULES =\s*\[(?P<body>.*?)\n\];", re.S)
_RULE = re.compile(
    r"\{\s*reason:\s*\"(?P<reason>[A-Z_]+|\*)\"\s*,\s*to:\s*\"(?P<to>[a-z_]+)\"\s*"
    r"(?:,\s*from:\s*\"(?P<from>[a-z_]+)\"\s*)?"
    r"(?:,\s*equipment:\s*(?P<equipment>true|false)\s*)?"
    r",\s*kind:\s*(?P<kind>null|\"[a-z_]+\")\s*\}",
    re.M,
)


@dataclass(frozen=True)
class Rule:
    reason: str
    to: str
    from_zone: str | None
    equipment: bool
    kind: str | None


def _flight_rules() -> list[Rule]:
    """``anim.js`` 的分类表（按文件顺序；匹配"第一条命中"就用这个顺序）。"""
    path = STATIC_DIR / "anim.js"
    assert path.is_file(), "缺少产品文件 anim.js（U4-01 把原型提升成产品文件）"
    block = _RULES_BLOCK.search(path.read_text(encoding="utf-8"))
    assert block is not None, (
        "anim.js 里找不到 `const ANIM_FLIGHT_RULES = [ ... ];` 字面量；"
        "D3 的登记表必须是可机械读到的有序规则表"
    )
    rules: list[Rule] = []
    for match in _RULE.finditer(block.group("body")):
        kind_token = match.group("kind")
        kind = None if kind_token == "null" else kind_token.strip('"')
        rules.append(
            Rule(
                reason=match.group("reason"),
                to=match.group("to"),
                from_zone=match.group("from"),
                equipment=match.group("equipment") == "true",
                kind=kind,
            )
        )
    assert rules, "anim.js 的 ANIM_FLIGHT_RULES 是空的（分类表没落地）"
    return rules


def _resolve(
    rules: list[Rule],
    reason: str,
    to_zone: str,
    from_zone: str,
    *,
    equipment: bool = False,
) -> Rule | None:
    """产品同一口径：首条命中（``reason`` 通配 ``*``；``from`` 缺省 = 任意来源区；
    ``equipment: true`` 只在载荷牌面是装备时命中）。"""
    for rule in rules:
        if rule.reason not in (reason, "*"):
            continue
        if rule.to != to_zone:
            continue
        if rule.from_zone is not None and rule.from_zone != from_zone:
            continue
        if rule.equipment and not equipment:
            continue
        return rule
    return None


def _recorded_moves() -> set[tuple[str, str, str]]:
    """47 条标准录像里真实写出的 ``(reason, to_zone, from_zone)`` 组合。"""
    combos: set[tuple[str, str, str]] = set()
    for path in sorted(REPLAYS_DIR.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record.get("delta_type") != "card_move":
                continue
            combos.add(
                (
                    record["reason"],
                    record["to_zone"]["zone"],
                    record["from_zone"]["zone"],
                )
            )
    return combos


def test_every_move_reason_has_a_registered_flight_ruling() -> None:
    """新增一种 ``MoveReason`` 必须先在分类表里登记（通配 ``*`` 不算登记 reason）。"""
    rules = _flight_rules()
    registered = {rule.reason for rule in rules}
    missing = sorted({reason.value for reason in MoveReason} - registered)
    assert not missing, (
        "sgs.state.models.MoveReason 新增了未登记的移动原因："
        f"{missing}。请在 anim.js 的 ANIM_FLIGHT_RULES 里给每个去向区补一条裁定"
    )


def test_every_zone_has_a_registered_destination_ruling() -> None:
    """新增一个 ``Zone`` 必须至少有一种"落到这个区"的裁定（去向锚点 / 飞或不飞）。"""
    rules = _flight_rules()
    registered = {rule.to for rule in rules}
    missing = sorted({zone.value for zone in Zone} - registered)
    assert not missing, (
        "sgs.state.models.Zone 新增了未登记的目的地区："
        f"{missing}。请在 anim.js 的 ANIM_FLIGHT_RULES 里登记该去向区（可写 kind: null）"
    )


def test_only_the_equipment_use_leg_and_processing_to_discard_are_registered_without_a_flight() -> None:
    """不飞裁定恰好两条：D3 的收尾 + 票 06 的装备使用段（后者带 ``equipment: true``）。

    其它任何组合登记成 ``kind: null`` 都是在悄悄吞掉一条牌移动；要停飞必须改 D3 / D9 并说明。
    """
    no_flight = [rule for rule in _flight_rules() if rule.kind is None]
    assert [(rule.reason, rule.to, rule.from_zone, rule.equipment) for rule in no_flight] == [
        ("USE", "processing", None, True),
        ("*", "discard", "processing", False),
    ], f"不飞裁定只有『装备牌的使用段』与『处理区 → 弃牌堆』两条，实际：{no_flight}"


def test_the_equipment_suppression_wins_only_for_the_equipment_payload() -> None:
    """票 06：装备段的抑制排在通用的「使用 → 处理区」**之前**，且只对装备判据生效。

    判据是载荷牌面（``CardRef.slot`` 非空 = 装备）——本文件只喂布尔轴；"不按牌名名单"由
    ``tests/test_web_static.py`` 的静态用例钉。
    """
    rules = _flight_rules()
    suppressed = _resolve(rules, "USE", "processing", "hand", equipment=True)
    assert suppressed is not None and suppressed.kind is None and suppressed.equipment, (
        "装备牌的使用段必须解析到专用抑制（kind: null + equipment: true）"
    )
    plain = _resolve(rules, "USE", "processing", "hand", equipment=False)
    assert plain is not None and plain.kind == "use" and not plain.equipment, (
        f"非装备的「使用 → 处理区」照常飞（第一条命中不能是装备那条）：{plain}"
    )
    # 取消 / 无效的收尾（处理区 → 弃牌堆）：装备那条飞、其余仍不飞。
    cancel = _resolve(rules, "USE", "discard", "processing", equipment=True)
    assert cancel is not None and cancel.kind == "discard", (
        f"装备牌的取消 / 无效收尾要从手牌飞弃牌堆（kind: discard）：{cancel}"
    )
    staged_out = _resolve(rules, "USE", "discard", "processing", equipment=False)
    assert staged_out is not None and staged_out.kind is None and not staged_out.equipment, (
        f"D3 的『处理区 → 弃牌堆不飞』对非装备仍然成立：{staged_out}"
    )


def test_every_recorded_move_resolves_to_a_flight() -> None:
    """引擎真记录里的每个组合都要解析到裁定——**抑制也算已登记**（票 06）。

    逐组合喂两种载荷（非装备 / 装备）：
    - ``USE → processing``：装备 = 专用抑制，非装备照常飞；
    - ``processing → discard``：非装备 = D3 的抑制，装备（取消 / 无效）= 飞弃牌堆；
    - 其余组合：两种载荷解析到**同一条**飞行裁定（装备判据只细化那两段）。
    """
    rules = _flight_rules()
    combos = _recorded_moves()
    assert len(combos) >= 25, (
        "录像扫描面异常（只找到 "
        f"{len(combos)} 种组合）：判据样本不足以代表引擎会写出的组合面"
    )
    unregistered: list[str] = []
    swallowed: list[str] = []
    wrong: list[str] = []
    for reason, to_zone, from_zone in sorted(combos):
        label = f"{reason} {from_zone}→{to_zone}"
        plain = _resolve(rules, reason, to_zone, from_zone, equipment=False)
        equip = _resolve(rules, reason, to_zone, from_zone, equipment=True)
        if plain is None or equip is None:
            unregistered.append(label)
            continue
        if (reason, to_zone) == ("USE", "processing"):
            if equip.kind is not None or not equip.equipment:
                wrong.append(f"{label}（装备段应解析为专用抑制：{equip}）")
            if plain.kind is None:
                swallowed.append(f"{label}（非装备的使用段必须飞）")
            continue
        if to_zone == "discard" and from_zone == "processing":
            # 引擎的「取消 / 无效」收尾是 ``MoveReason.USE``（``move_processing_card_to_discard``）；
            # 弃置 / 判定的同形移动仍按 D3 一条都不飞。
            if plain.kind is not None:
                wrong.append(f"{label}（非装备的收尾必须不飞：{plain}）")
            if reason == "USE":
                if equip.kind != "discard":
                    swallowed.append(f"{label}（装备的取消收尾应飞 discard：{equip}）")
            elif equip != plain:
                wrong.append(f"{label}（D3 的收尾对装备与非装备同裁定：{equip}）")
            continue
        if plain.kind is None or equip.kind is None:
            swallowed.append(label)
        elif plain != equip:
            wrong.append(f"{label}（装备判据只该细化装备段：非装备 {plain} / 装备 {equip}）")
    assert not unregistered, (
        "引擎会写出、但 anim.js 没有裁定的组合（未登记 = 界面上没有飞行）：\n"
        + "\n".join(unregistered)
    )
    assert not swallowed, (
        "这些真移动被登记成了不飞（该飞却没飞）：\n" + "\n".join(swallowed)
    )
    assert not wrong, (
        "装备判据只该命中『使用装备牌』那两段，这些组合的裁定跑偏了：\n"
        + "\n".join(wrong)
    )


def test_a_new_reason_or_zone_is_not_accidentally_covered_by_the_wildcard() -> None:
    """守卫的反面：没登记的新 reason / 新去向区解析为 None（= 界面会标"未登记"）。

    只按 ``(reason, to_zone)`` 判未登记：登记过的组合换一个来源区仍算已登记（``from``
    只是细化，不是第二把钥匙）。
    """
    rules = _flight_rules()
    assert _resolve(rules, "TELEPORT", "hand", "deck") is None
    assert _resolve(rules, "DRAW", "moon", "deck") is None
    assert _resolve(rules, "DRAW", "hand", "moon") is not None, (
        "``from`` 只是 (reason, to_zone) 的细化：已登记的组合换来源区仍然有裁定"
    )

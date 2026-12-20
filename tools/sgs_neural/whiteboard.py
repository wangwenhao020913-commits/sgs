"""标准白板斗地主建局（ai-neural-pilot 票 01 / spec §4.1）。

白板 = **三座合成武将**：没有武将牌技能，仍保留性别、势力、体力、装备与斗地主模式规则
（地主先手、飞扬 / 跋扈、农民阵亡奖励）。建局口径只有这一处：

- 身份 / 地主席位沿用产品斗地主抽签（不另写一份阵营规则）；
- 三座 ``PveSeat(hero=None, ...)`` 写进 ``RuleConfig.pve.seats``，随 header 自证；
- 性别 / 势力按座位独立采样（``whiteboard_attrs`` 子流，固定六次抽取次序），
  **不是**固定 8 模板；允许三座同性 / 同势力；
- 同一 seed 的所有臂共享同一份 ``RuleConfig``——换臂只换参与模型；
- **只清将池 / 只删 hero id 都不够**：前者仍抽真将（引擎对 ``pve.seats`` 与
  ``hero_pool=()`` 互斥 fail-closed），后者会丢性别 / 势力。本模块只产出合成座位，
  调用方不接触 ``hero_pool`` / ``heroes``。
"""

from __future__ import annotations

from dataclasses import dataclass

from sgs.data import (
    ContentPack,
    Gender,
    Identity,
    Kingdom,
    Mode,
    PveConfig,
    PveSeat,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    SkillGrant,
    load_content_pack,
)
from sgs.engine import Engine, RandomSource
from sgs_doudizhu import (
    DOUDIZHU_DECK_PROFILE,
    DOUDIZHU_MODE_SKILLS,
    DOUDIZHU_PLAYER_COUNT,
    doudizhu_draw,
)

__all__ = [
    "ATTR_ORDER",
    "WHITEBOARD_ATTR_STREAM",
    "WHITEBOARD_HP",
    "WHITEBOARD_LANDLORD_BONUS",
    "WHITEBOARD_NAME",
    "WhiteboardDeal",
    "WhiteboardSeat",
    "sample_whiteboard_attrs",
    "whiteboard_deal",
    "whiteboard_engine",
    "whiteboard_rule_config",
]

WHITEBOARD_ATTR_STREAM = "whiteboard_attrs"
"""性别 / 势力专用子流（独立于 ``shuffle`` / ``identity`` / ``hero`` / ``select`` / ``ai``）。"""

ATTR_ORDER = ("gender", "kingdom")
"""每个座位的固定抽取次序：席 0 性别、席 0 势力、席 1 性别、席 1 势力……"""

WHITEBOARD_NAME = "标准白板"
"""三座共享的显示名（没有武将牌，名字不承担身份事实）。"""

WHITEBOARD_HP = 4
"""白板武将的基础体力 / 体力上限（标准白板）。"""

WHITEBOARD_LANDLORD_BONUS = 1
"""地主额外 +1 体力上限与初始体力（只加一次，写进座位表）。"""

_GENDERS: tuple[Gender, ...] = (Gender.MALE, Gender.FEMALE)
_KINGDOMS: tuple[Kingdom, ...] = (Kingdom.WEI, Kingdom.SHU, Kingdom.WU, Kingdom.QUN)


@dataclass(frozen=True, slots=True)
class WhiteboardSeat:
    """一个座位的白板属性（性别 / 势力 / 身份是公开事实）。"""

    seat: int
    gender: Gender
    kingdom: Kingdom

    def to_dict(self) -> dict[str, object]:
        return {
            "seat": self.seat,
            "gender": self.gender.value,
            "kingdom": self.kingdom.value,
        }


@dataclass(frozen=True)
class WhiteboardDeal:
    """``seed`` 的完整白板建局事实（不含模型 / 学习座位）；同 seed 跨臂相等。"""

    seed: int
    rule_config: RuleConfig
    sides: tuple[str, ...]
    landlord_seat: int
    seats: tuple[WhiteboardSeat, ...]
    deck_profile: str

    def to_dict(self) -> dict[str, object]:
        return {
            "seed": self.seed,
            "landlord_seat": self.landlord_seat,
            "sides": list(self.sides),
            "seats": [seat.to_dict() for seat in self.seats],
            "deck_profile": self.deck_profile,
        }


def sample_whiteboard_attrs(seed: int) -> tuple[WhiteboardSeat, ...]:
    """按座位独立抽出三座的性别 / 势力。

    固定次序 = 席 0 性别、席 0 势力、席 1 性别、席 1 势力、席 2 性别、席 2 势力；每一步
    分别 ``randbelow(2)`` / ``randbelow(4)``。只读 ``whiteboard_attrs`` 子流，不消耗引擎
    的 ``shuffle`` / ``identity`` / ``hero`` / ``select`` / ``ai`` 随机数。
    """
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise ValueError(f"种子必须是 [0, 2**64) 的整数：{seed!r}")
    stream = RandomSource(seed).substream(WHITEBOARD_ATTR_STREAM)
    seats: list[WhiteboardSeat] = []
    for seat in range(DOUDIZHU_PLAYER_COUNT):
        gender = _GENDERS[stream.randbelow(len(_GENDERS))]
        kingdom = _KINGDOMS[stream.randbelow(len(_KINGDOMS))]
        seats.append(WhiteboardSeat(seat=seat, gender=gender, kingdom=kingdom))
    return tuple(seats)


def whiteboard_rule_config(seed: int) -> RuleConfig:
    """``seed`` 的标准白板 ``RuleConfig``（身份 / 地主沿用产品斗地主抽签）。"""
    draw = doudizhu_draw(seed=seed)
    landlord = int(draw["landlord_seat"])
    identities = tuple(Identity(value) for value in draw["identities"])
    attrs = sample_whiteboard_attrs(seed)
    seats: list[PveSeat] = []
    for attrs_row in attrs:
        bonus = WHITEBOARD_LANDLORD_BONUS if attrs_row.seat == landlord else 0
        seats.append(
            PveSeat(
                hero=None,
                name=WHITEBOARD_NAME,
                hp=WHITEBOARD_HP + bonus,
                hp_max=WHITEBOARD_HP,
                hp_max_bonus=bonus,
                gender=attrs_row.gender,
                kingdom=attrs_row.kingdom,
            )
        )
    return RuleConfig(
        mode=Mode.PVE,
        player_count=DOUDIZHU_PLAYER_COUNT,
        first_seat=landlord,
        pve=PveConfig(
            variant="doudizhu",
            identities=identities,
            principal=min(
                seat for seat, identity in enumerate(identities) if identity is Identity.ALLY
            ),
            victory=PveVictory(kind=PveVictoryKind.ROUT),
            seats=tuple(seats),
            grants=tuple(
                SkillGrant(seat=landlord, kind="global", id=skill_id)
                for skill_id in DOUDIZHU_MODE_SKILLS
            ),
        ),
    )


def whiteboard_deal(seed: int) -> WhiteboardDeal:
    """``seed`` 的完整白板建局事实（``whiteboard_rule_config`` + 自证用座位属性）。"""
    config = whiteboard_rule_config(seed)
    assert config.pve is not None
    sides = tuple(identity.value for identity in config.pve.identities)
    return WhiteboardDeal(
        seed=seed,
        rule_config=config,
        sides=sides,
        landlord_seat=config.first_seat,
        seats=sample_whiteboard_attrs(seed),
        deck_profile=DOUDIZHU_DECK_PROFILE,
    )


def whiteboard_engine(
    seed: int,
    *,
    pack: ContentPack | None = None,
    journal: bool = True,
) -> Engine:
    """用 ``seed`` 的白板建局造一台引擎（不传 ``hero_pool`` / ``heroes``）。

    ``whiteboard_rule_config`` 自带完整座位表；引擎对“座位表 + hero_pool / heroes”互斥
    fail-closed，故这里不提供任何抽真将的入口。玩家手上的模式技能来自
    ``RuleConfig.pve.grants``（地主飞扬 / 跋扈），与武将牌无关。
    """
    content_pack = pack if pack is not None else load_content_pack(deck_profile=DOUDIZHU_DECK_PROFILE)
    return Engine.new_game(
        seed=seed,
        rule_config=whiteboard_rule_config(seed),
        pack=content_pack,
        journal=journal,
    )

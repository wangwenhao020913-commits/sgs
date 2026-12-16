"""斗地主的产品发牌口径（ai-qeval 票 02 / spec §2.2–2.3、§2.9）。

**一份纯函数，无网页依赖**：网页两拍（`tools/sgs_web/serve.py`）、训练采集
（`tools/sgs_train/`）、考卷 / 观战（`tools/ai_eval/`）共用这一份。抽到这里是为了
「同种子同输出」只有一个真源——`sgs_web.serve` 不再定义第二份（它只 re-export 本模块的
同名对象），`tests/test_doudizhu_shared.py` 钉住「一份」与「逐字段相等」。

产品口径（抽代码前 `serve.py` 已有，逐字照搬）：

- 地主席位 = ``RandomSource(seed).substream("identity").randbelow(3)``（均匀随机、不写死座位）；
- 5 个候选（5 个不同真名，各一版）+ 2 个 AI 将（从 5 个候选真名**之外**抽 2 个不同真名）；
- 地主席 ``hp_max_bonus = 1`` 且初始体力 +1；``identities`` 用抽签结果（不重推）；
- ``principal`` = 最低座号友（占位）；``first_seat`` = 地主；两条 ``kind="global"`` 的
  飞扬 / 跋扈；
- 牌堆档位取内容包的产品默认档（`standard_ex_160`，见 :data:`DOUDIZHU_DECK_PROFILE`）——
  不沿用 `ai_eval curve` 写死的 `standard_108`（spec §2.2）。

**全 AI 抽签席约定**（spec §2.2 / §8.3）：headless 自弈 / 考卷 / 观战固定让 **seat 0**
当「抽签席」——`chosen_hero = candidates[0]`，`ai_heroes` 按座位升序给 seat 1、seat 2。
:func:`doudizhu_all_ai_config` 就是这条共享建局入口；它等价于「人类席固定坐 0、固定选
第 1 个候选」的产品口径，不是新产品逻辑。

``PYTHONPATH=tools``（与 `ai_eval` / `sgs_batch` 同一条）：``.venv`` 是 editable 只指
``src/``，漏写会 ``No module named sgs_doudizhu``。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from sgs.data import (
    Identity,
    Mode,
    PveConfig,
    PveSeat,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    SkillGrant,
    enabled_hero_ids,
    hero_by_id,
)
from sgs.engine import RandomSource

__all__ = (
    "ALL_AI_SEAT",
    "DOUDIZHU_AI_COUNT",
    "DOUDIZHU_CANDIDATE_COUNT",
    "DOUDIZHU_DECK_PROFILE",
    "DOUDIZHU_FIVE_ONE_ONE",
    "DOUDIZHU_MODE_SKILLS",
    "DOUDIZHU_PLAYER_COUNT",
    "doudizhu_all_ai_config",
    "doudizhu_draw",
    "doudizhu_rule_config",
)

DOUDIZHU_PLAYER_COUNT: Final = 3
"""3 人 = 斗地主模式（spec §1.6 / Q9）。"""

DOUDIZHU_CANDIDATE_COUNT: Final = 5
"""玩家 5 选 1 的候选数（5 个不同真名）。"""

DOUDIZHU_AI_COUNT: Final = 2
"""两个 AI 席位；从 5 个候选真名**之外**抽 2 个不同真名（Q2 / Q15）。"""

DOUDIZHU_FIVE_ONE_ONE: Final = "数量不足（5+1+1）"
"""`5+1+1` 数量门的固定文案（spec §1.5 / Q18；全角括号逐字照抄）。"""

DOUDIZHU_MODE_SKILLS: Final = ("mode.doudizhu.feiyang", "mode.doudizhu.bahu")
"""地主的两条模式规则技能（doudizhu 票 07）：`kind="global"` 授给地主席位。"""

DOUDIZHU_DECK_PROFILE: Final = "standard_ex_160"
"""斗地主产品牌堆档位（spec §2.2；`curve` 写死的 `standard_108` 不是产品口径）。"""

ALL_AI_SEAT: Final = 0
"""全 AI 抽签席（spec §2.2 / §8.3）：它拿 `candidates[0]`，seat 1 / 2 按序拿 `ai_heroes`。"""


def _enabled_true_name_groups() -> dict[str, tuple[str, ...]]:
    """启用池的**真名分组**（真名 → 版本 id，顺序 = `enabled_hero_ids()` 的数据文件序）。

    与 `hero_catalog` / `deal_heroes` 同源（不另建第二份真名表）；顺序确定 ⇒ 抽签可复现。
    """
    groups: dict[str, list[str]] = {}
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        if hero is None:  # pragma: no cover - `enabled_hero_ids` 只从武将表里挑
            continue
        groups.setdefault(hero.true_name, []).append(hero_id)
    return {name: tuple(ids) for name, ids in groups.items()}


def _draw_true_names(
    items: tuple[str, ...], count: int, *, stream: RandomSource
) -> tuple[str, ...]:
    """从 `items` 里**无放回**抽 `count` 个不同真名（与 `deal_heroes` 同一拒绝采样抽法）。"""
    drawn: list[str] = []
    while len(drawn) < count:
        name = items[stream.randbelow(len(items))]
        if name not in drawn:
            drawn.append(name)
    return tuple(drawn)


def _draw_hero_version(
    *,
    groups: Mapping[str, tuple[str, ...]],
    banned: frozenset[str],
    true_name: str,
    stream: RandomSource,
) -> str:
    """一个真名 → 一个**启用且未禁**的版本（版本序 = 数据文件序，确定性）。"""
    versions = tuple(
        hero_id for hero_id in groups[true_name] if hero_id not in banned
    )
    return versions[stream.randbelow(len(versions))]


def doudizhu_draw(
    *, seed: int, my_hero: str | None = None, banned_heroes: Sequence[str] = ()
) -> dict[str, Any]:
    """斗地主的一次抽签：地主席位 + 5 个候选 + 2 个 AI 将（spec §1.5 / §3.2）。

    **唯一的抽签口**：候选拍与提交拍都调它，故"同种子同输入 ⇒ 同一份签"。随机只走本局
    种子的 `identity` / `hero` 两条子流（spec §3.4；`RandomSource` 唯一随机源口径）：

    - 地主席位 = `identity` 子流 `randbelow(3)`（均匀随机、不写死座位）；
    - 真名池 = 启用池里**至少一版未禁**的真名（禁将是版本粒度，同 `deal_heroes`）；
    - 5 候选 = 5 个不同真名、每名一个未禁版本；点将开时被点**版本**固定为第 1 候选、
      其余 4 个从真名池排除被点真名抽（**点将忽略禁将**，被点真名占 7 个名额里的 1 个）；
    - 2 个 AI 将 = 从 5 个候选真名**之外**抽 2 个不同真名（各一版），点将不影响 AI；
    - `5+1+1` 数量门：点将关 ⇒ 真名池 ≥ 7；点将开 ⇒ `|真名池 \\ {被点真名}| ≥ 6`；
      不够即 :data:`DOUDIZHU_FIVE_ONE_ONE`（fail-closed，不放宽禁将也不重复真名）。
    """
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise ValueError(f"种子必须是 [0, 2**64) 的整数：{seed!r}")
    for hero_id in banned_heroes:
        if hero_by_id(hero_id) is None:
            raise ValueError(f"武将表里不存在武将 {hero_id!r}")
    enabled = set(enabled_hero_ids())
    # 点将开时的被点版本 `(版本 id, 真名)`：有它 ⇒ 被点版本占第 1 候选与 7 个名额里的 1 个。
    picked: tuple[str, str] | None = None
    if my_hero is not None:
        hero = hero_by_id(my_hero)
        if hero is None or my_hero not in enabled:
            raise ValueError(
                f"点将的武将 {my_hero!r} 不在启用将池里（点将只能点启用版本；"
                "禁将照旧忽略，但未启用的版本不是这一局的池成员）"
            )
        picked = (my_hero, hero.true_name)
    picked_name = None if picked is None else picked[1]

    groups = _enabled_true_name_groups()
    banned = frozenset(banned_heroes)
    pool = tuple(
        name
        for name, versions in groups.items()
        if any(version not in banned for version in versions)
    )
    others = tuple(name for name in pool if name != picked_name)
    needed = (
        DOUDIZHU_CANDIDATE_COUNT + DOUDIZHU_AI_COUNT - 1
        if picked is not None
        else DOUDIZHU_CANDIDATE_COUNT + DOUDIZHU_AI_COUNT
    )
    available = len(others) if picked is not None else len(pool)
    if available < needed:
        raise ValueError(
            f"真名{DOUDIZHU_FIVE_ONE_ONE}：本局需要 "
            f"{DOUDIZHU_CANDIDATE_COUNT} 个候选真名 + {DOUDIZHU_AI_COUNT} 个 AI 真名"
            f"{'（被点的真名另占 1 个名额）' if picked is not None else ''}，"
            f"当前只够 {available} 个可用真名（池 = 启用将池 − 禁将；点数 "
            f"{'开' if picked is not None else '关'}）"
        )

    landlord = RandomSource(seed).substream("identity").randbelow(DOUDIZHU_PLAYER_COUNT)
    hero_stream = RandomSource(seed).substream("hero")

    candidates: list[str] = []
    candidate_names: list[str] = []
    if picked is not None:
        candidates.append(picked[0])
        candidate_names.append(picked[1])
        for true_name in _draw_true_names(
            others, DOUDIZHU_CANDIDATE_COUNT - 1, stream=hero_stream
        ):
            candidates.append(
                _draw_hero_version(
                    groups=groups,
                    banned=banned,
                    true_name=true_name,
                    stream=hero_stream,
                )
            )
            candidate_names.append(true_name)
    else:
        for true_name in _draw_true_names(
            pool, DOUDIZHU_CANDIDATE_COUNT, stream=hero_stream
        ):
            candidates.append(
                _draw_hero_version(
                    groups=groups,
                    banned=banned,
                    true_name=true_name,
                    stream=hero_stream,
                )
            )
            candidate_names.append(true_name)

    taken = set(candidate_names)
    remaining = tuple(name for name in pool if name not in taken)
    ai_heroes = [
        _draw_hero_version(
            groups=groups, banned=banned, true_name=true_name, stream=hero_stream
        )
        for true_name in _draw_true_names(
            remaining, DOUDIZHU_AI_COUNT, stream=hero_stream
        )
    ]
    identities = tuple(
        Identity.ENEMY if seat == landlord else Identity.ALLY
        for seat in range(DOUDIZHU_PLAYER_COUNT)
    )
    return {
        "seed": seed,
        "landlord_seat": landlord,
        "identities": tuple(identity.value for identity in identities),
        "candidates": tuple(candidates),
        "ai_heroes": tuple(ai_heroes),
    }


def doudizhu_rule_config(
    *, draw: Mapping[str, Any], chosen_hero: str, human_seat: int
) -> RuleConfig:
    """一次斗地主抽签 + 选中的版本 → `RuleConfig`（spec §2.1–2.2 的形状）。

    - `seats`：玩家席 = `chosen_hero`，两个 AI 席按座位升序拿 `ai_heroes`；地主席位
      `hp_max_bonus=1` 且初始 `hp = 武将体力 + 1`（其余座位 = 武将数据原值）；
    - `identities` = **抽签结果里的那一串**（`draw["identities"]`：一个 `ENEMY` 地主 +
      两个 `ALLY` 农民，不在这里重推一遍——单一真源，不会与抽签漂移）；`principal` =
      最低座号友（占位；斗地主求解器不读它，Q20）；
    - `first_seat` = `draw["landlord_seat"]`（spec §1.1）；`victory = ROUT`；
      `variant = "doudizhu"`；
    - `grants`：地主席位两条 `kind="global"` 的模式规则技能（飞扬 / 跋扈，票 07）。
    """
    landlord = int(draw["landlord_seat"])
    identities = tuple(Identity(value) for value in draw["identities"])
    heroes = [""] * DOUDIZHU_PLAYER_COUNT
    heroes[human_seat] = chosen_hero
    ai_seats = [seat for seat in range(DOUDIZHU_PLAYER_COUNT) if seat != human_seat]
    for seat, hero_id in zip(ai_seats, draw["ai_heroes"]):
        heroes[seat] = hero_id

    seats: list[PveSeat] = []
    for seat, hero_id in enumerate(heroes):
        hero = hero_by_id(hero_id)
        if hero is None:  # pragma: no cover - 候选 / AI 将都从启用池里抽
            raise ValueError(f"武将表里不存在武将 {hero_id!r}")
        bonus = 1 if seat == landlord else 0
        base_hp = hero.hp_max if hero.hp is None else hero.hp
        seats.append(
            PveSeat(
                hero=hero.id,
                name=hero.name,
                hp=base_hp + bonus,
                hp_max=hero.hp_max,
                hp_max_bonus=bonus,
                kingdom=hero.kingdom,
                gender=hero.gender,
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
                seat for seat, side in enumerate(identities) if side is Identity.ALLY
            ),
            victory=PveVictory(kind=PveVictoryKind.ROUT),
            seats=tuple(seats),
            grants=tuple(
                SkillGrant(seat=landlord, kind="global", id=skill_id)
                for skill_id in DOUDIZHU_MODE_SKILLS
            ),
        ),
    )


def doudizhu_all_ai_config(seed: int) -> RuleConfig:
    """全 AI 自弈 / 考卷 / 观战的共享建局入口（spec §2.2 / §8.3 抽签席约定）。

    `ALL_AI_SEAT`（seat 0）拿 `candidates[0]`，seat 1 / 2 按座位升序拿 `ai_heroes` ——
    等价于「人类席固定坐 0、固定选第 1 个候选」的产品口径。随机只走 `doudizhu_draw`
    的 `identity` / `hero` 子流；不点将、不禁将（产品默认将池）。
    """
    draw = doudizhu_draw(seed=seed)
    return doudizhu_rule_config(
        draw=draw, chosen_hero=draw["candidates"][0], human_seat=ALL_AI_SEAT
    )

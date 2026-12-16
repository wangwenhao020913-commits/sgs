"""斗地主 profile（ai-qeval 票 03 / spec §2.2 / §2.9）。

`ai_eval` 的 **mode-aware 最小底座**：把斗地主的发牌 / 建局、两侧标签、版本加载收在一处，
供 Q 读数（`:mod:`ai_eval.qreadout`）、Q 考卷（票 06）与金标（票 05）共用：

- **发牌 / 建局**：走票 02 的共享纯函数 :mod:`sgs_doudizhu`（产品口径：`identity` / `hero`
  子流、5 候选 + 2 AI 将、地主 +1 体力、飞扬 / 跋扈、`first_seat = 地主`）——**不复制第二份**
  发牌；全 AI 抽签席 = `sgs_doudizhu.ALL_AI_SEAT`（seat 0 拿 `candidates[0]`，spec §2.2 /
  §8.3）。牌堆档位 = `standard_ex_160`（产品默认，不沿用 `curve` 的 `standard_108`）。
- **两侧标签**：斗地主只有「友 / 敌」两侧（`:data:`SIDES`）；座位的一侧直接取
  ``PveConfig.identities`` 的原值（`ally` / `enemy`，不重推）。终局标签 ``y = 每个座位在
  不在胜方`` 读 ``GameResult.seats[seat].won``（`:func:`seat_won`）。
- **版本加载**：复用 :func:`ai_eval.versions.load_version`（冻结副本 + 版本局部权重表）；
  :class:`VersionParticipants` 把同一版本的启发式按 `ai:<seat>` 子流铺到 3 个座位。

**不改身份局路径**：`quick` / `promote` / `seal` 的常量与跑法在 :mod:`ai_eval.run` 里一行
不动；本模块只新增斗地主这一侧。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sgs.data import Identity, Mode, RuleConfig
from sgs.engine import ai_stream
from sgs_batch import GameResult, GameSpec
from sgs_doudizhu import (
    ALL_AI_SEAT,
    DOUDIZHU_DECK_PROFILE,
    DOUDIZHU_PLAYER_COUNT,
    doudizhu_all_ai_config,
)

from .errors import AiEvalSpecError
from .versions import LoadedVersion, load_version

__all__ = [
    "DECK_PROFILE",
    "DoudizhuDeal",
    "FOCUS_SEAT",
    "MODE",
    "PLAYERS",
    "PROFILE",
    "SIDES",
    "VersionParticipants",
    "doudizhu_deal",
    "doudizhu_spec",
    "seat_side",
    "seat_won",
]

PROFILE = "doudizhu"
"""profile 名（结果 JSON 的 `profile` 字段）。"""

MODE = Mode.PVE
"""斗地主跑在 PvE 模式上（`PveConfig.variant == "doudizhu"`；spec §2.2）。"""

PLAYERS = DOUDIZHU_PLAYER_COUNT
"""3 人：2 友 + 1 敌。"""

DECK_PROFILE = DOUDIZHU_DECK_PROFILE
"""产品牌堆档位 `standard_ex_160`（不是 `curve` 写死的 `standard_108`）。"""

SIDES: tuple[str, ...] = ("ally", "enemy")
"""两侧标签（友 / 敌）：`PveConfig.identities` 的取值闭集，顺序固定。"""

FOCUS_SEAT = ALL_AI_SEAT
"""全 AI 抽签席（= seat 0）：拿 `candidates[0]`，seat 1 / 2 按序拿 `ai_heroes`。"""


@dataclass(frozen=True)
class DoudizhuDeal:
    """一副斗地主牌的**产品口径**建局事实（发牌结果 + 两侧标签）。"""

    seed: int
    rule_config: RuleConfig
    sides: tuple[str, ...]
    """逐座位的两侧标签（`ally` / `enemy`），直接取 `PveConfig.identities` 的原值。"""
    landlord_seat: int
    """地主席位（唯一 `enemy` 的座位；`first_seat` 也是它）。"""

    def to_dict(self) -> dict[str, object]:
        """可 JSON 直写的一副牌事实（不含 `rule_config` 全量——它在 `exam` 摘要里）。"""
        return {
            "seed": self.seed,
            "landlord_seat": self.landlord_seat,
            "sides": list(self.sides),
        }


def doudizhu_deal(seed: int) -> DoudizhuDeal:
    """`seed` 的产品口径发牌 / 建局（唯一入口 = `sgs_doudizhu.doudizhu_all_ai_config`）。

    返回的 `RuleConfig` 是 `Mode.PVE` + `variant="doudizhu"` 的整份 header（含座位表、
    地主席位的 +1 体力、飞扬 / 跋扈两条 `kind="global"` 授予）；两侧标签不重推，直接读
    `PveConfig.identities`。形状不对（不是斗地主 / 不是 1 敌 2 友）⇒ `AiEvalSpecError`
    （fail-closed，不猜）。
    """
    config = doudizhu_all_ai_config(seed)
    pve = config.pve
    if pve is None or pve.variant != "doudizhu":
        raise AiEvalSpecError(
            f"seed={seed} 的产品发牌不是斗地主变体（pve={pve!r}）；"
            "共享发牌器的口径变了，先查 sgs_doudizhu"
        )
    sides = tuple(identity.value for identity in pve.identities)
    if len(sides) != PLAYERS or sides.count("enemy") != 1 or sides.count("ally") != PLAYERS - 1:
        raise AiEvalSpecError(
            f"seed={seed} 的斗地主两侧形状不对（应为 2 友 + 1 敌）：{sides}"
        )
    return DoudizhuDeal(
        seed=seed,
        rule_config=config,
        sides=sides,
        landlord_seat=sides.index("enemy"),
    )


def doudizhu_spec(seed: int) -> GameSpec:
    """`seed` → `sgs_batch.GameSpec`（`Mode.PVE` / 3 人 / 产品发牌 / `hero_pool=None`）。

    `hero_pool=None` 是 spec §2.3 的采集口径：谁坐哪个座位已经由 `rule_config.pve.seats`
    的座位表定死（`sgs_batch` 不替调用方编 PvE 阵型；`hero_pool` 非 `None` 会与座位表互斥）。
    全部座位默认用启发式（`seat_policies=None` ⇒ `sgs_batch` 铺 `heuristic`）。
    """
    deal = doudizhu_deal(seed)
    return GameSpec(
        seed=seed,
        mode=MODE,
        players=PLAYERS,
        rule_config=deal.rule_config,
        deck_profile=DECK_PROFILE,
        hero_pool=None,
    )


def seat_side(rule_config: RuleConfig, seat: int) -> str:
    """座位的**两侧标签**（`ally` / `enemy`）：读 `PveConfig.identities[seat]` 的原值。"""
    pve = rule_config.pve
    if pve is None:
        raise AiEvalSpecError("不是 PvE 配置：没有两侧阵营（identities）")
    if isinstance(seat, bool) or not isinstance(seat, int) or not 0 <= seat < len(pve.identities):
        raise AiEvalSpecError(f"座位越界：seat={seat!r}（玩家数 {len(pve.identities)}）")
    return pve.identities[seat].value


def seat_won(result: GameResult, seat: int) -> bool | None:
    """该座位所在的一方是否最终胜出（Q 的终局标签 `y`）；未终局 / 出错 ⇒ `None`。

    读 `GameResult.seats[seat].won`（与 `outcome.winners` 同源，见 `sgs_batch._seats`），
    不重算胜负；未打完 / 报错的局返回 `None`（**未测 ≠ 输**）。
    """
    if not result.finished or result.outcome is None or not result.seats:
        return None
    if isinstance(seat, bool) or not isinstance(seat, int) or not 0 <= seat < len(result.seats):
        raise AiEvalSpecError(f"座位越界：seat={seat!r}（本局座位数 {len(result.seats)}）")
    return bool(result.seats[seat].won)


@dataclass(frozen=True)
class VersionParticipants:
    """一个版本铺满全桌的 `participants_factory`（`ai:<seat>` 子流；与身份局同口径）。

    字段全是字符串 ⇒ 可 pickle（`sgs_batch` 的 `workers > 1` 用 `fork` 继承父进程缓存）。
    版本只经 :func:`load_version` 的冻结副本加载（不读主树）；每个座位拿同一个版本。
    """

    ref: str
    repo_root: str
    versions_dir: str

    def loaded(self) -> LoadedVersion:
        """加载（带进程内缓存）并返回版本句柄。"""
        return load_version(
            self.ref,
            repo_root=Path(self.repo_root),
            versions_dir=Path(self.versions_dir),
        )

    def __call__(self, spec: GameSpec) -> list[Any]:
        version = self.loaded()
        return [
            version.player_class(ai_stream(spec.seed, seat))
            for seat in range(spec.players)
        ]

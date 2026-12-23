"""判决批派生与 1:1:2:1 配比（票 13；spec §2.7 / §2.4 / §5.6）。

**判决批在调参时不存在**：种子由 candidate **commit**（解析后的完整 sha 文本）经 LCG 派生，
提交一改批次即换；同一轮所有参战版本跑同一批（spec §2.4 A）。

§2.7 给了两件事：**抽号规则**（LCG + 下界 + 间距 + 排序摘要）与一句"再按座位 0 的身份凑成
1:1:2:1"。抽号部分逐字照写：

1. ``digest = sha256(commit)``，``state = int.from_bytes(digest[:16], "big")``；
2. 循环 ``state = (state * 6364136223846793005 + 1442695040888963407) mod 2**64``；
3. 丢弃 ``state < 97``、与已选种子相差 ``< 97``、以及落进**实机带** 7001–7099 的候选
   （§5.6：概率 ~0 也要重派生）；
4. 排序后记 sha256（``"<seed>\\n"`` 连接，UTF-8）写进结果 JSON 的 ``seed_batch.sha256``。

**配比的兑现方式是本实现的显式裁定**（§2.7 只给"凑成 1:1:2:1"一句，没给凑法）：抽号时按
座位 0 的身份**定额**——该身份额度已满的候选直接丢弃，继续抽，直到四格填满。这样"批大小"
与"配比"同时成立；额度用**最大余数法**（平票按主-忠-反-内）——768 副 ⇒ 154 / 154 / 307 /
153，与 spec §10 的例子逐值一致。身份本身离线算（``RandomSource(seed).substream("identity")``
洗一次 ``roster_for(5)``，取座位 0），与引擎发身份同一份规则。

封印批（``seal``）不是 commit 派生：名字（如 ``sealed-1``）写死、**1024 副写死**（CLI 不暴露
副数），派生用同一个 LCG，输入换成 ``"sealed:<name>"``。"用一次退役"是人工纪律，工具只如实
记下名字。

**Q 尺子命名批**（ai-qeval 票 02 / spec §2.3）：`qeval-train-1`（500）、`qeval-dev-1`（128）、
`qeval-gold-1`（25）、`qeval-sealed-1`（768）、`qeval-sealed-2`（768，票 06 换卷）同样按名字派生、
副数写死、可复现（输入换成
``"named:<name>"``），派生时**主动跳过** `docs/agents/ai-versions.md` §3 已登记的全部种子带。
它们是斗地主 3 人批，没有身份配比（:class:`NamedBatch` 不含 ``allocation``）。

**V 读数独立验证批**（ai-value 票 02 / spec §2.4）：`vval-1`（256）走同一套命名批派生
（输入仍是 ``"named:<name>"``），单独登记在 :data:`VEVAL_BATCHES`，不与 Q 五批混用；
未知名字 fail-closed。

**教师训练专用命名批**（ai-v18-pilot2 票 02 / spec §4.1；ai-v18-v-teacher 票 03 / spec §4.1）：
`ddz-teacher-pilot-2`（600）与 `ddz-teacher-pilot-3`（600）仍走同一套命名批派生（输入
``"named:<name>"``、下界 97、批内间距 ≥ 97、跳过 :data:`REGISTERED_SEED_BANDS` 全部已登记带、
无身份配额、排序后 sha256），单独登记在 :data:`TEACHER_BATCHES`——**不并入**
:data:`QEVAL_BATCHES` / :data:`VEVAL_BATCHES` / 判决批清单（Q 尺子的批次清单保持独立）；
未知名字 fail-closed。摘要金值 `db4e3298…` / `3e96e9ba…` 钉在
``tests/test_doudizhu_shared.py``，与 Q 五批 / `vval-1` / 全部已登记种子带互斥。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass

from sgs.data import roster_for
from sgs.engine import RandomSource

from .errors import AiEvalSpecError

__all__ = [
    "IDENTITY_ORDER",
    "LCG_INCREMENT",
    "LCG_MULTIPLIER",
    "LIVE_SEED_RANGE",
    "MIN_GAP",
    "MIN_SEED",
    "NamedBatch",
    "QEVAL_BATCHES",
    "REGISTERED_SEED_BANDS",
    "SeedBatch",
    "TEACHER_BATCHES",
    "VEVAL_BATCHES",
    "derive_batch",
    "derive_qeval_batch",
    "derive_sealed_batch",
    "derive_teacher_batch",
    "derive_veval_batch",
    "identity_quota",
    "is_registered_band_seed",
    "is_reserved_seed",
    "seat_zero_identity",
]

DEFAULT_PLAYERS = 5
"""赛制固定 5 人身份局（spec §2.5）：2 人局测不到记牌 / 身份推断，不进判决批。"""

MIN_SEED = 97
"""候选种子的下界（§2.7：``state < 97`` 丢弃）。"""

MIN_GAP = 97
"""同一批内任意两个种子的最小间距（§2.7）。"""

LCG_MULTIPLIER = 6364136223846793005
LCG_INCREMENT = 1442695040888963407
MODULUS = 1 << 64

LIVE_SEED_RANGE = range(7001, 7100)
"""实机带：``7001–7099``（spec §5.2 / §5.6）；右开区间的写法让边界不必再写 ``+1``。"""

REGISTERED_SEED_BANDS: dict[str, range] = {
    "趋势带 104..231": range(104, 232),
    "趋势带 1000..1511": range(1000, 1512),
    "趋势带 2000..2319": range(2000, 2320),
    "趋势带 3000..3211": range(3000, 3212),
    "趋势带 4000..4127": range(4000, 4128),
    "趋势带 5000..5127": range(5000, 5128),
    "实机带 7001..7099": LIVE_SEED_RANGE,
    "PvE 基准种子 6101..6106": range(6101, 6107),
    "PvE 批测带 9000..9031": range(9000, 9032),
    "斗地主批测带 9100..9131": range(9100, 9132),
}
"""已登记的种子带（`docs/agents/ai-versions.md` §3 的镜像）。

Q 尺子命名批派生时**主动跳过**它们（ai-qeval 票 02 / spec §2.3）；断言在
`tests/test_doudizhu_shared.py`。这条镜像与台账同步由那条测试核（与既有
`test_doudizhu.py` / `test_all_ai_games.py` 的硬编码区间逐条对齐）。
"""

QEVAL_BATCHES: dict[str, int] = {
    "qeval-train-1": 500,
    "qeval-dev-1": 128,
    "qeval-gold-1": 25,
    "qeval-sealed-1": 768,
    "qeval-sealed-2": 768,
}
"""Q 尺子命名批：名字 → 副数（spec §2.3 / §8.1；副数写死，CLI 不暴露；sealed-2 是票 06 换卷）。"""

VEVAL_BATCHES: dict[str, int] = {
    "vval-1": 256,
}
"""V 读数独立验证批（ai-value 票 02 / spec §2.4）：名字 → 副数（写死，CLI 不暴露）。"""

TEACHER_BATCHES: dict[str, int] = {
    "ddz-teacher-pilot-2": 600,
    "ddz-teacher-pilot-3": 600,
}
"""教师训练专用命名批（ai-v18-pilot2 票 02 / ai-v18-v-teacher 票 03）：名字 → 副数（写死）。

**单独闭集**：不并入 :data:`QEVAL_BATCHES` / :data:`VEVAL_BATCHES` / 判决批清单；
`ddz-teacher-pilot-2` 只供 `ai-v18-pilot2` 一轮的参照扫描与零续播选点（600 → 384 个一副一点
名额，216 副余量）；`ddz-teacher-pilot-3` 只供 `ai-v18-v-teacher` 票 03 的 192 点配对试点
（600 → 192 个一副一点名额，408 副余量）。两个批互不借用点 / 缓存 / 标签。
"""

_QUOTA_ROSTER = roster_for(DEFAULT_PLAYERS)
"""5 人身份配比的**唯一真源**（``sgs.data.identities.roster_for``）：本模块不重抄 1:1:2:1。"""

IDENTITY_ORDER: tuple[str, ...] = tuple(
    dict.fromkeys(identity.value for identity in _QUOTA_ROSTER)
)
"""配比与 JSON 里身份键的**固定次序**：主-忠-反-内（最大余数的平票也按它裁）。"""

_IDENTITY_WEIGHTS: dict[str, int] = {
    identity.value: _QUOTA_ROSTER.count(identity) for identity in _QUOTA_ROSTER
}


@dataclass(frozen=True)
class SeedBatch:
    """一批判决种子 + 配比 + 摘要：结果 JSON ``seed_batch`` 的全部事实。"""

    kind: str
    deals: int
    seeds: tuple[int, ...]
    allocation: dict[str, int]
    sha256: str
    batch: str | None = None
    """封印批的名字（``sealed-1``）；commit 派生的批为 ``None``。"""

    def to_dict(self) -> dict[str, object]:
        """§2.8 的 ``seed_batch`` 对象；封印批多一个 ``batch`` 键（spec 未定其形状）。"""
        payload: dict[str, object] = {
            "kind": self.kind,
            "deals": self.deals,
            "sha256": self.sha256,
            "identity_allocation": dict(self.allocation),
        }
        if self.batch is not None:
            payload["batch"] = self.batch
        return payload


@dataclass(frozen=True)
class NamedBatch:
    """Q 尺子命名批（ai-qeval 票 02 / spec §2.3）：名字、副数、种子、摘要。

    斗地主 3 人批**没有**身份配比（四身份配额只属于 5 人身份局），故不带 ``allocation``。
    """

    name: str
    deals: int
    seeds: tuple[int, ...]
    sha256: str

    def to_dict(self) -> dict[str, object]:
        """批本身的登记面（种类 / 名字 / 副数 / 摘要；逐种子不进报告）。"""
        return {
            "kind": "named",
            "name": self.name,
            "deals": self.deals,
            "sha256": self.sha256,
        }


def _check_deals(deals: int) -> None:
    if isinstance(deals, bool) or not isinstance(deals, int):
        raise AiEvalSpecError(f"deals 必须是整数，得到 {type(deals).__name__}：{deals!r}")
    if deals <= 0:
        raise AiEvalSpecError(f"deals 必须是正整数，得到 {deals}")


def is_reserved_seed(seed: int) -> bool:
    """该种子是否落进**实机带** 7001–7099（spec §5.6：派生的判决种子不得进这个带）。"""
    return seed in LIVE_SEED_RANGE


def identity_quota(deals: int, *, players: int = DEFAULT_PLAYERS) -> dict[str, int]:
    """按 1:1:2:1 把 ``deals`` 分给四个身份（**最大余数法**，平票按 :data:`IDENTITY_ORDER`）。

    768 副 ⇒ ``{lord: 154, loyalist: 154, rebel: 307, renegade: 153}``，与 spec §10 的例子
    逐值相同；128 副 ⇒ 26 / 26 / 51 / 25。总和恒等于 ``deals``。
    """
    _check_deals(deals)
    if players != DEFAULT_PLAYERS:
        raise AiEvalSpecError(
            f"判决批口径固定 {DEFAULT_PLAYERS} 人身份局，得到 players={players}（spec §2.5）"
        )
    total = len(_QUOTA_ROSTER)
    base = {identity: deals * weight // total for identity, weight in _IDENTITY_WEIGHTS.items()}
    remainder = deals - sum(base.values())
    ranked = sorted(
        IDENTITY_ORDER,
        key=lambda identity: (
            -(deals * _IDENTITY_WEIGHTS[identity] % total),
            IDENTITY_ORDER.index(identity),
        ),
    )
    for identity in ranked[:remainder]:
        base[identity] += 1
    return {identity: base[identity] for identity in IDENTITY_ORDER}


def seat_zero_identity(seed: int, *, players: int = DEFAULT_PLAYERS) -> str:
    """座位 0 的身份（离线算，不跑对局）——与引擎发身份**同一份规则**。

    引擎（``sgs.engine.game._deal_identities``）取配比多重集、用 ``identity`` 子流洗一次、
    下标 i 发给座位 i；这里只取洗完之后的下标 0。``tests/test_ai_eval.py`` 有一条断言拿
    真实 ``Engine.new_game`` 逐种子对照，规则若改它会红。
    """
    roster = list(roster_for(players))
    RandomSource(seed).substream("identity").shuffle(roster)
    return roster[0].value


def _seed_digest(seeds: Iterable[int]) -> str:
    """排序后的种子批摘要（spec §2.7）：每行一个十进制种子、末行也有换行、UTF-8。"""
    text = "".join(f"{seed}\n" for seed in sorted(seeds))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _draw(seed_material: str, deals: int) -> tuple[int, ...]:
    """LCG 抽种：间距、下界、实机带、1:1:2:1 额度全过才收下。"""
    state = int.from_bytes(hashlib.sha256(seed_material.encode("utf-8")).digest()[:16], "big")
    quota = identity_quota(deals)
    filled = {identity: 0 for identity in quota}
    selected: list[int] = []
    while len(selected) < deals:
        state = (state * LCG_MULTIPLIER + LCG_INCREMENT) % MODULUS
        if state < MIN_SEED:
            continue
        if any(abs(state - chosen) < MIN_GAP for chosen in selected):
            continue
        if is_reserved_seed(state):
            continue
        identity = seat_zero_identity(state)
        if filled[identity] >= quota[identity]:
            continue
        selected.append(state)
        filled[identity] += 1
    return tuple(sorted(selected))


def derive_batch(commit: str, deals: int) -> SeedBatch:
    """从 candidate commit 派生判决批（spec §2.7）；同一 commit 恒得同一批。"""
    _check_deals(deals)
    if not isinstance(commit, str) or not commit:
        raise AiEvalSpecError(f"commit 必须是非空字符串，得到 {commit!r}")
    seeds = _draw(commit, deals)
    return SeedBatch(
        kind="commit_derived",
        deals=deals,
        seeds=seeds,
        allocation=identity_quota(deals),
        sha256=_seed_digest(seeds),
    )


def derive_sealed_batch(name: str, deals: int) -> SeedBatch:
    """封印批（spec §2.4 B / §2.9）：名字写死、只出聚合、用一次退役。

    与 commit 派生共用同一套 LCG / 间距 / 配比纪律，只是输入从 commit 换成
    ``"sealed:<name>"``——同一名字永远得到同一批，便于"事后复核当时封印的是什么"。
    """
    _check_deals(deals)
    if not isinstance(name, str) or not name.strip():
        raise AiEvalSpecError(f"封印批需要非空名字（如 sealed-1），得到 {name!r}")
    seeds = _draw(f"sealed:{name.strip()}", deals)
    return SeedBatch(
        kind="sealed",
        deals=deals,
        seeds=seeds,
        allocation=identity_quota(deals),
        sha256=_seed_digest(seeds),
        batch=name.strip(),
    )


def is_registered_band_seed(seed: int) -> bool:
    """该种子是否落进**任一已登记种子带**（:data:`REGISTERED_SEED_BANDS`）。"""
    return any(seed in band for band in REGISTERED_SEED_BANDS.values())


def _draw_named(name: str, deals: int) -> tuple[int, ...]:
    """命名批的 LCG 抽种：下界 / 批内间距 / 已登记种子带全过才收下（无身份配额）。"""
    state = int.from_bytes(
        hashlib.sha256(f"named:{name}".encode("utf-8")).digest()[:16], "big"
    )
    selected: list[int] = []
    while len(selected) < deals:
        state = (state * LCG_MULTIPLIER + LCG_INCREMENT) % MODULUS
        if state < MIN_SEED:
            continue
        if any(abs(state - chosen) < MIN_GAP for chosen in selected):
            continue
        if is_registered_band_seed(state):
            continue
        selected.append(state)
    return tuple(sorted(selected))


def derive_qeval_batch(name: str) -> NamedBatch:
    """Q 尺子命名批（ai-qeval 票 02 / spec §2.3）：名字派生、副数写死、可复现。

    ``name`` 必须是 :data:`QEVAL_BATCHES` 里登记的名字（未知名字 fail-closed，不按
    "随便给个名字"派生）；同一名字恒得同一批。种子 = sha256(``"named:<name>"``) 经
    §2.7 的同一套 LCG 抽出，跳过已登记种子带（含实机 / 趋势 / PvE / 斗地主批测带），
    所以这批不会与既有判决批口径混用。
    """
    if not isinstance(name, str) or name not in QEVAL_BATCHES:
        known = "、".join(QEVAL_BATCHES)
        raise AiEvalSpecError(
            f"未知的 Q 尺子命名批：{name!r}（已登记：{known}；"
            "新名字要先写进 QEVAL_BATCHES 与 docs/agents/ai-qeval.md）"
        )
    deals = QEVAL_BATCHES[name]
    _check_deals(deals)
    seeds = _draw_named(name, deals)
    return NamedBatch(name=name, deals=deals, seeds=seeds, sha256=_seed_digest(seeds))


def derive_veval_batch(name: str) -> NamedBatch:
    """V 读数独立验证批（ai-value 票 02 / spec §2.4）：名字派生、副数写死、可复现。

    ``name`` 必须是 :data:`VEVAL_BATCHES` 里登记的名字（未知名字 fail-closed，不按
    "随便给个名字"派生）；同一名字恒得同一批。种子 = sha256(``"named:<name>"``) 经
    §2.7 的同一套 LCG 抽出（下界 97、批内间距 ≥ 97），跳过 :data:`REGISTERED_SEED_BANDS`
    全部已登记带；与 Q 五批及全部已登记带互不交（断言在 ``tests/test_doudizhu_shared.py``）。
    """
    if not isinstance(name, str) or name not in VEVAL_BATCHES:
        known = "、".join(VEVAL_BATCHES)
        raise AiEvalSpecError(
            f"未知的 V 验证批：{name!r}（已登记：{known}；"
            "新名字要先写进 VEVAL_BATCHES 与 docs/agents/ai-value.md）"
        )
    deals = VEVAL_BATCHES[name]
    _check_deals(deals)
    seeds = _draw_named(name, deals)
    return NamedBatch(name=name, deals=deals, seeds=seeds, sha256=_seed_digest(seeds))


def derive_teacher_batch(name: str) -> NamedBatch:
    """教师训练专用命名批（ai-v18-pilot2 票 02 / spec §4.1）：名字派生、副数写死、可复现。

    ``name`` 必须是 :data:`TEACHER_BATCHES` 里登记的名字（未知名字 fail-closed，不按
    "随便给个名字"派生）；同一名字恒得同一批。种子 = sha256(``"named:<name>"``) 经 §2.7 的
    同一套 LCG 抽出（下界 97、批内间距 ≥ 97、跳过 :data:`REGISTERED_SEED_BANDS` 全部已登记
    带、无身份配额、排序后 sha256）；与 Q 五批 / `vval-1` / 全部已登记带互不交（断言在
    ``tests/test_doudizhu_shared.py``）。
    """
    if not isinstance(name, str) or name not in TEACHER_BATCHES:
        known = "、".join(TEACHER_BATCHES)
        raise AiEvalSpecError(
            f"未知的教师训练批：{name!r}（已登记：{known}；"
            "新名字要先写进 TEACHER_BATCHES 与 docs/agents/ai-qeval.md）"
        )
    deals = TEACHER_BATCHES[name]
    _check_deals(deals)
    seeds = _draw_named(name, deals)
    return NamedBatch(name=name, deals=deals, seeds=seeds, sha256=_seed_digest(seeds))

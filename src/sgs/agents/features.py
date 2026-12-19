"""三族特征提取（`ai-view` 票 08a；spec §2.7 / §2.12 的"引擎算好的公开后果"）。

**特征表长什么样**（键的语法与分块见 :mod:`sgs.agents.weights`）：

- **B 族（局面轴）**：每一项与既有的 ``Score.add`` 项同名。**值来自既有实现**——本模块
  调**同一个打分器**（``heuristic._SCORERS`` 的派发表，与 ``respond`` 同一条路）、读它
  ``Score.tracing()`` 交出的分项。距离 / 斩杀线 / P(闪) / 记牌这些量**一项都不在这里重算**
  （train/serve skew 是这一路线的头号风险，spec §6）：复算就是第二份真源，必然漂。
  这也解释了 B 族的锚为什么是 1.0（``weights.B_ANCHOR``）：既有系数已经烘在项值里。
- **A 族（事件轴）**：``(技能, 触发点, 序)``（效果编号）+ 公开载荷类别 + 关系类 → **计数**。
  只从 ``PlayerView.public_history`` 的**带起因的**公开事实派生（``cause is None`` 的是
  引擎级事件：摸牌 / 回合切换 / 玩家自己的动作，归 C 族）。**没有既有对应**，是新键。
- **C 族（交互）**：公开事实类 × 关系类 → **计数**。机械展开、**不人工挑选交互项**——挑选
  就是在手写语义。

**A / C 是"局面项"，B 是"候选项"**：A / C 只读 ``query.view``，同一询问的**全部候选**上
逐键相同 ⇒ 加进总分只是给每个候选加同一个常数，**不改变 argmax**。故候选打分的口径是
:func:`candidate_score`（= B 族，逐 float 等于今天的 ``Score``），局面读数是
:func:`position_score`；08a 把它们分开（票面 parity 就是"候选那一半逐 float 相等"），
08b 接下沉到哪个总式是那一票的裁定。

**只读可见面**：本模块只碰 :class:`~sgs.state.PlayerView` 与询问自带的面。不 import
``sgs.engine`` / ``sgs.skills``，不读 ``GameState``。需要启发式的那三样（打分器派发表 /
``Score`` / ``_identity_relation``）走**函数内**的延迟 import：08b 起 ``heuristic →
features`` 是单向依赖，顶层 import 会成环；这条由
``tests/test_source_discipline.py`` 的第十节机械钉住。

**确定性**：纯函数，无 IO、无随机源、无时钟；映射一律按**首次出现序**（不用无序容器），
故同输入同输出、跨 ``PYTHONHASHSEED`` 逐字节一致。

**局面桶**（`ai-train` 票 06）：:func:`bucket` 只把询问级的两条公开量（存活数 / 是否
出牌阶段）编码成 token（``a1p0``），供样本 v3 的键展开与 08a 的读路径共用；它不改任何
既有打分，也不读 ``GameState``。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from sgs.data import Identity, Mode
from sgs.state import Action, PlayerView, PublicEvent, Query

from . import weights

__all__ = [
    "BUCKET_ALIVE",
    "BUCKET_ALIVE_BOUNDS",
    "BUCKET_ALIVE_TOKENS",
    "BUCKET_PHASE",
    "BUCKET_PHASE_TOKENS",
    "BUCKET_VERSION",
    "DEFAULT_BUCKET_SET",
    "DOUDIZHU_VARIANT",
    "FeatureFrame",
    "a_family",
    "b_family",
    "bucket",
    "bucket_dimensions",
    "c_family",
    "candidate_score",
    "correction_identity",
    "doudizhu_correction",
    "doudizhu_features",
    "enabled_correction_groups",
    "extract",
    "frame",
    "linear",
    "position_score",
    "relation_class",
    "validate_bucket_token",
]


# ---------------------------------------------------------------------------
# 关系类：恒定 5 值（闭集住 weights.RELATION_CLASSES）
# ---------------------------------------------------------------------------


def relation_class(view: PlayerView, seat: int) -> str:
    """``seat`` 相对**观察者**的关系类（5 值闭集：``self`` / ``lord`` / ``known_ally`` /
    ``known_enemy`` / ``unknown``）。

    判据**不另算一份**：

    - 自己 ⇒ ``self``（座位号，不是身份）；
    - 主公 ⇒ ``lord``（``PlayerPublic.identity`` 是公开的：主公恒亮明）。**主公优先于敌友**：
      对主忠方它是规则级 veto、对反贼它是首要目标，都不是"普通敌人"的价；
    - 未亮明 ⇒ ``unknown``（看不见就是未知，不拿后验装作"已明"）；
    - 已亮明 ⇒ 问 ``heuristic._identity_relation``（**打分路径用的同一个函数**）：
      ``(P敌, P友)`` 精确到 1 ⇒ ``known_enemy`` / ``known_ally``；否则（内奸行的连续 H
      在 0 与 1 之间、或中立席位）⇒ ``unknown``——5 值闭集里没有"已明但中立"的半格，
      加第六档会动摇 A / C 两族的键空间，而"中立"的价本来就该由权重学、不该由分类器拍。

    座位越界 / 人数对不上时**不猜**：``_identity_relation`` 对越界座位返回 ``(0, 0)``，
    本函数因此落 ``unknown``（与 I1 的"算不出就中性"同一条 fail-closed 口径）。
    """
    if seat == view.seat:
        return "self"
    if not 0 <= seat < len(view.players):
        return "unknown"
    player = view.players[seat]
    if player.identity == Identity.LORD:
        return "lord"
    if player.identity is None:
        return "unknown"
    enemy, ally = _relation(view, seat)
    if ally >= 1.0:
        return "known_ally"
    if enemy >= 1.0:
        return "known_enemy"
    return "unknown"


def _relation(view: PlayerView, seat: int) -> tuple[float, float]:
    """``heuristic._identity_relation`` 的**延迟**取用（唯一的敌我判据，不抄第二份）。"""
    from . import heuristic

    return heuristic._identity_relation(view, seat)


# ---------------------------------------------------------------------------
# 局面桶（`ai-train` 票 06；design-04 的 §3）
# ---------------------------------------------------------------------------

BUCKET_VERSION = 1
"""桶元数据的版本（样本 header 的 ``buckets.version``）：边界或 token 语法一改就加一。"""

BUCKET_ALIVE = "alive"
BUCKET_PHASE = "phase"
DEFAULT_BUCKET_SET: tuple[str, ...] = (BUCKET_ALIVE, BUCKET_PHASE)
"""预注册桶集（design-04 的 §3.1）：``alive`` × ``phase`` = 6 桶；``lord`` 留第二层。"""

BUCKET_ALIVE_BOUNDS: tuple[tuple[int, int], ...] = ((1, 2), (3, 4), (5, 5))
"""``alive`` 三档的存活数**闭区间**：≤2 / 3–4 / ≥5（``a0`` / ``a1`` / ``a2`` 的边界原文）。"""

BUCKET_ALIVE_TOKENS: tuple[str, ...] = ("a0", "a1", "a2")
BUCKET_PHASE_TOKENS: tuple[str, ...] = ("p0", "p1")
"""``p0`` = ``QueryKind.PLAY_PHASE``，``p1`` = 其他询问（与打分器同一个枚举换算）。"""


def bucket_dimensions(
    bucket_set: Sequence[str] = DEFAULT_BUCKET_SET,
) -> tuple[str, ...]:
    """校验并规范化桶集：非空、只含预注册维度、无重复、按注册顺序。

    空集 / 未知维度 / 重复 / 顺序不对 ⇒ ``ValueError``（**响亮失败**，不静默给空 token）：
    桶集要写进样本 header 并决定键空间，静默纠正会让"采样的桶"与"读到的桶"对不上。
    """
    if isinstance(bucket_set, str) or not isinstance(bucket_set, (tuple, list)):
        raise ValueError(f"桶集必须是元组 / 列表，得到 {type(bucket_set).__name__}")
    dimensions = tuple(bucket_set)
    if not dimensions:
        raise ValueError("桶集不能为空：没有桶就没有 token（不静默给空 token）")
    registered = (BUCKET_ALIVE, BUCKET_PHASE)
    unknown = [name for name in dimensions if name not in registered]
    if unknown:
        raise ValueError(f"未知桶集维度 {unknown}（只登记了 {registered}；lord 留第二层）")
    if len(set(dimensions)) != len(dimensions):
        raise ValueError(f"桶集维度重复：{dimensions}")
    expected = tuple(name for name in registered if name in dimensions)
    if dimensions != expected:
        raise ValueError(f"桶集必须按注册顺序 {expected}：{dimensions}")
    return dimensions


def bucket(
    query: Query, bucket_set: Sequence[str] = DEFAULT_BUCKET_SET
) -> str:
    """这次询问的局面桶 token（如 ``a1p0``）；只读 ``query.view`` + ``query.kind``。

    同一个询问的**全部候选共享**一个 token（桶是询问级属性）。``alive`` 数公开面的
    ``PlayerPublic.alive``；``phase`` 用与打分器**同一个** ``QueryKind(query.kind)``
    换算（函数内延迟 import ``heuristic``，不新增枚举、不读 ``GameState``）。未知询问
    类型由 ``QueryKind`` 自己响亮失败。
    """
    dimensions = bucket_dimensions(bucket_set)
    pieces: list[str] = []
    for dimension in dimensions:
        if dimension == BUCKET_ALIVE:
            alive = sum(1 for player in query.view.players if player.alive)
            if alive <= BUCKET_ALIVE_BOUNDS[0][1]:
                pieces.append(BUCKET_ALIVE_TOKENS[0])
            elif alive <= BUCKET_ALIVE_BOUNDS[1][1]:
                pieces.append(BUCKET_ALIVE_TOKENS[1])
            else:
                pieces.append(BUCKET_ALIVE_TOKENS[2])
        else:
            from . import heuristic

            kind = heuristic.QueryKind(query.kind)
            pieces.append(
                BUCKET_PHASE_TOKENS[0]
                if kind is heuristic.QueryKind.PLAY_PHASE
                else BUCKET_PHASE_TOKENS[1]
            )
    return "".join(pieces)


def validate_bucket_token(
    token: str, bucket_set: Sequence[str] = DEFAULT_BUCKET_SET
) -> str:
    """核一个桶 token 的形状与取值；合法才返回（否则 ``ValueError``）。

    每维固定 2 字符、按 :func:`bucket_dimensions` 的注册顺序拼接（``a1p0`` / 单维
    ``a1``）。样本 v3 的 ``u`` 与 08a 的读路径共用这一条语法，不各写一份正则。
    """
    dimensions = bucket_dimensions(bucket_set)
    if not isinstance(token, str):
        raise ValueError(f"桶 token 必须是字符串，得到 {type(token).__name__}")
    if len(token) != 2 * len(dimensions):
        raise ValueError(
            f"桶 token 必须是 {2 * len(dimensions)} 个字符（每维 2 个）：{token!r}"
        )
    for offset, dimension in enumerate(dimensions):
        piece = token[2 * offset : 2 * offset + 2]
        allowed = (
            BUCKET_ALIVE_TOKENS if dimension == BUCKET_ALIVE else BUCKET_PHASE_TOKENS
        )
        if piece not in allowed:
            raise ValueError(f"桶 token 的 {dimension} 段不在闭集 {allowed}：{token!r}")
    return token


# ---------------------------------------------------------------------------
# 三族提取
# ---------------------------------------------------------------------------


def _group(pairs: Iterable[tuple[str, float]]) -> dict[str, float]:
    """把 ``(键, 值)`` 摊成"每键一个 float"：**同名累加、保持首次出现序**。

    三族的映射与 :class:`FeatureFrame` 的三个读口共用这一个写法（一处累加口径，不抄五遍）。
    顺序按首次出现（dict 插入序）——确定性纪律要的正是它，故不排序、不用无序容器。
    """
    grouped: dict[str, float] = {}
    for key, value in pairs:
        grouped[key] = grouped.get(key, 0.0) + value
    return grouped


def b_family(items: Sequence[tuple[str, float]]) -> Mapping[str, float]:
    """B 族：把 ``Score`` 的**分项**摊成"每项一个 float"（同名项累加）。

    ``items`` 来自既有的打分器自己（``Score.tracing()`` 下的 ``Scored.items``，票 02），
    本函数只做**改名与归并**：项名 → ``b|<项名>``。值一个都不重算——"B 族不许另算"这条
    因此是结构事实（本模块里没有任何几何 / 概率 / 记牌的实现），不是纪律口号。

    同名项在**多目标**候选上逐目标重复（【南蛮】/【万箭】/ 方天三杀），故这里是累加而不是
    "后一个盖前一个"；**逐项**的口径（含重复、保持 trace 序）在 :class:`FeatureFrame` 里。
    """
    return _group((weights.b_key(item), value) for item, value in items)


def c_family(view: PlayerView) -> Mapping[str, float]:
    """C 族：``c|<事实类>|<关系类>`` 的**计数**（公开事实 × 关系类，机械展开）。

    一条事实按它的**每个**涉及座位计一次（``targets`` 为空时退回 ``actor``——自己的动作
    也进表，落 ``self`` 那一格）。事实类取 ``PublicEvent.fact_class``（机械类别，不是语义）。

    只读**窗口**（``public_history``，≤ 32 条），不读全局长聚合（``public_counts``）：逐事件
    与聚合计数的**单位不同**，混进一张表会互相污染分母（票 07 的两张似然表就是为这个分开
    的）。聚合那一路要进 C 族时，得先把单位说清楚——那是 08b 的选择，本票不先混。
    """
    counts = [
        weights.c_key(event.fact_class, relation_class(view, seat))
        for event in view.public_history
        for seat in _involved_seats(event)
    ]
    return _group((key, 1.0) for key in counts)


def a_family(view: PlayerView) -> Mapping[str, float]:
    """A 族：``a|<技能>|<触发点>|<序>|<事实类>|<关系类>`` 的**计数**。

    ``(技能, 触发点, 序)`` 取 ``PublicEvent.cause`` 的效果编号——它由声明**机械派生**
    （主动技 = 流水线名 + 0，被动技 = ``Hook.timing`` + 同时机内的第几条），故这里不查技能
    目录、不手写效果名表。``cause is None`` 的事实（引擎级事件）**不进 A 族**：它们没有
    技能可归因，归 C 族。

    **A 族完备性**不靠本函数（它对任何事实都是全函数），靠断言：测试从 ``CATALOG`` /
    ``FLOWS`` 派生**每一条流水线的每个叶子步骤**与**每一个 ``Hook.timing``**，核它们的
    效果编号都能经 :func:`weights.a_key` 成一个键、且 :func:`weights.anchor` 有值
    （``tests/test_ai_features.py``）。
    """
    keys = [
        weights.a_key(
            event.cause.skill_id,
            event.cause.trigger,
            event.cause.order,
            event.fact_class,
            relation_class(view, seat),
        )
        for event in view.public_history
        if event.cause is not None
        for seat in _involved_seats(event)
    ]
    return _group((key, 1.0) for key in keys)


def _involved_seats(event: PublicEvent) -> tuple[int, ...]:
    """一条公开事实**涉及**的座位：``targets`` 优先，空则退回 ``actor``，都没有 ⇒ 空元组。

    与 ``PublicFact.record`` 的聚合口径一致（``fact.targets if fact.targets else (None,)``
    的座位那一半）：多目标牌因此逐目标各计一次，"这一发打到了谁"不会被折成一次。
    """
    if event.targets:
        return tuple(event.targets)
    return () if event.actor is None else (int(event.actor),)


# ---------------------------------------------------------------------------
# 一个候选的特征帧
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FeatureFrame:
    """一次询问里**一个候选**的三族特征。

    ``items`` 是 B 族的**逐项**序列：保持 ``Score`` 的 trace 序、**同名的重复项各占一行**
    （多目标候选里"期望伤害"逐目标出现）。为什么不像"每项一个 float"那样先归并：浮点加法
    不满足结合律，``((a+b)+c)`` 与 ``(a+c)+b`` 会在末位差 1 ulp，而票面 parity 要的是
    **逐 float 相等**——归并只用于给人看 / 拟合（:meth:`b`），打分走 ``items``。
    """

    items: tuple[tuple[str, float], ...]
    """B 族的 ``(b|<项名>, 值)`` 序列（trace 序、重复保留）。"""

    a: Mapping[str, float]
    """A 族：``a|<技能>|<触发点>|<序>|<事实类>|<关系类>`` → 计数。"""

    c: Mapping[str, float]
    """C 族：``c|<事实类>|<关系类>`` → 计数。"""

    def b(self) -> Mapping[str, float]:
        """B 族"每项一个 float"（同名累加）——拟合与展示读它，打分不读它。"""
        return _group(self.items)

    def position(self) -> Mapping[str, float]:
        """局面项（A + C）的合并映射（A 在前、C 在后，各自按首次出现序）。"""
        return _group((*self.a.items(), *self.c.items()))

    def as_mapping(self) -> Mapping[str, float]:
        """三族合并成一个"键 → 一个 float"的映射（B 归并后在前，局面项在后）。"""
        return _group((*self.b().items(), *self.position().items()))


def frame(query: Query, action: Action) -> FeatureFrame:
    """**一次候选**的三族特征：B 来自既有打分器的 trace，A / C 来自 ``query.view``。

    打分器走 ``heuristic._SCORERS[QueryKind(query.kind)]``——与 ``HeuristicPlayer.respond``
    的**同一条派发**（不另写一份分派，也不在工具侧复算）。打分器返回的是
    :class:`~sgs.agents.heuristic.Scored`（``float`` 子类，带 ``items``）；拿不到分项就是
    "trace 没开或走了非派发路径"，直接炸而不是静默给一条零特征。
    """
    items = _scored_items(query, action)
    view = query.view
    return FeatureFrame(
        items=tuple((weights.b_key(item), value) for item, value in items),
        a=a_family(view),
        c=c_family(view),
    )


def _scored_items(query: Query, action: Action) -> tuple[tuple[str, float], ...]:
    """跑**既有打分器**（trace 打开）并交出它的分项；不是 :class:`Scored` ⇒ ``ValueError``。

    这条守卫在 08a **没有产品调用方**（本票不接线），08b 接进来之后走的就是 :func:`frame`
    这一条路。它的用例因此是一条**合成反例**（本仓钉"守卫接上了线"的固定写法），不是产品
    路径证据；产品路径那一半由上面几条 parity 用例外加 08b 的决策 diff 承担。
    """
    from . import heuristic

    scorer = heuristic._SCORERS[heuristic.QueryKind(query.kind)]
    with heuristic.Score.tracing():
        value = scorer(query, action)
    items = getattr(value, "items", None)
    if items is None:
        raise ValueError(
            f"{query.kind} 的打分器没有交出分项（{type(value).__name__}）：B 族特征只能从"
            "既有的 Score.tracing() 派生，不许在这里另算一份"
        )
    return tuple(items)


def extract(query: Query, action: Action) -> Mapping[str, float]:
    """三族合并的"每项一个 float"映射（:func:`frame` 的扁平视图）。"""
    return frame(query, action).as_mapping()


# ---------------------------------------------------------------------------
# 线性打分：features · weights
# ---------------------------------------------------------------------------


def unweighted_candidate_score(candidate: FeatureFrame) -> float:
    """**不带权**的候选分：``Σ 项值``，逐 float 等于 08a 落地态 / 既有 ``Score`` 总分。

    它只用于**提取层**的等价性判据（项名 / 次序 / 漏项）：08b 起 B 族权重不再是 1.0，
    ``candidate_score`` 已经不等于既有分，而"特征提取得对不对"仍要一条与权重无关的尺子。
    写法刻意与 :func:`candidate_score` 逐字同构（``total += value * 1.0``），故 1 ulp 口径
    也相同——``sum(items)`` 会在嵌套 ``Scored`` 展平后差 1 ulp，不能用。
    """
    total = 0.0
    for _key, value in candidate.items:
        total += value * 1.0
    return total


def candidate_score(candidate: FeatureFrame, mode: Mode = Mode.IDENTITY) -> float:
    """**候选分**：B 族逐项加权求和（``Σ w·f``），按 ``Score`` 的 trace 序累加。

    权重全在锚上时（本票：无任何拟合值）逐 float 等于既有打分器的 ``Score`` 总分——票面
    parity 就是这一条。``value * 1.0`` 在 IEEE 754 下逐位等于 ``value``，故这不是"近似相等"。

    **它能发现什么**：提取层漏了一项 / 改了项名 / 重排了浮点加法 / 派发到别的打分器——
    任何一处都会让和变。**它不能发现什么**：B 族的"定义"就是从既有分项来的（票面要求
    "不许另算"），故这条是**等价性检查**，不是对打分语义的独立复算。独立性由 A / C 的键
    空间断言（关系类闭集 / 效果编号完备性 / 源码字面量全映射）承担。
    """
    total = 0.0
    for key, value in candidate.items:
        total += value * weights.weight(key, mode)
    return total


def position_score(candidate: FeatureFrame, mode: Mode = Mode.IDENTITY) -> float:
    """**局面分**：A + C 族逐键加权求和（同一询问的全部候选上相同 ⇒ 不影响 argmax）。"""
    total = 0.0
    for key, value in candidate.position().items():
        total += value * weights.weight(key, mode)
    return total


def linear(candidate: FeatureFrame, mode: Mode = Mode.IDENTITY) -> float:
    """``features · weights``：候选分 + 局面分（两个和分开算，不重排浮点加法）。"""
    return candidate_score(candidate, mode) + position_score(candidate, mode)


# ---------------------------------------------------------------------------
# 斗地主修正特征（`ai-v18` 票 01 / spec §2.2 / ADR-047）
# ---------------------------------------------------------------------------

DOUDIZHU_VARIANT = "doudizhu"
"""斗地主在 :attr:`PlayerView.variant` 上的取值（与建局配置字面量同源，不另造词）。"""

_DENIAL_TYPES = frozenset({"dismantlement", "snatch"})
"""拆 / 顺两族（**过河拆桥** / **顺手牵羊**）：「先拆防」那一路的牌型。"""

_AOE_TYPES = frozenset({"barbarian_invasion", "arrow_barrage"})
"""群体伤害牌（**南蛮入侵** / **万箭齐发**）：「波及队友的代价」那一路的牌型。"""

_PEACH_TYPES = frozenset({"peach"})
"""救援牌（【桃】）：「留救援」那一路的牌型。"""

_DEFENSE_TYPES = frozenset({"dodge", "peach", "wine"})
"""防御 / 保命牌（【闪】【桃】【酒】）：「弃牌后的防御」那一路的牌型。"""

_FEIYANG_SKILL = "mode.doudizhu.feiyang"
"""地主【飞扬】的技能 id（与 ``sgs.skills.mode_doudizhu.FEIYANG`` 同字面量）。

本模块不 import ``sgs.skills``（:func:`test_the_feature_and_weight_modules_only_import_the_visible_surface`
的可见面白名单），故以字面量抄一份，**相等性由 ``tests/test_doudizhu.py`` 机械钉住**。
"""

_REWARD_DRAW = "doudizhu:draw"
_REWARD_RECOVER = "doudizhu:recover"
"""「同伴阵亡后摸二还是回一」两个选项 id（与 ``sgs.engine.game`` 的常量同字面量）。

同上：本模块不 import ``sgs.engine``，相等性由 ``tests/test_doudizhu.py`` 钉住。
"""

_DRAW_TRICK_TYPES = frozenset({"ex_nihilo"})
"""**牌面明确摸牌**的普通锦囊（pilot2 spec §3.1 的封闭集；今天只有【无中生有】）。

新增一条之前先过读点审计（牌面 / 目标步是否公开可见）；本模块不 import ``sgs.data`` /
``sgs.skills`` 的牌目录，故以字面量抄一份，相等性由 S1 测试钉住。
"""

_ELEMENTAL_SLASH_TYPES = frozenset({"fire_slash", "thunder_slash"})
"""属性【杀】的牌型（pilot2 spec §3.1：`g4_elemental_slash` 只认这两条）。"""

_ARMOR_DODGE_SKILLS = frozenset(
    {
        "equip.eight_diagrams",
        "hero.wolong_zhugeliang.bazhen",
        "hero.jie_wolong_zhugeliang_mobile.bazhen",
    }
)
"""**装备 / 防具渠道**替代出闪的提供者（【八卦阵】/【八阵】/界卧龙移动版【八阵】）。

`g6_dodge_equip_substitute` 的判据走这张**封闭集**（skill id 字面量；本模块不 import
``sgs.skills``，相等性由 S1 测试拿 ``sgs.skills`` 里的 SkillDef id 钉住）。未登记的新
防具提供者 ⇒ 不猜、不记（「判不明 ⇒ 0」）。
"""

_NULLIFY_TYPE = "nullify"
_DODGE_TYPE = "dodge"
"""两张由牌面直接判定的牌型（【无懈可击】/【闪】）。"""


def enabled_correction_groups() -> tuple[str, ...]:
    """当前**开着**的修正特征组（读 :data:`sgs.agents.weights.CORRECTION_GROUP_SWITCHES`）。

    组序恒取 :data:`~sgs.agents.weights.CORRECTION_GROUPS` 的注册序（不用无序容器）。六组
    全关 ⇒ 空元组 ⇒ :func:`doudizhu_features` 恒不回任何特征 ⇒ 零修正。
    """
    return tuple(
        name
        for name in weights.CORRECTION_GROUPS
        if weights.CORRECTION_GROUP_SWITCHES.get(name, False)
    )


def correction_identity(view: PlayerView) -> str | None:
    """本座位的**斗地主身份块**：地主（``ENEMY``）⇒ ``"lord"``；农民（``ALLY``）⇒ ``"farmer"``。

    身份读 :attr:`PlayerView.players` 的 ``identity``（本人恒可见；斗地主全员明置），
    **不另传角色参数、不按人数推断**（spec §2.2）。读不到身份（不是 PvE 的友 / 敌两侧、座位
    越界）⇒ ``None`` ⇒ 整条修正不生效（fail-closed，不猜一个身份块出来）。
    """
    if not 0 <= view.seat < len(view.players):
        return None
    identity = view.players[view.seat].identity
    if identity is Identity.ENEMY:
        return "lord"
    if identity is Identity.ALLY:
        return "farmer"
    return None


def _correction_ring(view: PlayerView, anchor: int) -> tuple[int, ...]:
    """从 ``anchor`` 起按座位序循环的一圈座位（含 ``anchor``，回到它前一位为止）。

    「行动顺序」的唯一算法：座位号是公开事实、回合指针 ``turn_seat`` 也在视角里，
    两者都不需要引擎状态。``count == 0`` 的空视角给空元组（不抛，纯函数）。
    """
    count = len(view.players)
    if count == 0:
        return ()
    start = anchor if 0 <= anchor < count else 0
    return tuple((start + offset) % count for offset in range(count))


def _correction_spent(view: PlayerView, action: Action) -> tuple[object, ...]:
    """用掉这个动作之后**自己的手牌**：按牌 id 从 :attr:`PlayerView.self_hand` 里摘掉它花掉的。

    只读自己的手牌（``self_hand`` 本来就是自见）与被花掉的那张牌的牌面——不碰任何隐藏区，
    也不读别人的手牌牌面。动作不是"花牌"（``Pass`` / ``EndPhase`` / 弃牌以外）⇒ 手牌原样。
    """
    spent: list[int] = []
    card = getattr(action, "card", None)
    if card is not None and getattr(card, "card_id", None) is not None:
        spent.append(int(card.card_id))
    for item in getattr(action, "cards", ()) or ():
        if getattr(item, "card_id", None) is not None:
            spent.append(int(item.card_id))
    return tuple(
        item for item in view.self_hand if int(item.card_id) not in spent
    )


def _correction_own_card_ids(view: PlayerView) -> frozenset[int]:
    """本座位**看得见的自家牌** id（支付来源可解释时的可见面，pilot2 spec §3.1 g6）。

    只读自见面：``self_hand``（手牌）、``hero_zone_cards``（本人当宿主的区）、
    ``borrowed_hand``（我能如手牌般使用的别的座位的手牌）、``deck_top``（已对我可见、
    并在【鹰视】二级起被引擎实际铺进合法候选的牌堆顶实体牌）、自己的装备区——这些都是
    自己摸得到 / 看得见、且可能真的出现在候选里的牌（读点均已在 ``_AI_READ_POINTS``
    登记为「读」）。别人的手牌牌面 / 牌堆顺序 / 暗牌槽位编号一个都不读。

    注意：``true_last`` 仍只看 ``self_hand``——牌堆顶的闪是**真闪**但不是**手牌**。
    """
    count = len(view.players)
    ids: set[int] = set()
    for card in view.self_hand:
        ids.add(int(card.card_id))
    for card in view.hero_zone_cards:
        ids.add(int(card.card_id))
    for card in view.borrowed_hand:
        ids.add(int(card.card_id))
    for card in getattr(view, "deck_top", ()) or ():
        ids.add(int(card.card_id))
    if 0 <= view.seat < count:
        for card in view.players[view.seat].equip:
            ids.add(int(card.card_id))
    return frozenset(ids)


def _correction_slash(card: object | None) -> bool:
    """这张牌的**产物牌型**是不是【杀】族（判决走启发式那**一份**家族判据，不另算）。"""
    if card is None:
        return False
    from . import heuristic

    return bool(heuristic._is_slash_card(card))


def _correction_damage(card: object | None) -> bool:
    """这张牌**能不能造成伤害**（判据走启发式那一份 ``_damage_card``：杀族 / 决斗 / 南蛮 / 万箭）。

    **没有这一道闸就是误判**：``_lethal_to`` 的伤害模型对**非伤害牌**也回 1 点
    （``_damage_to`` 只认"打得动的装备交互"，不回答"这张牌有没有伤害"）⇒ 顺手牵羊 / 铁索连环 /
    乐不思蜀 全被判成"打得死"。2026-12-19 验收实测：5,722 个斩杀标记里至少 3,568 个（62.36%）
    是这么来的。故斩杀一律先过这一问。
    """
    if card is None:
        return False
    from . import heuristic

    return bool(heuristic._damage_card(card))


def _correction_kills(view: PlayerView, card: object | None, seat: int) -> bool:
    """这一下落到 ``seat`` 身上是不是**当场打死**（判决走启发式那**一份**伤害模型）。

    两道闸：① 这张牌**得是伤害牌**（:func:`_correction_damage`——非伤害牌一律不叫斩杀）；
    ② 伤害够不够（``_lethal_to``：目标体力 + 护甲 / 藤甲 / 白银狮子 / 我的【酒】与武器）。
    读的都是公开面；本模块不重写一份伤害 / 斩杀算式（那会立刻被
    ``tests/test_source_discipline.py`` 判红）。
    """
    if card is None or not 0 <= seat < len(view.players):
        return False
    if not _correction_damage(card):
        return False
    from . import heuristic

    return bool(heuristic._lethal_to(card, view, seat))


def doudizhu_features(
    query: Query, action: Action, *, groups: Sequence[str] | None = None
) -> Mapping[str, float]:
    """一个候选的**斗地主修正特征**（`ai-v18` 票 01 / spec §2.2；`ai-v18-pilot2` 票 01 /
    spec §3.1 加 g4 / g5 / g6）：六组、只读可见面。

    返回 ``特征名 → 值``；**零值不出现**（"空映射" = 这个候选一条修正特征都没有）。只在
    ``view.variant == "doudizhu"`` 时产出：不是斗地主 / 身份看不见 / 组关掉 ⇒ 空映射。

    六组（每组一个开关，开关住 :mod:`sgs.agents.weights`；g1–g3 的含义与量纲冻结）：

    - ``g1`` **地主**（只对地主产出）：先压谁、先拆防还是先出杀——目标的体力 / 手牌 /
      公开装备与判定区、我之后最先行动的农民是谁、击杀标记（``kill_reward`` / ``kill_ends``：
      只有**全部存活农民**都在这一下的斩杀线内才记潜在终局，否则只记首杀奖励风险）、
      **手中有杀**与**手中有拆顺**（``g1_extra_slash`` / ``g1_extra_denial``）、先拆后杀、
      出杀 / 拆顺 / 重铸；
    - ``g2`` **农民**（只对农民产出）：抢攻、留救援、帮队友解除限制——地主的体力 / 手牌 /
      公开装备与判定区、地主能不能被这一下打死、**自己与活着的队友的体力**、**从地主起算的
      农民座次**（先手 / 后手）、**打到队友身上的三类分开**（``g2_ally_damage`` 伤害队友 /
      ``g2_ally_judge_help`` 拆顺移除队友判定牌 / ``g2_ally_other`` 其他指向队友）、
      **手中有杀**与**手中有拆顺**、用掉这张牌之后剩的【桃】/【闪】、花【桃】时的救援需求；
    - ``g3`` **模式选择**（两身份都产出）：飞扬是否值得付两张牌（判定区张数、**付掉 2 张手牌
      之后**的防御下界、当前体力 / 手牌）、同伴阵亡后摸二还是回一（缺多少体力 / 手牌结构）、
      选牌步选几张 + **选完之后**剩的防御。
    - ``g4`` **出牌动作语义**（**只在** ``PLAY_PHASE``）：结束出牌、明确摸牌锦囊、装备替换、
      【铁索连环】把自己横置 / 重置（读**动作的原始 `targets`**，含自己）、普通【杀】（**仅
      农民侧**）、属性【杀】（双方）。不给技能加「发动就赚」的常量。
    - ``g5`` **无懈（只学习「最后一张」）**：只在 ``RespondQuery.cause == NULLIFY``、
      ``_nullify_declares(query) is True`` 与**本次花掉手中最后一张【无懈可击】**时产出；
      ``_saves_self_last`` / ``_protects_ally_last`` / ``_blocks_enemy_gain_last`` 三条关系
      互斥，每个候选至多一条；Pass / 支付来源不明 / 嵌套无懈 / 未知结算牌 / 原策略不宣 ⇒ 全 0。
    - ``g6`` **出闪成本**（只在 ``DODGE``）：放弃 / 真闪 / 装备替代 / 可明确解释成本的转化
      替代；真闪 / 装备 / 转化**三渠道互斥**（至多一条渠道键为 1）；``g6_dodge_true_last``
      要确认**确实消耗了自己的手牌**（不是只看产物牌名），不虚构本次伤害量。

    **可见信息纪律**：只用 ``query.view``（含 ``variant``）与询问自带的面（候选自带的
    ``card`` / ``targets`` / ``picks``、``query.slots`` 的**可见**牌面）。他人的手牌牌面、
    牌堆顺序、隐藏槽位编号都不读：**暗牌槽位只按张数合并**（同一数量 / 同一可见张数的
    `SELECT_CARDS` 拿到**完全相同**的特征向量，槽位编号从不进特征）。
    """
    view = query.view
    if view.variant != DOUDIZHU_VARIANT:
        return {}
    identity = correction_identity(view)
    if identity is None:
        return {}
    active = enabled_correction_groups() if groups is None else tuple(groups)
    values: dict[str, float] = {}

    def put(name: str, value: float) -> None:
        """非零才记（零值不出现 ⇒ 空映射就是"这个候选不加修正"）。"""
        if value:
            values[name] = float(value)

    count = len(view.players)
    me_seat = view.seat
    me = view.players[me_seat]
    ring = _correction_ring(view, me_seat if view.turn_seat is None else view.turn_seat)
    targets = tuple(
        seat
        for seat in (getattr(action, "targets", ()) or ())
        if isinstance(seat, int) and 0 <= seat < count and seat != me_seat
    )
    raw_targets = tuple(
        seat
        for seat in (getattr(action, "targets", ()) or ())
        if isinstance(seat, int) and 0 <= seat < count
    )
    """**动作的原始 `targets`**（pilot2 spec §3.1 g4）：不过滤自己。g1 / g2 仍读上面那份
    过滤后的 `targets`（旧含义与量纲冻结）；【铁索连环】把自己横置 / 重置只认这一份，
    因为 `CardBehavior.preserve_target_order = True` 的同一来源是动作的原始目标集。"""
    kind = getattr(action, "kind", None)
    query_kind = getattr(query, "kind", None)
    card = getattr(action, "card", None)
    slash = _correction_slash(card)
    denial = getattr(card, "type", None) in _DENIAL_TYPES
    after = _correction_spent(view, action)
    landlord = next(
        (
            seat
            for seat in range(count)
            if view.players[seat].identity is Identity.ENEMY
        ),
        None,
    )
    teammate = next(
        (
            seat
            for seat in range(count)
            if seat != me_seat
            and view.players[seat].identity is Identity.ALLY
            and view.players[seat].alive
        ),
        None,
    )
    """**活着的**队友（2026-12-19 复核：队友阵亡后不许再算救援 / 队友体力 / 帮队友）。

    濒死但未阵亡（``alive=True``、体力可能 ≤ 0）**仍算队友**——判据只用 ``alive``，不拿
    体力正负当"还在不在"。
    """
    # 两名农民的**行动顺序**从**地主**起算（`turn_seat` 在出牌阶段恒是自己，拿它当锚会让
    # 「我在地主之后」恒真——2026-12-19 验收实测 22,031 个候选全是 1.0）。先行动农民 =
    # 地主之后第一个农民；它才是「先手 / 后手农民」这一维的真判据（票 02 的分层同此）。
    # **座次与存活分开**：座次按地主起点保留（阵亡的农民照样占它那一格），救援 / 队友体力 /
    # 帮队友那几条才只读活着的队友。
    farmer_order = (
        []
        if landlord is None
        else [
            seat
            for seat in _correction_ring(view, landlord)
            if view.players[seat].identity is Identity.ALLY
        ]
    )
    i_act_first = bool(farmer_order) and farmer_order[0] == me_seat

    if "g1" in active and identity == "lord":
        # ① 地主：先压谁 / 先拆防还是先出杀（spec §2.2 第 1 组）。
        if targets:
            put("g1_target_hp", sum(view.players[s].hp for s in targets))
            put(
                "g1_target_hand",
                sum(view.players[s].hand_count for s in targets),
            )
            put(
                "g1_target_public",
                sum(
                    len(view.players[s].equip) + len(view.players[s].judge)
                    for s in targets
                ),
            )
            soonest = next(
                (
                    seat
                    for seat in ring
                    if seat != me_seat
                    and view.players[seat].alive
                    and view.players[seat].identity is Identity.ALLY
                ),
                None,
            )
            if soonest is not None and soonest in targets:
                put("g1_target_next", 1.0)
            # 击杀标记：**A** = 全部存活的农民，**K** = 这一下真能打死的存活农民
            # （2026-12-19 复核的判据：K 空 ⇒ 不记；A 里还有 K 以外的人 ⇒ 只记首杀奖励风险；
            # **只有 A ⊆ K** 才记潜在终局）。旧写法拿"目标里有没有没被打的农民"当判据，
            # 群攻（万箭）同时打两名农民时会误标成"直接结束对局"。
            farmers_alive = tuple(
                seat
                for seat in range(count)
                if view.players[seat].identity is Identity.ALLY
                and view.players[seat].alive
            )
            killed = sum(
                1 for seat in targets if _correction_kills(view, card, seat)
            )
            if killed:
                put(
                    "g1_target_kill_ends"
                    if killed >= len(farmers_alive)
                    else "g1_target_kill_reward",
                    killed,
                )
        if slash:
            put("g1_slash", 1.0)
        if denial:
            put("g1_denial", 1.0)
        if getattr(action, "kind", None) == "Reforge":
            put("g1_reforge", 1.0)
        # 「手中有杀 / 手中有拆顺」——只回答"手里还有没有"，**不**声称同目标还能再出杀
        # （那需要"本回合已出杀次数"这个读点，读点表里没有；2026-12-19 复核要求改名）。
        if slash and any(_correction_slash(item) for item in after):
            put("g1_extra_slash", 1.0)
        if denial and any(getattr(item, "type", None) in _DENIAL_TYPES for item in after):
            put("g1_extra_denial", 1.0)
        # 先拆后杀：这一下拆 / 顺之后手里还有【杀】（"手中还有"的口径，同上）。
        if denial and any(_correction_slash(item) for item in after):
            put("g1_denial_then_slash", 1.0)

    if "g2" in active and identity == "farmer":
        # ② 农民：抢攻、留救援、帮队友解除限制（spec §2.2 第 2 组）。
        if landlord is not None and landlord in targets:
            lord = view.players[landlord]
            put("g2_lord_hp", lord.hp)
            put("g2_lord_hand", lord.hand_count)
            put("g2_lord_public", len(lord.equip) + len(lord.judge))
            if _correction_kills(view, card, landlord):
                put("g2_lord_kill", 1.0)
            if i_act_first:
                put("g2_first_farmer", 1.0)
            # 自己 / **活着的**队友的体力：只在「这一下打地主」时乘出来（否则是询问常量）。
            put("g2_self_hp", me.hp)
            if teammate is not None:
                put("g2_ally_hp", view.players[teammate].hp)
            if slash and any(_correction_slash(item) for item in after):
                put("g2_extra_slash", 1.0)
            if denial and any(_correction_slash(item) for item in after):
                put("g2_denial_then_slash", 1.0)
        # 「打到队友身上」的三类**分开**（2026-12-19 复核：伤害队友 / 移除队友判定牌 /
        # 其他指向队友，不能混在同一条里——旧 `g2_ally_target` + `g2_ally_judge` 会让
        # "杀有兵粮寸断的队友"也吃到"帮队友解限制"的正分）。
        ally_judge = (
            0
            if teammate is None
            else len(view.players[teammate].judge)
        )
        ally_judge_help = teammate in targets and denial and ally_judge > 0
        if ally_judge_help:
            # 只有拆 / 顺打到**有判定牌**的队友身上才算"帮队友解除限制"。
            put("g2_ally_judge_help", ally_judge)
        ally_damage = teammate is not None and (
            (teammate in targets and _correction_damage(card))
            or getattr(card, "type", None) in _AOE_TYPES
        )
        if ally_damage:
            put("g2_ally_damage", 1.0)
        if teammate in targets and not ally_damage and not ally_judge_help:
            put("g2_ally_other", 1.0)
        put(
            "g2_peach_left",
            sum(1 for item in after if getattr(item, "type", None) in _PEACH_TYPES),
        )
        put(
            "g2_dodge_left",
            sum(1 for item in after if getattr(item, "type", None) == "dodge"),
        )
        # 救援需求：这一下**花掉一张【桃】**，而**活着的**队友已经受伤（下一手可能要救他）。
        # 队友阵亡后这数恒不产出（2026-12-19 复核的"队友阵亡后仍计算救援"）。
        spends_peach = getattr(card, "type", None) in _PEACH_TYPES or any(
            getattr(item, "type", None) in _PEACH_TYPES
            for item in (getattr(action, "cards", ()) or ())
        )
        if spends_peach and teammate is not None:
            wounded = view.players[teammate]
            put("g2_save_need", max(0, wounded.hp_max - wounded.hp))

    if "g3" in active:
        # ③ 模式选择：飞扬 / 同伴阵亡后摸二还是回一 / 选牌步选几张（spec §2.2 第 3 组）。
        if (
            getattr(action, "kind", None) == "ActivateSkill"
            and getattr(action, "skill_id", None) == _FEIYANG_SKILL
        ):
            put("g3_feiyang", 1.0)
            put("g3_feiyang_judge", len(me.judge))
            # **付掉 2 张手牌之后**的防御下界（spec §2.2：「弃牌后的防御」）。旧写法数的是
            # 弃牌前的手牌（2026-12-19 验收点名）；这里按最坏情况减 2。
            defense = sum(
                1
                for item in view.self_hand
                if getattr(item, "type", None) in _DEFENSE_TYPES
            )
            put("g3_feiyang_defense_floor", max(0, defense - 2))
            put("g3_feiyang_hp", me.hp)
            put("g3_feiyang_hand", me.hand_count)
        choice = getattr(action, "choice", None)
        if choice == _REWARD_DRAW:
            put("g3_reward_draw", 1.0)
            put("g3_reward_draw_gap", me.hp_max - me.hp)
            put("g3_reward_draw_hand", me.hand_count)
        elif choice == _REWARD_RECOVER:
            put("g3_reward_recover", 1.0)
        picks = getattr(action, "picks", None)
        if getattr(action, "kind", None) == "SelectCards" and isinstance(picks, tuple):
            put("g3_pick_count", len(picks))
            slots = getattr(query, "slots", ()) or ()
            chosen_cards = [
                slots[index].card
                for index in picks
                if isinstance(index, int)
                and 0 <= index < len(slots)
                and slots[index].card is not None
            ]
            put("g3_pick_shown", len(chosen_cards))
            put("g3_pick_slash", sum(1 for item in chosen_cards if _correction_slash(item)))
            # **选完之后**剩的防御（只在自己手牌全可见时算；选中暗牌 ⇒ 该张按仍在手牌计，
            # 那是防御张数的上界：不可观察就跳过这一条）。
            if len(chosen_cards) == len(picks):
                spent_ids = [int(item.card_id) for item in chosen_cards]
                left = [
                    item for item in view.self_hand if int(item.card_id) not in spent_ids
                ]
                put(
                    "g3_pick_defense_left",
                    sum(
                        1
                        for item in left
                        if getattr(item, "type", None) in _DEFENSE_TYPES
                    ),
                )

    if "g4" in active and query_kind == "PLAY_PHASE":
        # ④ 出牌动作语义（pilot2 spec §3.1 g4）：**只对 PLAY_PHASE 产出**。全部是 0/1 指示量；
        # 不给技能加「发动就赚」的统一常量（技能收益仍由 v16 打分器与旧三组承担）。
        card_type = getattr(card, "type", None)
        if kind == "EndPhase":
            put("g4_end_play", 1.0)
        if kind in ("UseCard", "PlayCard"):
            if card_type in _DRAW_TRICK_TYPES:
                put("g4_draw_trick", 1.0)
            slot = getattr(card, "slot", None)
            if slot is not None and any(
                getattr(equipped, "slot", None) == slot for equipped in me.equip
            ):
                put("g4_equip_replace", 1.0)
            if card_type == "iron_chain" and me_seat in raw_targets:
                # 互斥：自己当前未横置 ⇒ 将被横置；已横置 ⇒ 将被重置。**读原始 targets**。
                put(
                    "g4_self_becomes_unchained"
                    if me.chained
                    else "g4_self_becomes_chained",
                    1.0,
                )
            if card_type == "slash" and identity == "farmer":
                # 普通【杀】**仅农民侧**产出（pilot2 spec §3.1）。
                put("g4_normal_slash", 1.0)
            if card_type in _ELEMENTAL_SLASH_TYPES:
                put("g4_elemental_slash", 1.0)

    if "g5" in active and query_kind == "RESPOND":
        # ⑤ 无懈（pilot2 spec §3.1 g5）：只学习「原策略认定对己方有利时，是否值得花掉最后
        # 一张无懈」。入口 / 边界沿用启发式那一份 `_nullify_declares`（嵌套无懈 / 未知结算牌 /
        # 原策略不宣 ⇒ False；不是无懈窗口 ⇒ None）。
        from . import heuristic

        if heuristic._nullify_declares(query) is True and kind in ("UseCard", "PlayCard"):
            card_id = getattr(card, "card_id", None)
            hand_ids = {int(item.card_id) for item in view.self_hand}
            hand_nullifies = sum(
                1
                for item in view.self_hand
                if getattr(item, "type", None) == _NULLIFY_TYPE
            )
            # 支付来源必须**明确**：交付的是手里那张实体【无懈可击】，且它是手里最后一张。
            if (
                getattr(card, "type", None) == _NULLIFY_TYPE
                and card_id is not None
                and int(card_id) in hand_ids
                and hand_nullifies == 1
            ):
                target = getattr(query, "target", None)
                if (
                    isinstance(target, int)
                    and not isinstance(target, bool)
                    and 0 <= target < count
                ):
                    if target == me_seat:
                        put("g5_nullify_saves_self_last", 1.0)
                    else:
                        # **相对观察者**的敌我关系，不拿 Identity 枚举当阵营标签：
                        # 斗地主里 ALLY/ENEMY 是绝对阵营（农民 / 地主），地主看农民既是
                        # 「enemy」——`_identity_relation` 是仓里唯一的敌我判据（P1-1）。
                        enemy, ally = heuristic._identity_relation(view, target)
                        if enemy >= 1.0:
                            put("g5_nullify_blocks_enemy_gain_last", 1.0)
                        elif ally >= 1.0 and view.players[target].alive:
                            put("g5_nullify_protects_ally_last", 1.0)

    if "g6" in active and query_kind == "DODGE":
        # ⑥ 出闪成本（pilot2 spec §3.1 g6）：放弃 / 真闪 / 装备替代 / 可明确解释成本的转化
        # 四类；真闪 / 装备 / 转化三渠道互斥（下面每个分支至多一个渠道键）。不读体力差，
        # 不虚构本次伤害量。
        if kind == "Pass":
            put("g6_dodge_pass", 1.0)
            if me.hp <= 1:
                put("g6_dodge_pass_low_hp", 1.0)
        elif kind in ("UseCard", "PlayCard"):
            card_type = getattr(card, "type", None)
            card_id = getattr(card, "card_id", None)
            own_ids = _correction_own_card_ids(view)
            if card_type == _DODGE_TYPE and card_id is not None and int(card_id) in own_ids:
                # **真闪** = 看得见的自家实体【闪】（不是虚拟产物）。
                put("g6_dodge_true_card", 1.0)
                # 「最后一张真闪」必须确认这次**确实消耗了自己的手牌**：牌就在 `self_hand`
                # 且手里【闪】只有这一张（不能只看产物牌名）。
                if int(card_id) in {
                    int(item.card_id) for item in view.self_hand
                } and sum(
                    1
                    for item in view.self_hand
                    if getattr(item, "type", None) == _DODGE_TYPE
                ) == 1:
                    put("g6_dodge_true_last", 1.0)
            elif card_type == _DODGE_TYPE:
                # 虚拟 / 来源不明的【闪】：来源可明确解释（全是自家看得见的牌）才记转化；
                # 判不明 ⇒ 0。
                sources = tuple(getattr(card, "virtual_sources", ()) or ())
                if sources and all(int(source) in own_ids for source in sources):
                    put("g6_dodge_convert_substitute", 1.0)
        elif kind == "ActivateSkill":
            skill_id = getattr(action, "skill_id", None)
            if skill_id in _ARMOR_DODGE_SKILLS:
                put("g6_dodge_equip_substitute", 1.0)
            else:
                own_ids = _correction_own_card_ids(view)
                picks = tuple(
                    int(pick)
                    for pick in (getattr(action, "picks", ()) or ())
                    if isinstance(pick, int) and not isinstance(pick, bool)
                )
                # 转化 / 提供者代偿：支付来源（picks 指向的牌）全是自家看得见的牌才算
                # 「可明确解释成本」；空 picks / 认不出的牌 id ⇒ 支付不明 ⇒ 0。
                if picks and all(pick in own_ids for pick in picks):
                    put("g6_dodge_convert_substitute", 1.0)
    return values


def doudizhu_correction(
    query: Query,
    action: Action,
    *,
    groups: Sequence[str] | None = None,
    weight_policy: object | None = None,
) -> float:
    """一个候选的**修正分** = ``共用修正 + 身份修正``（`ai-v18` 票 01 / spec §2.2）。

    每个特征按 ``correction_weight_cached`` 读一份权重（键 ``ddz|shared|<特征>`` +
    ``ddz|<身份块>|<特征>``），再乘特征值求和。表全零 / 组关掉 / 不是斗地主 / 身份看不见 ⇒
    :func:`doudizhu_features` 空映射 ⇒ 返回 0.0 ⇒ 零修正逐 float 回到 v16 的原路径
    （``HeuristicPlayer`` 那一侧连加法都跳过）。

    ``weight_policy`` = **版本局部的权重读口**（`ai_eval.versions.load_version` 装的那个代理）。
    缺省 ``None`` 读主树（工具侧 / 单测用）；**决策路径必须传它**——不传就会读主树的表，
    冻结版本拿不到自己那份 `DOUDIZHU_ROWS`（2026-12-19 验收实测：重铸 +8 / −8 两次冻结版本
    都没有修正，P0）。
    """
    identity = correction_identity(query.view)
    if identity is None:
        return 0.0
    policy = weights if weight_policy is None else weight_policy
    total = 0.0
    for name, value in doudizhu_features(query, action, groups=groups).items():
        total += value * policy.correction_weight_cached(name, identity)
    return total

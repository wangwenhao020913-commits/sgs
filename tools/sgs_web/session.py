"""一局 = 一个会话：把同步阻塞的引擎接成"可被 HTTP 驱动的回合制"（ADR-012 / 地图 D1、D16）。

**机制（挂起驱动）**：引擎的 ``pending`` 字段与 ``submit()`` 方法本来就是公开面，
而 ``ask()`` 在挂起时**已经**把询问写进了记录流。所以人类座位的参与者只需要
"记下询问、抛 :class:`Halt` 让 ``engine.run()`` 退出来"；应答由接入层
``submit()`` 送回、再 ``run()`` 续跑。**规则面一行不改**（票 14 起引擎只多一个
"L0 边界让出"的**驱动开关** ``Engine.run(stop_after_game_start=)``，缺省关），
也不使用线程或协程
（``src/sgs/**`` 被源码纪律扫描禁止并发原语，故"等待"只能是"请求还没来"）。

**驱动粒度（D16）**：一次 :meth:`Session.drive` 最多推进到**下一个暂停点或终局**，
绝不"驱动到人类再次被问"——否则 AI 之间的长结算会把一个 HTTP 请求拖成几十秒。

**暂停点**（table-ux-overhaul 票 14 / 19 起有四处，次序就是发生次序）：

1. **L0 边界**——"游戏开始时"（``GAME_START``）派发完、第一回合的回合环还没起跑
   （引擎的 ``_started`` 由假翻真）。建局响应就止在这里：玩家看到的顺序是"安排座位 /
   初始化体力 / 发初始牌 → 游戏开始时"，AI 的第一个回合留给**下一次取增量**
   （现有的 ``after`` 游标机制，零新增协议）。这个停点只停**一次**——撞到之后
   :attr:`Session._l0_boundary_reached` 置真，同一局后面的驱动不再在这里停。
2. **五谷逐目标取牌**（票 19）——五谷结算里**又一名目标拿走了牌**（派生状态里
   "已拿"的目标数 +1）的那一步之后让出：浏览器因此每一次取牌都拿到一份中间视图
   （``view.harvest``），而不是等整段结算跑完才看到跳变。判据读记录流事实（见
   :meth:`Session._harvest_pick_pause_due`），同一名目标只停一次；一局可以停多次。
   这一次停点由 :meth:`Session.drive` 的**返回值**交给调用方（"这一趟已经有一个中间
   视图了"），故一次 HTTP 响应里最多只有一个这样的停点。
3. **人类座位的询问**——``_HaltPlayer`` 抛 :class:`Halt` 让 ``engine.run()`` 退出来。
4. **终局**。

**开局底稿**（票 14）：:attr:`Session.setup` 是**发牌前**（``build_initial`` 之后、
``_start`` 之前）的那一帧权威事实，只在 ``after < 0`` 的那份视图里下发，前端据此从
"发牌前"起播，不再从 post-init 快照倒推。它由 :meth:`Session.__init__` 在 ``drive()``
**之前**冻结——一旦驱动跑过 ``GAME_START``，那份局面就再也回不来了。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from sgs.agents import HeuristicPlayer, Participant, RandomPlayer
from sgs.data import (
    ContentPack,
    HeroDealConfig,
    HeroPick,
    RuleConfig,
    load_content_pack,
    validate_rule_config,
)
from sgs.engine import Engine, ai_stream, new_seed
from sgs.state import Action, AskPolicy, Query

__all__ = [
    "AI_TIERS",
    "DEFAULT_AI",
    "DEFAULT_HUMAN_SEAT",
    "DEFAULT_PLAYER_COUNT",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_WEB_ASK_POLICY",
    "Halt",
    "RecordWindow",
    "Session",
    "SessionLogEntry",
    "StaleAnswer",
    "create_session",
    "parse_ask_policy",
]

DEFAULT_PLAYER_COUNT: Final[int] = 8
"""缺省 8 人——M4 的验收就是"人类可完整打完一局 8 人身份局"（`06` §M4）。"""

DEFAULT_HUMAN_SEAT: Final[int] = 0
"""缺省坐 0 号位；可改（地图 D3：固定坐主公位等于每局同一体验）。"""

DEFAULT_TIMEOUT_SECONDS: Final[float | None] = 60.0
"""缺省 60 秒；``None`` = 关掉超时（地图 D11）。"""

AI_TIERS: Final[tuple[str, ...]] = ("heuristic", "random")
"""人类座位之外的参与者档位；缺省启发式（地图 D3）。"""

DEFAULT_AI: Final[str] = "heuristic"


DEFAULT_WEB_ASK_POLICY: Final[AskPolicy] = AskPolicy(auto_skip=True)
"""网页会话的**询问策略缺省值**（table-ux-overhaul 票 02 / spec §2 Q4(a)）。

引擎缺省是 **OFF**（金录像 / AI 对战 / 旧录像回放逐字节可复现）；玩家在网页里是 **ON**
——同一个开关、两个缺省，由"谁是调用方"决定，而不是由规则配置决定（那会进 header 字节面）。
"""


def parse_ask_policy(raw: object, *, default: AskPolicy = DEFAULT_WEB_ASK_POLICY) -> AskPolicy:
    """把建局 body / 侧车 meta 里的 JSON 形态解析成 :class:`~sgs.state.AskPolicy`。

    **两个缺省是两个调用方的口径**：``raw is None``（字段缺席）⇒ ``default``。建局请求用
    网页缺省 ON；``replay_journal`` 回放**旧录像**时显式传引擎缺省 OFF（本票之前的录像没有
    这个字段，它拍下来的行为就是旧口径）。

    接受两种形态：``bool``（简写）与 ``{"auto_skip": bool}``（侧车 meta 的冻结形态）。
    形状不对一律 ``ValueError``（HTTP 层映射成 400，不静默回落）。
    """
    if raw is None:
        return default
    if isinstance(raw, bool):
        return AskPolicy(auto_skip=raw)
    if isinstance(raw, Mapping):
        unknown = sorted(set(raw) - {"auto_skip"})
        if unknown:
            raise ValueError(f"询问策略有不认识的字段：{unknown}（只认 auto_skip）")
        if "auto_skip" not in raw or not isinstance(raw["auto_skip"], bool):
            raise ValueError(f"询问策略缺 auto_skip 或它不是布尔值：{raw!r}")
        return AskPolicy(auto_skip=raw["auto_skip"])
    raise ValueError(f"询问策略必须是布尔值或 {{'auto_skip': bool}}：{raw!r}")


class StaleAnswer(Exception):
    """提交的应答对不上当前暂停点，或当前根本没有暂停点（地图 D15 → HTTP 409）。

    ``human_seat`` 是**查看者**（这个会话的人类座位）：409 下发的那份"当前挂起"要据此判
    "这份载荷该不该带观看来的牌面"（票 15 私密观看 / 评审 finding ①）。带上它，409 那条
    裸 ``Query`` 路径才判得出归属；``None`` = 无从判 ⇒ 下发方按 fail-closed 抹掉。
    """

    def __init__(self, pending: Query | None, *, human_seat: int | None = None) -> None:
        self.pending = pending
        self.human_seat = human_seat
        if pending is None:
            super().__init__("当前没有待应答的询问")
        else:
            super().__init__(f"应答已过期：当前待应答的询问是 seq={pending.seq}")


class Halt(Exception):
    """让 ``engine.run()`` 干净退出的内部信号；``query`` 是退出的原因（挂起驱动）。"""

    def __init__(self, query: Query) -> None:
        self.query = query
        super().__init__(f"会话在 seq={query.seq} 处挂起等待外部应答")


@dataclass(frozen=True)
class SessionLogEntry:
    """接入层事实（超时、连接、刷新）——**不进记录流**，只随会话与录像的侧车保存（D10）。"""

    at: float
    kind: str
    detail: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        """JSON-ready 形态（``detail`` 只装标量与字符串，故无需递归转换）。"""
        return {"at": self.at, "kind": self.kind, "detail": dict(self.detail)}


class _HaltPlayer:
    """人类座位的**替身**：不回答，只把询问交给会话并让引擎退到暂停点。

    真正的应答走 :meth:`Session.submit_answer`（``engine.submit``）——**应答不经过这里**。
    这个类住在接入层而不是 ``sgs.agents`` 是刻意的：给它一个 ``ManualPlayer`` 之类的堂皇名字，
    会让下一个人误以为"引擎有一个可注入的人类参与者"（地图 D19）。
    """

    def __init__(self, session: Session) -> None:
        self._session = session

    def respond(self, query: Query) -> Action:
        raise Halt(query)


@dataclass(frozen=True)
class RecordWindow:
    """一次取增量需要的记录流切片——**一趟扫描**的全部产出（票 01）。

    记录流只增且 ``seq`` 单调，所以"取增量"只需要知道四样东西；此前每一样各自全扫一遍
    （``records`` / ``records_after`` / ``next_cursor`` / ``query_actor_map`` / 四条派生
    通道各扫一次），一次 ``view()`` 对记录流扫了 7 趟。现在一趟扫完，派生通道只读
    ``tail``（见 :func:`sgs_web.projection.skill_events_after` 等）。

    - ``records``：全部记录的快照（一份元组，**不是**深拷贝；元素是引擎的只读记录模型）；
    - ``tail``：``seq > after`` 的那一段；``after < 0`` 时含 ``header``（它没有 ``seq``）；
    - ``cursor``：本次下发之后的新游标 = 记录流里最大的 ``seq``；
    - ``query_actors``：``query.seq → query.actor``（**全量**：一条应答的 ``answers_seq``
      可能指向早于本批游标的询问，故应答者判据不能只看 ``tail``）。
    """

    records: tuple[object, ...]
    tail: tuple[object, ...]
    cursor: int
    query_actors: Mapping[int, int]


class Session:
    """一局对局的接入层状态：引擎、参与者、座位、游标与侧车日志。

    ``cursor`` 是"已经交给浏览器的最大 ``seq``"；断线刷新后凭它继续取增量（地图 D15）。
    """

    def __init__(
        self,
        *,
        seed: int | None = None,
        player_count: int = DEFAULT_PLAYER_COUNT,
        rule_config: RuleConfig | None = None,
        ai: str = DEFAULT_AI,
        human_seat: int = DEFAULT_HUMAN_SEAT,
        hero_pool: Sequence[str] | None | Literal["enabled"] = "enabled",
        heroes: Sequence[str] = (),
        my_hero: str | None = None,
        banned_heroes: Sequence[str] = (),
        timeout_seconds: float | None = DEFAULT_TIMEOUT_SECONDS,
        pack: ContentPack | None = None,
        session_id: str = "",
        ask_policy: AskPolicy = DEFAULT_WEB_ASK_POLICY,
        pause_after_game_start: bool = False,
        track_display: bool = False,
    ) -> None:
        """``rule_config``（M7 票 19）＝**接管一份现成的规则配置**（含 ``pve``）。

        剧本的战斗节点用档内冻结的 ``PveConfig`` + ``battle_seed`` 起局（票 04 §3）：
        ``player_count`` 现算配置那条路因此不够——PvE 的座位表 / 阵营 / 胜负条件必须
        原样进 header，重打该场才是同一场。带 ``rule_config`` 时 ``player_count`` 只被忽略。

        座位表非空（``pve.seats``）时 ``heroes`` / ``hero_pool`` / ``my_hero`` /
        ``banned_heroes`` 一律不许给：谁坐哪个座位已由 header 里的座位表定死（引擎同一
        判据），两条入口同时生效会让"这一场是谁"取决于调用方怎么传。

        ``pause_after_game_start``（table-ux-overhaul 票 14）＝**建局就停在 L0 边界**。

        打开时（接入层 ``GameRegistry.create`` 的建局口径）这一次 ``drive()`` 只跑到
        "游戏开始时"派发完，人类第一问留给下一次取增量——建局响应因此止于 ``GAME_START``。
        缺省关闭＝直接驱动到人类第一问（库层 / 构造局面夹具 / 单测的旧口径，一字未变）。
        """
        if ai not in AI_TIERS:
            raise ValueError(f"AI 档位非法：{ai!r}（可选 {AI_TIERS}）")
        if not isinstance(ask_policy, AskPolicy):
            raise ValueError(f"询问策略必须是 AskPolicy：{ask_policy!r}")
        if hero_pool == "enabled" and heroes:
            hero_pool = None  # 显式武将优先；池不参与（引擎在 heroes 非空时直接早退）
        if my_hero is not None and not isinstance(my_hero, str):
            raise ValueError(f"点将的武将 id 必须是字符串：{my_hero!r}")
        if isinstance(banned_heroes, str) or not isinstance(banned_heroes, Sequence):
            raise ValueError(f"禁将集合必须是武将 id 的数组：{banned_heroes!r}")
        for hero_id in banned_heroes:
            if not isinstance(hero_id, str) or not hero_id:
                raise ValueError(f"禁将的武将 id 必须是非空字符串：{hero_id!r}")
        if rule_config is None:
            rule_config = validate_rule_config({"player_count": player_count})
        elif not isinstance(rule_config, RuleConfig):
            raise ValueError(f"规则配置必须是 RuleConfig：{rule_config!r}")
        seats = () if rule_config.pve is None else rule_config.pve.seats
        if seats and (
            heroes or hero_pool != "enabled" or my_hero is not None or banned_heroes
        ):
            raise ValueError(
                "PvE 座位表已经点名了谁坐哪（rule_config.pve.seats）："
                "heroes / hero_pool / my_hero / banned_heroes 都不许再给"
            )
        if not 0 <= human_seat < rule_config.player_count:
            raise ValueError(f"人类座位非法：{human_seat}（本局座位 0..{rule_config.player_count - 1}）")
        if timeout_seconds is not None and timeout_seconds <= 0:
            raise ValueError(f"思考时限必须为正数或 None：{timeout_seconds!r}")

        self.session_id = session_id
        self.seed = new_seed() if seed is None else seed
        self.rule_config = rule_config
        self.human_seat = human_seat
        self.ai = ai
        self.timeout_seconds = timeout_seconds
        self.ask_policy = ask_policy
        """本局的**询问策略**（table-ux-overhaul 票 02）：网页缺省 ON，随会话冻结进侧车
        元数据、由 ``replay_journal`` 还原。它是会话事实，**不进记录流**、不进 ``RuleConfig``。"""
        self.cursor = 0
        self.session_log: list[SessionLogEntry] = []
        # 询问发出的接入层时刻；由 HTTP 层在用 pending 回话时打戳（超时判定的输入之一）。
        # ``_pending_seq`` 记住这个时刻属于**哪一次**询问：询问换了就必须重新起算，
        # 否则旧询问的时限会顺延到新询问上（报障 1：提交后新询问被当场代答）。
        self.pending_since: float | None = None
        self._pending_seq: int | None = None
        # **已经 arm 过的那一问**（bug-batch 票 05 / R13）：客户端在面板上屏后补一次
        # ``arm=<pending_seq>``，服务端把起点重打到那一刻。按询问身份幂等——同一问只重打
        # 一次（否则每次轮询都在重置倒计时，超时永远不到点）；换了询问自然重新起算。
        self._armed_seq: int | None = None
        self.timeouts = 0
        self.abandoned = False
        """**被接入层放弃**的会话（M7 票 19 的 ``suspend``）：剧本模式的「离开牌桌」。

        置真 = 这一局玩家不会再来：``GameRegistry`` 把它从会话表里摘掉（后续取 ⇒ 404），
        ``save_if_finished`` 对它是**零动作**（被放弃的战斗不留录像，票 04 §4.3）。
        它不是引擎状态（不进记录流 / 不进侧车），只是会话句柄的生死标记。
        """
        # 接入层的**最后访问时刻**（票 01 的会话回收判据）：由 :meth:`mark_pending` /
        # :meth:`touch` 打戳，时钟一律由调用方传进来（本模块不 import time）。
        # ``0.0`` = 还没有任何接入层访问（直接构造的会话），回收时按"不知道"跳过。
        self.last_access = 0.0
        # 叙事增量缓存（票 01）：形如 ``narrative.NarrativeCursor``，由 ``serve.GameRegistry.view``
        # 建 / 填。本模块只当它是"一局一份、可丢的派生缓存"——不读、不写、不序列化它。
        self.narrative_cursor: Any = None
        # 技能文案覆盖层（skill-detail-ux 票 03）：由 ``serve.GameRegistry`` 在建局那一刻挂上来
        # （:meth:`GameRegistry.skill_text_overlay` 的副本）。**显示侧**的东西：对战载荷
        # （``projection.visible_snapshot`` / ``build_skills``）与逐步骤显示事实
        # （:meth:`sample_display`）读的是同一个对象，两边不会各说各的；不进记录流 / 侧车。
        # 库层直接构造的会话没有这一格 ⇒ ``None`` = 纯基础文案。
        self.skill_text_overlay: Mapping[str, Any] | None = None
        # 五谷派生状态的**扫描缓存**（table-ux-overhaul 票 18 / 服务端 D 方案）：键 =
        # (记录条数, 五谷帧 id)，值是两次全记录扫描的中间事实（亮牌集合 / 获得者表）。
        # 由 ``projection.harvest_state`` 独占读写；``view`` 与 ``pending`` 两处派生共用。
        # 与 ``narrative_cursor`` 同姿态：一局一份、可丢的派生缓存，**不是会话事实**——
        # 不进记录流、不进侧车元数据、不进金录像。
        self.harvest_cache: dict[str, Any] = {}
        # 显示事实的**采样开关**（ui-live-refresh 票 02）：= 这一局会不会被网页端取增量。
        # 采样是每 `_step` 一次的现算（4 人局 ≈ 0.2 ms），对只跑规则的调用方（回放、单测、
        # 批处理）纯属浪费；接入层建局时打开，库层直接构造的会话缺省关。
        self.track_display = bool(track_display)
        # **显示事实**（ui-live-refresh 票 02）：派生显示字段的逐步骤采样，只增不减。
        # 它解决的是"没有 delta 的显示字段只能在 commitView 刷新"——一批 = 一个 AI 回合，
        # 于是装备区废除 / 状态标签 / 化身库这些格子要等到下一次询问才更新。
        # ``_display_state`` = 上次采样的值（按值比较，变了才追加一条）。与记录流同姿态：
        # **不进记录流**、不进侧车，金录像逐字节不变。
        self.display_facts: list[dict[str, Any]] = []
        self._display_state: dict[tuple[str, int | None, str], Any] = {}
        # **按变化采样的脏签名基线**（bug-batch 票 01 / R10；sp1-xiahouba 票 03 泛化）：
        # 键 = `PayloadKey.signature` 所属的载荷键（今天的两个：`distance_bonus` 的整桌
        # 距离输入、`skills` 的"本人派生技能 id 集"）。每步采一次，只有变了的键才现算。
        # 缺键 = 还没采过（第一拍必现算）。
        self._fact_signatures: dict[str, Any] = {}
        # 「视为拥有」的**派生技能集** + 派生 id → 来源技能 id（sp1-xiahouba 票 04）：
        # 每步采一次、与上一拍比对；集合变了就用**来源技能**公告一次（墨字 + 语音）。
        # 只活在接入层显示侧：不改引擎状态、不发 delta、不进记录流。
        self._derived_sets: dict[int, frozenset[str]] = {}
        self._derived_sources: dict[int, dict[str, str]] = {}

        content = pack if pack is not None else load_content_pack()
        self.pack = content
        # 座位表入口（M7 票 19）：谁坐哪个座位由 header 里的 ``pve.seats`` 定死，
        # 引擎在那一档**不许**再收武将发放参数（见 ``sgs.engine.build_initial``）。
        # 三态照旧记在 ``hero_pool`` 上，但这里必须是"引擎看得懂的缺省"：None = 不发放。
        self.heroes: tuple[str, ...] = () if seats else tuple(heroes)
        # 三态**必须**分得开（否则侧车元数据会把标准局重放成无武将局）：
        #   "enabled"（缺省）= 从**启用池**随机发放，对应引擎的 ``hero_pool=()``；
        #   ``None``        = **无武将模式**，对应引擎的 ``hero_pool=None``；
        #   序列            = 指定池。
        self.hero_pool: tuple[str, ...] | None = (
            None
            if seats
            else (
                ()
                if hero_pool == "enabled"
                else (None if hero_pool is None else tuple(hero_pool))
            )
        )
        # 点将（票 19）+ 禁将（M6 票 13）：两者都是**会话配置**（引擎的 ``HeroDealConfig``），
        # 与种子一起冻结、不进记录流。点将是单座位手选；禁将是版本粒度、只作用于随机配将，
        # 手选**无视**禁将（玩家点中哪版就发哪版），但手选先占真名、别的座位不再抽到它。
        # 钉的座位是 ``human_seat`` 而不是字面的 0——开局页的「我的座位」可选，
        # 缺省 0 时才与"座位 0 指定"逐字等价。``my_hero=None`` = 不点将（纯随机，默认路径不变）。
        self.my_hero: str | None = my_hero
        self.banned_heroes: tuple[str, ...] = tuple(dict.fromkeys(banned_heroes))
        picks: tuple[HeroPick, ...] = (
            () if my_hero is None else (HeroPick(seat=human_seat, hero=my_hero),)
        )
        self.hero_config: HeroDealConfig | None = (
            None if seats else HeroDealConfig(banned_heroes=self.banned_heroes, picks=picks)
        )
        self.engine = Engine.new_game(
            seed=self.seed,
            rule_config=rule_config,
            pack=content,
            heroes=self.heroes,
            hero_pool=self.hero_pool,
            hero_config=self.hero_config,
            ask_policy=ask_policy,
        )

        self._halt_player = _HaltPlayer(self)
        players: list[Participant] = [
            self._make_ai(seat) if seat != human_seat else self._halt_player
            for seat in range(rule_config.player_count)
        ]
        self.participants: tuple[Participant, ...] = tuple(players)
        # L0 边界只停一次：`pause_after_game_start` 关掉时等于"已经越过"（永不在那里停）。
        self._l0_boundary_reached = not pause_after_game_start
        # 五谷逐目标暂停（table-ux-overhaul 票 19）的**进度**：已经让出过的那个五谷结算
        # 「链键 + 已拿数」。同一条进度不二次停；换一局五谷结算（链键变了）自然重新起算。
        # 它只是驱动进度，不是会话的规则状态（不进记录流 / 侧车 / 金录像）。
        self._harvest_pause_mark: tuple[str, int] | None = None
        # **开局底稿必须在 drive() 之前冻结**（票 14）：此刻 `engine.state` 是
        # `build_initial` 的产物、`_start` 一条都没跑过——「游戏开始时」的技能（【天成】
        # 会改体力上限、摸牌）一跑，这份局面就再也回不来了。
        # 延迟导入：projection 反向依赖本模块的 Session（模块级导入会成环）。
        from sgs_web.projection import setup_snapshot

        self.setup: dict[str, Any] = setup_snapshot(self)
        self.drive()

    # -- 只读面 -------------------------------------------------------------

    @property
    def finished(self) -> bool:
        """本局是否已到终局。"""
        return self.engine.finished

    @property
    def pending(self) -> Query | None:
        """当前待应答的询问；``None`` = 终局或尚未开始。"""
        return self.engine.pending

    @property
    def log_seq(self) -> int:
        """侧车日志的单调序号（``0`` = 还没有日志）；客户端凭它取增量。"""
        return len(self.session_log)

    def logs_after(self, after: int) -> tuple[SessionLogEntry, ...]:
        """``log_seq > after`` 的侧车日志。"""
        return tuple(self.session_log[after:]) if after >= 0 else tuple(self.session_log)

    def mark_pending(self, now: float) -> None:
        """给"当前挂起"打上接入层时刻（超时的起点）；``pending`` 为空时清掉。

        幂等按**询问身份**（``seq``）而不是"有没有戳"：同一次询问上重复打戳不刷新起点
        （否则每次轮询都会把倒计时重置，超时永远不会到点），但**换了询问**就从这一刻重新
        起算——一次询问一个时限，前一次的思考时长不欠到后一次头上（报障 1）。

        顺带打上**最后访问时刻**（票 01）：GET / answer / create 三条 HTTP 入口都经过这里，
        故"放弃的对局"与"还开着的页面"用同一个戳区分，不必在每个路由里各记一次。
        """
        self.touch(now)
        pending = self.pending
        if pending is None:
            self.pending_since = None
            self._pending_seq = None
            self._armed_seq = None
        elif self._pending_seq != pending.seq:
            self.pending_since = now
            self._pending_seq = pending.seq
            # 新询问 = 还没 arm 过；旧询问的 arm 记账不能顺延到它头上。
            self._armed_seq = None

    def arm_pending(self, now: float, seq: int | None) -> bool:
        """把**当前询问**的倒计时起点重打到"面板刚上屏"的那一刻（票 05 / R13）。

        ``seq`` 是客户端上屏的那一问；对不上当前挂起（已经答完 / 换了询问）⇒ 零动作。
        同一询问**只重打一次**（``_armed_seq``）：幂等是硬约束——每次轮询都重打的话，
        倒计时永远不会到点。返回是否真的重打了。
        """
        pending = self.pending
        if seq is None or pending is None or pending.seq != seq:
            return False
        self.touch(now)
        if self._armed_seq == seq:
            return False
        self.pending_since = now
        self._armed_seq = seq
        return True

    def pause_pending(self, now: float, seconds: float) -> bool:
        """离开牌桌**离开多久，倒计时就后推多久**（票 05 / R14 / Q15=A）。

        ``pending_since`` 往后推 = 已用时间不增长 ⇒ 回来时剩余秒数与离开前一致（冻结）。
        这只碰接入层的时钟戳：不进记录流、不动引擎、不改超时兜底本身。没有挂起询问 /
        非正时长 ⇒ 零动作（无询问可暂停）。
        """
        self.touch(now)
        if self.pending is None or self.pending_since is None:
            return False
        if not (seconds > 0):
            return False
        self.pending_since += seconds
        return True

    def touch(self, now: float) -> None:
        """记一次接入层访问时刻（会话回收的唯一输入；时钟由调用方给）。"""
        self.last_access = now

    @property
    def hero_assignments(self) -> tuple[str | None, ...]:
        """逐座位武将 id（``None`` = 未发放）；侧车元数据的真源（地图 D12）。"""
        return tuple(player.hero for player in self.engine.state.players)

    def records(self) -> tuple[object, ...]:
        """本局全部记录的一份快照（一次拷贝；热路径改用 :meth:`window`，不从全量取增量）。"""
        return self.engine.records

    def window(self, after: int) -> RecordWindow:
        """把一次取增量要的东西**一趟扫完**（票 01；一趟 ≈ 1 ms / 6600 条）。

        此前 ``view()`` 对记录流扫了 7 趟（``records`` / ``records_after`` /
        ``next_cursor`` / 应答者表 / 四条派生通道），每趟都全量。这里的判据只有
        ``getattr(record, "seq")`` / ``kind`` / ``query.actor``——**不做**任何
        ``model_dump`` / JSON 文本往返（那是 2.4 s 的来源）。
        """
        records = self.engine.records
        tail: list[object] = []
        actors: dict[int, int] = {}
        cursor = 0 if after < 0 else after
        for record in records:
            seq = getattr(record, "seq", None)
            if not isinstance(seq, int):
                if after < 0:  # `header`：没有 seq，只在首屏下发
                    tail.append(record)
                continue
            if seq > cursor:
                cursor = seq
            if seq > after:
                tail.append(record)
            if getattr(record, "kind", None) == "query":
                actor = getattr(getattr(record, "query", None), "actor", None)
                if isinstance(actor, int):
                    actors[seq] = actor
        return RecordWindow(
            records=records,
            tail=tuple(tail),
            cursor=cursor,
            query_actors=actors,
        )

    def records_after(self, after: int) -> tuple[object, ...]:
        """``seq > after`` 的记录；``header``（无 ``seq``）只在 ``after < 0`` 时给出。"""
        return self.window(after).tail

    def next_cursor(self, after: int) -> int:
        """本次下发之后的新游标 = 记录流里最大的 ``seq``（``header`` 不参与）。"""
        return self.window(after).cursor

    # -- 驱动 ---------------------------------------------------------------

    def sample_display(self, *, cadence: str = "view") -> None:
        """采一次**显示事实**（ui-live-refresh 票 02）：变了才追加一条，只增不减。

        ``cadence`` 见 :func:`projection.display_fact_values`：驱动里每步用 ``"change"``
        （便宜键 + 按变化采样的距离表），每次响应用 ``"view"``（全部）。

        采样面 = ``projection.PAYLOAD_KEYS`` 里声明了 ``fact`` 的键（装备区废除 / 状态标签 /
        手牌上限 / 距离增减 / 技能外观组件 / 遗物栏）。每条事实的形状是
        ``{seq, scope, seat, key, value}``：

        - ``seq`` = **采样那一刻记录流的末条序号**（前端按它把事实插进回放流——"这条记录
          之后就该看见它"）；一批里没有新记录时它就是上一批的末条，前端在批尾应用（等价于
          commit，不丢）；
        - ``scope`` / ``seat`` / ``key`` = 落在视图的哪一格（前端**通用**写入，不认具体键）；
        - ``value`` = 载荷里的那一格**原样的值**（与 :func:`projection.visible_snapshot` /
          ``build_skills`` 同一批构造器）。

        ``"change"`` 档的**脏签名**（bug-batch 票 01 / R10；sp1-xiahouba 票 03 泛化）：每步
        仍采一次，但每个声明了 ``PayloadKey.signature`` 的 ``change`` 键只在**它自己的签名**
        变了之后才现算——今天两个：距离表的整桌输入（≈0.3 ms）与"本人派生技能 id 集"
        （≈10 µs，变了才 `build_skills`）。没变就整份跳过（值本来也没变）。``change`` /
        ``view`` 两档都会刷新签名基线（``view`` 档反正整份现算），故 ``view`` 拍之后的第一次
        ``change`` 不会白算一遍；``step`` 档不采这些键，也就**不动**基线。

        成本 ≈ 0.2 ms / 次（4 人局）＋ 每个 `change` 键的脏签名（≈10 µs / 步）；只读、
        不进记录流、不进侧车。
        """
        if not self.track_display:
            return
        # 延迟导入：`projection` 在模块级反向依赖本模块（`Session` 的类型注解）。
        from sgs_web.projection import PAYLOAD_KEYS, display_fact_values

        dirty: set[str] | None = None
        if cadence == "change":
            dirty = set()
            for (_level, key), spec in PAYLOAD_KEYS.items():
                if spec.signature is None or spec.cadence != "change":
                    continue
                value = spec.signature(self)
                if self._fact_signatures.get(key) != value:
                    dirty.add(key)
                self._fact_signatures[key] = value
            # 「视为拥有」的技能集变了 ⇒ 用**来源技能**（夏侯霸 = 豹变）公告一次：
            # 与技能栏的 `skills` 事实同一拍，墨字 / 语音落在体力变化那条记录上。
            try:
                self._announce_derived_changes()
            except Exception as error:  # noqa: BLE001 - 显示通道不许毁掉一局
                print(f"[derived-announce] 公告失败，本拍跳过：{error}", flush=True)
        elif cadence == "view":
            # `view` 档整份采：签名基线挪到这一刻（下一次 `change` 不会白算一遍）。
            for (_level, key), spec in PAYLOAD_KEYS.items():
                if spec.signature is not None:
                    self._fact_signatures[key] = spec.signature(self)
        records = self.engine.records
        seq = int(getattr(records[-1], "seq", 0) or 0) if records else 0
        try:
            values = display_fact_values(self, cadence=cadence, dirty=dirty)
        except Exception as error:  # noqa: BLE001 - 显示事实是**刷新优化**，不许毁掉一局
            # 采样跑在 `Engine.run` 的 `stop_when` 里（每步一次）：这里抛出来会把驱动中断在
            # 一步中间，结算栈随即被破坏（实机踩到过：一条状态标签的构造器抛错，之后每个
            # 请求都在 `note_skill_judgment` 报"结算栈被破坏"）。故一次失败就**永久关掉**
            # 本局采样、只留一行告警：牌桌照旧靠 `commitView` 刷新（回退到本票之前的行为）。
            self.track_display = False
            print(f"[display-facts] 采样失败，本局关闭显示事实：{error}", flush=True)
            return
        for scope, seat, key, value in values:
            mark = (scope, seat, key)
            if mark in self._display_state and self._display_state[mark] == value:
                continue
            self._display_state[mark] = value
            self.display_facts.append(
                {"seq": seq, "scope": scope, "seat": seat, "key": key, "value": value}
            )

    def _announce_derived_changes(self) -> None:
        """「视为拥有」的技能增删时，用**来源技能**公告一次（墨字 + 语音）。

        判据 = 解析层的**派生实例集**真的变了（体力跨阈值 / 来源被失效 / 失去都会走到）；
        来源 = `SkillDef.derived_skills` 的持有者——来源这一拍已不在解析序里时用**上一拍**
        的映射兜底（那次"失去"本来就该公告它）。4→1 一跳只公告一次（一次变化一次演出）。

        与 `Engine.announce_skill` / 【咆哮】的只公告钩子共用**同一条显示缓冲**：不进记录流、
        不发 delta、不耗随机数 ⇒ 47 条金录像逐字节不变。座位已阵亡则跳过（死亡不该再播
        “获得/失去技能”的墨字）。
        """
        from sgs.skills import SkillSourceKind, resolve_instances

        state = self.engine.state
        current_sets: dict[int, set[str]] = {}
        current_sources: dict[int, dict[str, str]] = {}
        for instance in resolve_instances(state):
            if instance.source.kind is SkillSourceKind.DERIVED:
                current_sets.setdefault(instance.owner, set()).add(instance.skill_id)
            for declaration in instance.definition.derived_skills:
                current_sources.setdefault(instance.owner, {})[
                    declaration.skill_id
                ] = instance.skill_id
        for seat in sorted(set(self._derived_sets) | set(current_sets)):
            before = self._derived_sets.get(seat, frozenset())
            after = frozenset(current_sets.get(seat, ()))
            if before == after or not state.player(seat).alive:
                continue
            sources = {
                current_sources.get(seat, {}).get(skill_id)
                or self._derived_sources.get(seat, {}).get(skill_id)
                for skill_id in before ^ after
            }
            for source in sorted(item for item in sources if item):
                self.engine.announce_skill(seat, source)
        self._derived_sets = {
            seat: frozenset(skills) for seat, skills in current_sets.items()
        }
        self._derived_sources = current_sources

    def display_facts_after(self, count: int) -> list[dict[str, Any]]:
        """还没交给浏览器的显示事实（按**投递计数**切片，不按记录序号）。

        为什么用计数而不是 ``seq > after``：显示事实可以**不伴随任何新记录**（例如回合末
        恢复区域），用记录序号当游标会让"同一 seq 的新事实"既可能重发也可能漏发。前端把
        上一次响应里的 ``display_seq``（= 当时的 ``len(display_facts)``）原样带回来即可。
        """
        start = max(0, int(count))
        return self.display_facts[start:]

    def display_cursor(self) -> int:
        """当前显示事实的投递游标（= 已采样的事实条数）。"""
        return len(self.display_facts)

    def drive(self) -> bool:
        """推进到**下一个暂停点或终局**并返回"这一趟是不是停在五谷逐目标暂停上"。

        ``engine.run`` 只在人类座位的替身处退出（:class:`Halt`）；退出时 ``engine.pending``
        就是那次询问——``ask()`` 早已把 ``QueryRecord`` 写进记录流，故挂起/续跑不会重发询问。

        L0 边界（票 14）在一局里只停**一次**：:attr:`_l0_boundary_reached` 为假时把
        ``stop_after_game_start`` 交给引擎，它一让出就置真并返回；之后的驱动不再停在那里。

        五谷逐目标取牌（票 19）的停点交给引擎的 ``stop_when`` 判据：每名目标拿走牌之后
        让出一次（见 :meth:`_harvest_pick_pause_due`）。它和 L0 边界是**同一种机制**：
        停点住在引擎循环内部，外面看不见那一刻。

        **返回值就是"这一趟交出了一个中间视图"**（``True``）：调用方（``GameRegistry``）
        据此在**同一趟响应**里不再补推一步，否则一次应答会把两个暂停点并进一份视图，
        前一个就看不见了。事实随返回值走、不落到会话上：没有跨请求的生命周期要维护
        （HTTP 那一层是 ``ThreadingHTTPServer``，会话本来就不加锁）。

        ``run`` 正常返回只有三种原因：终局 / L0 边界 / 五谷逐目标暂停——每一种都是
        "这一趟已经停过了"，故一律返回，不在同一趟里接着驱动。
        """
        if self.engine.finished or self.engine.pending is not None:
            return False
        stop_at_l0_boundary = not self._l0_boundary_reached
        paused = False

        def stop_when() -> bool:
            nonlocal paused
            paused = self._harvest_pick_pause_due()
            # **显示事实的采样点**（ui-live-refresh 票 02）：`Engine.run` 每跑完一个 `_step`
            # 问一次这段判据，故这里顺手采一次（只读、不改引擎状态、不影响停点）。不采的话
            # 没有 delta 的显示字段（装备区废除 / 状态标签 / 化身库）只能在 `commitView`
            # 刷新——一批 = 一个 AI 回合，用户看到的就是"要等到下一次询问"。
            # bug-batch 票 01 / R10：这一档是 `change`——距离读数在**输入变化的那一步**就变，
            # 但整桌现算只在脏签名变了之后付（不许塞进 `step`：成本乘批长）。
            self.sample_display(cadence="change")
            return paused

        try:
            self.engine.run(
                self.participants,
                stop_after_game_start=stop_at_l0_boundary,
                stop_when=stop_when,
            )
        except Halt:
            # 人类那一问挂起：状态是完整的，末态照样要采一次（`abolish_slots` 这类
            # "搬完牌再落值"的变化发生在最后一条记录之后）。
            self.sample_display(cadence="view")
            return False
        self.sample_display(cadence="view")
        if paused:
            return True
        if not self.engine.finished:
            # ``run`` 正常返回、又不是终局、也不是五谷暂停 ⇒ 只剩 **L0 边界**这一种
            # （引擎的 ``stop_after_game_start`` 在"游戏开始时"派发完之后让出）。判据读
            # 引擎的公开事实，不靠"哪一支先跑"；这一种要**记住**再也不会停在那里。
            self._l0_boundary_reached = True
        return False

    def _harvest_pick_pause_due(self) -> bool:
        """五谷**又有一名目标拿走了牌** ⇒ 让出驱动一次（table-ux-overhaul 票 19）。

        判据只读服务端已有的两件事实：**结算栈上还活着的五谷 ``RESOLVE`` 帧**（帧没了 =
        结算完了，不必再停）与**记录流**（谁拿走了哪张）。两件都由 :func:`harvest_state`
        派生——与 ``view.harvest`` / ``pending.harvest`` **同一份**（票 18 的服务端 D 方案，
        连扫描缓存 ``harvest_cache`` 也是同一份），不是第二判据。这里只读它的
        ``targets[*].status``：``taken`` 的目标数就是"已经取过牌的人数"。

        - **一次取牌只停一次**：进度用 ``(链键, 已拿数)`` 记在 :attr:`_harvest_pause_mark`
          上，同一份进度不二次停（与票 14 的 ``_l0_boundary_reached`` 同姿态：停过一次就
          记下来，下一次驱动不再因同一条记录停）。五谷帧换了一张牌 / 换了一局 ⇒ 链键变，
          进度自然重新起算。
        - **有人类询问时不在这里停**（那时 ``run`` 的下一轮本来就会驱动到人类询问上）：
          但**进度照样记下**——那一问的视图里已经带着这份派生（``view.harvest``），
          再停一次只会多一份没有新信息的中间视图。
        - **不改记录流 / 随机数 / 询问条数**：判据只读，让出的是"循环在哪一步退出"。
          返回真不影响引擎状态：下一次 :meth:`drive` 从同一步的下一步继续。
        """
        # 延迟导入（与 `setup_snapshot` 同一条理由：projection 反向依赖本模块的 Session）。
        from sgs_web.projection import harvest_state

        harvest = harvest_state(self.engine, cache=self.harvest_cache)
        if harvest is None:
            # 没有活跃的五谷结算（帧已出栈 / 一张亮牌都没有）：没有可取牌的进度。
            return False
        taken = sum(1 for target in harvest["targets"] if target["status"] == "taken")
        mark = (harvest["key"], taken)
        if mark == self._harvest_pause_mark:
            return False
        self._harvest_pause_mark = mark
        if taken == 0 or self.engine.pending is not None:
            return False
        return True

    def submit_answer(self, action: object) -> bool:
        """把一次应答送回引擎并继续推进；序号对不上即 :class:`StaleAnswer`（D15）。

        返回值 = :meth:`drive` 的"这一趟停在五谷逐目标暂停上"（票 19）：HTTP 那一层据此
        不在同一趟响应里再推一步（见 :meth:`drive` 的 docstring）。

        异常里一并带出 ``human_seat``：409 的下发方（``serve.py``）只有那份裸 ``Query``，
        没有它判不了"这张观看牌面该不该下发"（票 15 / 评审 finding ①）。
        """
        pending = self.engine.pending
        answers_seq = getattr(action, "answers_seq", None)
        if pending is None or answers_seq != pending.seq:
            raise StaleAnswer(pending, human_seat=self.human_seat)
        self.engine.submit(action)
        return self.drive()

    # -- 侧车日志 -----------------------------------------------------------

    def log(self, at: float, kind: str, **detail: object) -> SessionLogEntry:
        """记一条接入层事实（不碰记录流）。"""
        entry = SessionLogEntry(at=at, kind=kind, detail=detail)
        self.session_log.append(entry)
        return entry

    def expire_if_due(self, now: float, choose: Callable[[Query], Action]) -> bool:
        """到点就代答一次，返回是否真的代答了（``choose`` 由 :mod:`sgs_web.timeout` 提供）。

        时钟**当参数传进来**：本模块不 import ``time``，超时判定因此可被注入测试。

        代答是**接入层事实**（ADR-012：不进记录流）；这里把"给玩家看的那句话"一并写进
        侧车日志（票 05 / R13）：``label`` = 提示条上的默认动作说明（
        :func:`sgs_web.display.prompt_display`），``text`` = "已代为…"（
        :func:`sgs_web.display.timeout_notice`）。前端只在提示区渲染 ``text``。
        """
        pending = self.pending
        if pending is None or self.timeout_seconds is None or self.pending_since is None:
            return False
        if now - self.pending_since < self.timeout_seconds:
            return False
        action = choose(pending)
        self.engine.submit(action)
        self.timeouts += 1
        # 延迟导入（与 `setup_snapshot` 同一条理由：display 会反向读询问模型，模块级导入
        # 让本模块的导入顺序受接入层初始化次序影响，这里只在到点这一条冷路径上付一次）。
        from sgs_web.display import prompt_display, timeout_notice

        label = prompt_display(pending)["default_label"]
        self.log(
            now,
            "timeout",
            seq=pending.seq,
            query_kind=pending.kind,
            answered=action.kind,
            label=label,
            text=timeout_notice(label),
        )
        self.pending_since = None
        self._pending_seq = None
        self._armed_seq = None
        self.drive()
        return True

    # -- 内部 ---------------------------------------------------------------

    def _make_ai(self, seat: int) -> Participant:
        stream = ai_stream(self.seed, seat)
        if self.ai == "heuristic":
            return HeuristicPlayer(stream)
        return RandomPlayer(stream)


def create_session(**kwargs: object) -> Session:
    """建局并把 ``session_id`` 装上（HTTP 层用；测试可直接构造 :class:`Session`）。"""
    session = Session(**kwargs)  # type: ignore[arg-type]
    if not session.session_id:
        session.session_id = f"{session.seed}-{session.rule_config.player_count}p"
    return session

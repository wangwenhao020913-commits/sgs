"""剧本模式的**规则层**（M7 第 9 子包）：run 的纯状态机。

本子包只做纯函数：没有 I/O、没有时钟、没有线程（``src/sgs/**`` 全域禁
``time/datetime/uuid/threading/...``，见 ``tests/test_source_discipline.py``）。
文件的读写与 HTTP 端点住 ``tools/sgs_web/``（票 19），存档序列化住票 18。

九个模块：

- :mod:`sgs.script.state` —— :class:`RunState` 与 ``pending.spec`` 的五种形状（纯数据）；
- :mod:`sgs.script.board` —— 棋盘纯函数：入口 / 出口 / ``available_next`` / 大节推进，
  每次现算、不落盘；
- :mod:`sgs.script.errors` —— 规则层的失败（死路 / 大节已打通 / 引用不合法），带可读原因；
- :mod:`sgs.script.rng` —— 十二条子流（票 03 §5 + M8 票 11 / 33 / 34）与两个取数工具（均匀 / 按权重，均无放回）；
- :mod:`sgs.script.lookup` —— 剧本快照的只读查找（缺项 ⇒ ``ScriptError``）；
- :mod:`sgs.script.rewards` —— 奖励的算术：累加 / 轮次 / 候选 / 价格，与条件判据
  （:func:`requirement_unmet_reason`）；
- :mod:`sgs.script.compile` —— ``Room → PveConfig`` 编译 + **进入节点 = 一次抽完**；
- :mod:`sgs.script.settle` —— 结算：奖励发落 / Boss 的固定顺序 / 失败三态；
- :mod:`sgs.script.save` —— 存档：``RunState`` ↔ JSON 文本、三段门、``.bak`` 恢复语义。

公开接缝只在此再导出：外部只经 ``sgs.script`` 取名字，不 import 本子包的深层路径
（``tests/test_scaffold.py`` 的跨子包深导扫描兜底）。

**M8 票 11** 补齐 M8 新词汇的再导出：票 06 的转化台（:class:`ConvertSpec` /
:class:`SkillsConverted` / ``convert_*`` 算术 / 四档因子常数）与十条子流里的
:func:`convert_stream` 都从这里取；调用方与测试不再深导 ``sgs.script.rewards`` /
``sgs.script.state``。

**M8 票 33** 的第十一条子流 :func:`relic_stream`（事件 ``grant_relic`` 的随机形态）与
``draw_random_relic`` / ``unowned_relics`` 同样从这里取。

**M8 票 34**（ADR-037，通用标签系统）的第十二条子流 :func:`tag_stream`（进节点的标签求值 +
``random_tag``）与进节点回执 :class:`TagEvent`（``RunState.tag_events`` 的元素）也从这里取：
``TagRule`` 实体本身是库级数据，走 ``sgs.data`` 的公开面。

**M8 票 14** 再把条件判据收到 :func:`requirement_unmet_reason`（读整份 ``RunState``）：
事件选项的灰显、结算校验与副本全局技能 ``when`` 都读这一份，网页载荷也只从这里取。

一张 run 的生命周期（票 19 组装，不在本子包做 I/O）：

.. code-block:: python

    # 进入节点：先算可到达集，再把该节点的随机一次抽完（票 17）
    candidates = available_next(layer, flags=run.flags, node_status=run.node_status)
    # 这一脚同时兑现标签奖惩：TagRule 按库里的顺序求值，回执进 run.tag_events（票 34）
    run = enter_node(run=run, library=snapshot, node_id="n3", value_table=locked_table)

    # 节点内：不再取随机（战斗由 spec.battle_seed + spec.pve 起局）

    # 结算：一次落效果 + node_status + layer_index（票 17）
    result = settle_node(run=run, library=snapshot, value_table=locked_table,
                         order=SettleOrder(picks=("hero.x.one", None)))
    if result.run is None:          # 通关 / 失败 ⇒ 删档
        ...
"""

from __future__ import annotations

from .board import (
    available_next,
    current_node,
    entry_nodes,
    exit_nodes,
    layer_cleared,
    next_candidates,
    next_layer_index,
    outgoing_edges,
    requirement_met,
    single_target_warnings,
)
from .compile import (
    CompiledBattle,
    ResolvedScale,
    compile_battle,
    enter_node,
    hero_seat,
    resolve_scaling,
)
from .errors import DeadEndError, LayerCleared, ScriptError
from .lookup import (
    event_of,
    event_pool_of,
    global_skill_of,
    layer_of,
    node_of,
    pending_node_of,
    room_of,
    script_of,
    skill_pool_of,
    template_of,
)
from .rewards import (
    BOSS_COINS,
    BOSS_PICK_ROUNDS,
    BOSS_PICK_SIZE,
    CONVERT_COIN_FLOOR,
    CONVERT_FACTOR_TAPS,
    EMPTY_POOL_COINS,
    RARITY_LADDER,
    accumulate,
    battle_rounds,
    clean_pool,
    convert_coin_range,
    convert_coins,
    convert_factor,
    convert_pool,
    convert_target,
    draw_boss_relic,
    draw_candidates,
    draw_random_relic,
    enemy_reward,
    requirement_unmet_reason,
    round_sizes,
    shop_stock,
    skill_kingdom,
    skill_price,
    unowned_relics,
)
from .rng import (
    CONVERT_SUBSTREAM,
    RELIC_SUBSTREAM,
    SCRIPT_SUBSTREAMS,
    TAG_SUBSTREAM,
    battle_stream,
    bonus_stream,
    convert_stream,
    draw_stream,
    enemy_stream,
    event_stream,
    relic_stream,
    reward_stream,
    roster_stream,
    shop_stream,
    tag_stream,
    uniform_sample,
    unknown_stream,
    weighted_sample,
)
from .save import (
    KNOWN_SCRIPT_MODE_VERSIONS,
    SCRIPT_MODE_VERSION,
    SaveStatus,
    SaveView,
    ScriptSave,
    dump_save,
    inspect_save,
    load_save,
    revision_for_write,
    stage_save,
    validate_save,
)
from .settle import (
    BattleStarted,
    CoinsGained,
    CoinsLost,
    FlagsSet,
    LoseEquipped,
    NodeClosed,
    PickOffered,
    RelicOffered,
    RelicsGained,
    RunEnded,
    SettleEvent,
    SettleOrder,
    SettleResult,
    ShopBuyResult,
    SkillsConverted,
    SkillsGained,
    TroopChanged,
    buy_shop_item,
    settle_node,
)
from .state import (
    BACKPACK_COLS,
    BACKPACK_SLOTS,
    BAGUA_SLOT_DIRECTION,
    BAGUA_SLOT_START,
    CONVERT_PICK_COUNT,
    EQUIPPED_SLOT_COUNT,
    MAX_BAGUA_SLOTS,
    MAX_RELICS,
    MAX_ROSTER_CANDIDATES,
    REWARD_OPTION_COUNT,
    SEED_LIMIT,
    SHOP_RELIC_OFFERS,
    SHOP_SKILL_OFFERS,
    Backpack,
    BattleSpec,
    ConvertSpec,
    EventSpec,
    NodeStatus,
    Pending,
    PendingSpec,
    PickSpec,
    Revealed,
    RevealedSpec,
    RunState,
    ShopSpec,
    ShopStock,
    TagEvent,
    Troop,
    UnknownSpec,
    bagua_skills,
    equipped_skills,
    held_skills,
    progress_key,
)

__all__ = (
    "BACKPACK_COLS",
    "BACKPACK_SLOTS",
    "BAGUA_SLOT_DIRECTION",
    "BAGUA_SLOT_START",
    "BOSS_COINS",
    "BOSS_PICK_ROUNDS",
    "BOSS_PICK_SIZE",
    "CONVERT_COIN_FLOOR",
    "CONVERT_FACTOR_TAPS",
    "CONVERT_PICK_COUNT",
    "CONVERT_SUBSTREAM",
    "EMPTY_POOL_COINS",
    "EQUIPPED_SLOT_COUNT",
    "KNOWN_SCRIPT_MODE_VERSIONS",
    "MAX_BAGUA_SLOTS",
    "MAX_RELICS",
    "MAX_ROSTER_CANDIDATES",
    "RARITY_LADDER",
    "RELIC_SUBSTREAM",
    "REWARD_OPTION_COUNT",
    "SCRIPT_MODE_VERSION",
    "SCRIPT_SUBSTREAMS",
    "TAG_SUBSTREAM",
    "SEED_LIMIT",
    "SHOP_RELIC_OFFERS",
    "SHOP_SKILL_OFFERS",
    "Backpack",
    "BattleSpec",
    "BattleStarted",
    "CoinsGained",
    "CoinsLost",
    "CompiledBattle",
    "ConvertSpec",
    "DeadEndError",
    "EventSpec",
    "FlagsSet",
    "LayerCleared",
    "LoseEquipped",
    "NodeClosed",
    "NodeStatus",
    "Pending",
    "PendingSpec",
    "PickOffered",
    "PickSpec",
    "RelicOffered",
    "RelicsGained",
    "ResolvedScale",
    "Revealed",
    "RevealedSpec",
    "RunEnded",
    "RunState",
    "SaveStatus",
    "SaveView",
    "ScriptError",
    "ScriptSave",
    "SettleEvent",
    "SettleOrder",
    "SettleResult",
    "ShopBuyResult",
    "ShopSpec",
    "ShopStock",
    "TagEvent",
    "SkillsConverted",
    "SkillsGained",
    "Troop",
    "TroopChanged",
    "UnknownSpec",
    "accumulate",
    "available_next",
    "battle_rounds",
    "battle_stream",
    "bonus_stream",
    "clean_pool",
    "compile_battle",
    "convert_coin_range",
    "convert_coins",
    "convert_factor",
    "convert_pool",
    "convert_stream",
    "convert_target",
    "current_node",
    "draw_boss_relic",
    "draw_candidates",
    "draw_random_relic",
    "draw_stream",
    "dump_save",
    "enemy_reward",
    "enemy_stream",
    "enter_node",
    "entry_nodes",
    "bagua_skills",
    "equipped_skills",
    "event_of",
    "event_pool_of",
    "event_stream",
    "exit_nodes",
    "global_skill_of",
    "held_skills",
    "hero_seat",
    "inspect_save",
    "layer_cleared",
    "layer_of",
    "load_save",
    "next_candidates",
    "next_layer_index",
    "node_of",
    "outgoing_edges",
    "pending_node_of",
    "progress_key",
    "requirement_met",
    "requirement_unmet_reason",
    "resolve_scaling",
    "revision_for_write",
    "reward_stream",
    "room_of",
    "roster_stream",
    "round_sizes",
    "script_of",
    "buy_shop_item",
    "settle_node",
    "shop_stock",
    "shop_stream",
    "tag_stream",
    "single_target_warnings",
    "skill_kingdom",
    "skill_pool_of",
    "stage_save",
    "skill_price",
    "template_of",
    "relic_stream",
    "uniform_sample",
    "unknown_stream",
    "unowned_relics",
    "validate_save",
    "weighted_sample",
)

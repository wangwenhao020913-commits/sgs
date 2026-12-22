"""技能注册表：``skills/`` 是技能定义的**唯一入口**。

模块级内容分两层：

- :mod:`sgs.effects.modifiers`（``effects`` 层）装**修饰器管道的词汇与派发**：
  ``ModifierPoint`` 六个挂点 / ``ModifierContext`` / ``Modifier`` / ``apply_modifiers``。
  它们住下层，是因为六个挂点都由 ``effects/actions.py`` 的规则函数直接读；本子包把
  这些名字连同 :class:`~sgs.skills.catalog.SkillDef` / ``CATALOG`` 一起再导出，外部
  仍只认 ``sgs.skills`` 这一个入口。
- :mod:`sgs.skills.catalog` 装**定义与派发**：``SkillDef`` / ``Hook`` / ``Seam`` /
  ``CATALOG`` / ``resolve_instances`` / ``dispatch_timing`` / ``dispatch_seam``。
  票 29 落其**静态面**（诸葛连弩 / 仁王盾 / 六坐骑 / 方天画戟），票 30 在同一张表上补
  时机钩子、帧内接缝与虚拟牌。
- :mod:`sgs.skills.virtual` 装**虚拟牌 / 转化牌**的构造（票 30）。

**族 → 模块**（一条技能一条 :class:`~sgs.skills.catalog.SkillDef`；"某条技能住哪"先查这张表，
别逐个模块翻）：

| 族 | 模块 | 代表技能 |
|---|---|---|
| A 主动技 | :mod:`sgs.skills.active` | 制衡 / 仁德 / 反间 / 青囊 / 离间 / 结姻 / ☆荐言 / ☆攻心 |
| B 伤害后 | :mod:`sgs.skills.damage_after` | 奸雄 / 反馈 / 遗计 / 狂骨（造伤侧锁定技） |
| H 转化（源谓词 → 虚拟牌） | :mod:`sgs.skills.heroes` | 武圣 / 龙胆 / 国色 / 急救 |
| K·M 距离与目标转移 | :mod:`sgs.skills.target_change` | 马术 / 流离 |
| 主公求助 | :mod:`sgs.skills.lord_request` | 护驾 / 激将 / 救援 |
| 改判 | :mod:`sgs.skills.rejudge` | 鬼才 / 天妒 |
| 失去牌后 | :mod:`sgs.skills.move_after` | 连营 / 枭姬 |
| 阶段体 | :mod:`sgs.skills.phase_body` | 英姿 / 闭月 / 替身（**限定技**） |
| 失去体力后（M6 票 17） | :mod:`sgs.skills.life_after` | 诈降（摸三张 + 本阶段红【杀】加成） |
| 排列 | :mod:`sgs.skills.arrange` | 观星 |
| 目标池 / 响应窗口 | :mod:`sgs.skills.target_pool` / :mod:`sgs.skills.response_window` | 空城 / 谦逊；无双 / 铁骑 / 烈弓 |
| P 限制豁免 / 【咆哮】②（锁定技） | :mod:`sgs.skills.limits` | 咆哮（次数 + 被抵消后的 +1）/ 奇才（距离） |
| U 使用牌时 | :mod:`sgs.skills.use_after` | 集智 |
| S **状态位变化后**（`STATE_FLIPPED` / `STATE_CHAINED`，yijiang-2014 票 08） | :mod:`sgs.skills.state_after` | 法恩 |
| J 可重复判定（手写多轮循环） | :mod:`sgs.skills.judgment_loop` | 洛神 |
| 觉醒 / ☆ 派生（M6 票 06） | :mod:`sgs.skills.awakening` | 潜心 / 勤学 / 诛害 |
| 否定（目标级无效，M6 票 07） | :mod:`sgs.skills.negation` | 奋威（目标产生前的取消住 :mod:`sgs.skills.target_pool`，事件帧 / 响应窗口各自住票 08 / 界【离间】） |
| **流水线执行器**（**不**依赖 catalog） | :mod:`sgs.skills.flow` | ``SkillFlow`` / ``PickCards`` / ``PickSeats`` / ``PickOption`` / ``PickProvide`` / ``run_flow`` |
| **注册表 + 装备定义** | :mod:`sgs.skills.catalog` | ``SkillDef`` / ``CATALOG`` / ``resolve_instances`` / ``dispatch_timing`` / ``dispatch_seam`` |
| **武将牌堆的占用面**（票 05） | :mod:`sgs.skills.hero_cards` | ``blocked_true_names``（"被抽走 ∪ 在场"的派生集合） |
| **L0「游戏开始时」**（wuming 票 01） | :mod:`sgs.skills.start` | 天成（锁定技：展示 3 张武将牌，每次选"获得技能 / 加体力上限 + 回复 + 摸 X 张"） |

本文件另装**跨层只读查询**：加载期用它校验"每张装备牌都有对应技能"（票 09 §7 #8），
判定帧用它拿改判能力座位（票 10 §4），主公技门控用它（票 13 §4）。

装备**牌名 id 不带前缀**（``crossbow``），装备**技能 id = ``equip.`` + 牌名 id**
（``equip.crossbow``）——两者不可混（票 09 §1）。
"""

from __future__ import annotations

from sgs.data import SkillType
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierContext,
    ModifierPoint,
    ModifierRole,
    PriorityClass,
    apply_modifiers,
)
from sgs.state import GameState, RejudgeOffer, Zone
from .catalog import (
    ACTIVATE_TRIGGER,
    ACTIVATION_PLANS,
    CARD_REQUEST_WINDOWS,
    CARD_RESOLUTION_VISIBILITY,
    CATALOG,
    CHARGE_SPENT_KEY,
    ChargeSpent,
    DAMAGE_DEAL_POINT_KEY,
    DAMAGE_DEAL_RECORDED_KEY,
    DAMAGE_POINT_KEY,
    DAMAGE_RECORDED_KEY,
    MATCH_ACTOR_KEY,
    MATCH_OWNER_KEY,
    PASS_STATE_KEY,
    RECOVERED_AMOUNT_KEY,
    STATE_CHANGE_KEY,
    ActivationCandidate,
    ActivationPlan,
    AppearanceKind,
    BadgeKind,
    BadgeScope,
    Hook,
    SUSPENDED_SKILL_KEY,
    RUNNING_SKILL_KEY,
    JUDGE_TERMINATED_KEY,
    JUDGE_INITIATOR_KEY,
    SKILL_JUDGMENT_CARD_KEY,
    SKILL_SOURCE_OWNER_KEY,
    REQUEST_WINDOW,
    RejudgeChooser,
    RejudgeOriginal,
    RejudgeSource,
    RealmDecl,
    RealmExitReason,
    RealmSideEffect,
    RealmEnterEffect,
    DerivedSkill,
    Seam,
    SeamKind,
    SeatModifierKind,
    SkillDef,
    SkillInstance,
    SkillSource,
    SkillSourceKind,
    STEP_VISIBILITY,
    StateChange,
    StepVisibility,
    activation_plan,
    attached_holders,
    cause_for_hook,
    awakening_condition_satisfied,
    awakening_skill_awakened,
    damage_point_index,
    dispatch_seam,
    dispatch_timing,
    seam_present,
    hero_card_zone_key,
    instance_key,
    source_key,
    is_equipped,
    is_public_hero_zone,
    limited_skill_used,
    lord_skill_allowed,
    lord_skill_ids,
    placement_skill_ids,
    prune_card_tags,
    prune_skill_state,
    npc_skill_ids,
    rejudge_skill_ids,
    reset_phase_skill_state,
    mark_round_skill_used,
    mark_limited_skill_used,
    refresh_limited_skill,
    mark_skill_used_this_turn,
    reset_round_skill_state,
    reset_turn_skill_state,
    round_limit_present,
    ChargePool,
    charge_capability,
    charge_cap,
    charge_initial,
    round_skill_uses,
    resolve_instances,
    same_kingdom,
    satisfy_awakening_condition,
    seat_awakened,
    seat_persistent_bonus,
    seat_persistent_modifiers,
    skill_level,
    skill_used_this_turn,
    judgment_terminated,
    state_change,
    step_visibility_of,
    terminate_activation_pass,
    timing_hooks_present,
)
# shan-baozuoci 票 05：**化身**的数据读口（外观组件的数据面 = 化身牌 × 技能 × 当前那条）。
# 与上面 `heroes` 那份同一个理由重导出：接入层只许 import ``sgs.skills`` 这个公开子包入口，
# 不得深导入 ``sgs.skills.zuoci``（M4 第一纪律，`tests/test_dod_m4.py` 钉着）。
# 位置也刻意在 ``.catalog`` **之后**：catalog 末尾会 import `zuoci`（历史循环），在它跑完
# 之前取 zuoci 的属性拿到的是半初始化的模块。
from .zuoci import avatar_skill_rows, current_avatar_skill, skill_name_on  # noqa: E402

# 转化技的**来源查询**（票 14）：接入层只允许 import ``sgs.skills`` 这个公开子包入口，
# 不能深导入 ``sgs.skills.heroes``（M4 第一纪律，`tests/test_dod_m4.py` 钉着），故在包入口
# 重导出这一条只读查询。
from .heroes import (
    conversion_offers,
    conversion_offers_by_source,
    conversion_preactivations,
    conversion_product_types,
    conversion_skill_ids,
    conversion_sources_by_product,
    near_death_conversion_offers,
    is_forced_conversion,
    is_transformed_action,
    owned_conversion_skill_ids,
    resolve_conversion_confirmation,
    transform_candidates,
    unusable_transform_sources,
)
from .arrange import (
    GUANXING,
    GUANXING_MAX,
    arrange_activation_plans,
    arrange_skill_definitions,
)
from .damage_after import (
    DAMAGE_AFTER_SKILLS,
    DamageAfterSkill,
    damage_after_skill_definitions,
)
from .active import (
    ACTIVATIONS,
    ACTIVE_SKILLS,
    CANDIDATE_CAP,
    GONGXIN,
    GONGXIN_DECK_TOP,
    GONGXIN_DISCARD,
    GONGXIN_FLOW,
    GONGXIN_OPTIONS,
    JIANYAN,
    JIANYAN_FLOW,
    JIANYAN_OPTIONS,
    JIE_LIJIAN,
    SHI_ZHONGHUI,
    SIZI,
    YIJUE,
    YIJUE_FLOW,
    YIJUE_HEAL,
    YIJUE_HEAL_OPTIONS,
    YIJUE_SKIP_HEAL,
    ActiveSkill,
    Arrange,
    PickCards,
    PickOption,
    PickProvide,
    PickSeats,
    SkillFlow,
    activate_skill,
    guohuo_preconversion_products,
    register_activation,
    run_flow,
    shanjia_discard_count,
    shanjia_pick_count,
    # 兵势篇-势包·势钟会【肆恣】（bingshi-shi-zhonghui 票 09）：接入层的座位标签读 `sizi_window`
    # （剩余回合 / 额外分支），**必须**经本入口导出——`tools/sgs_web/` 不许深层导入引擎实现
    # （`tests/test_dod_m4.py`）。同一条纪律的先例 = 上面 `shanjia_discard_count`。
    sizi_window,
)
# 谋攻篇-知包·谋刘备（mou-gong-zhi-mouliubei 票 01 / 03）：接入层（`sgs_web.projection`）要读
# 座位标签的判据，**必须**经本入口导出——`tools/sgs_web/` 不许深层导入引擎实现
# （`tests/test_dod_m4.py`）。票 01 当时在 projection 里直接
# `from sgs.skills.hero_mou_gong_zhi import …`，全量门禁因此红；票 03 收编时补上这组公开面。
from .hero_mou_gong_zhi import (
    JIJIANG_MOU,
    ZHANGWU,
    jijiang_mou_pending_seats,
    jijiang_mou_pending_seats_of,
    zhangwu_colours,
    zhangwu_slash_count,
)
# 兵势篇-势包·势钟会【挟志】（bingshi-shi-zhonghui 票 10）：接入层的座位标签读
# `xiezhi_slash_bonus`（永久出杀次数），**必须**经本入口导出——`tools/sgs_web/` 不许
# 深层导入引擎实现（`tests/test_dod_m4.py`）。先例 = 上面的 `zhangwu_slash_count`。
from .hero_bingshi_shi import XIEZHI, xiezhi_slash_bonus
from .hero_mo_guanyu import MO_ZHELIE, conversion_voice_variant  # noqa: E402  （座位标签「鸷烈境」读口 + 转化技台词分组）
from .hero_yijiang_2011 import JIE_CAOZHI_CHENGZHANG  # noqa: E402  （座位标签读口）
# 谋攻篇-能包·谋关羽（mou-gong-neng-zhangliao-guanyu 票 04）：接入层的座位标签「义绝：N」
# 读 `yijue_recorded_seats`（整局已记录的座位），**必须**经本入口导出——`tools/sgs_web/`
# 不许深层导入引擎实现（`tests/test_dod_m4.py`）。先例 = 上面的 `xiezhi_slash_bonus`。
from .hero_mou_gong_neng import MOU_YIJUE, yijue_recorded_seats
# SP武将组12·王元姬（sp12-wangyuanji 票 01）：接入层的三个座位标签读
# `qianchong_chosen_type` / `shangjian_lost_count`（谦冲② 所选大类、尚俭的本回合失去牌数），
# **必须**经本入口导出——`tools/sgs_web/` 不许深层导入引擎实现（`tests/test_dod_m4.py`）。
# 先例 = 上面的 `yijue_recorded_seats`。
from .hero_sp12 import (
    LONGYUAN,
    QIANCHONG,
    SHANGJIAN,
    WANGYUANJI_MINGZHE,
    WANGYUANJI_WEIMU,
    YIZAN,
    ZHAOTONG_ZHAOGUANG,
    qianchong_chosen_type,
    shangjian_lost_count,
    yizan_activation_count,
)
# 神话再临-山包·蔡文姬（shan-caiwenji 票 03）：接入层的座位标签「断肠」读的是**引擎侧的
# 标记事实**（``Player.markers`` 里那枚无效果的标记），标签的键与标记名都**必须**经本入口
# 导出——`tools/sgs_web/` 不许深层导入引擎实现（`tests/test_dod_m4.py`）。先例 = 上面
# `hero_sp12` 的那组公开读口。
from .hero_shan import DUANCHANG, DUANCHANG_MARKER, JIE_DUANCHANG
from .flow import (
    MATCH_SUBJECT_KEY,
    FREE_SPLIT,
    SEAT_PREFIX,
    card_preactivations,
    manifest,
    option_seat,
    seat_choice,
    validate_flow_activation,
)
from .preactivation import (
    auto_start_for,
    flow_for,
    preactivation_for,
    preactivated_skill_ids,
    preactivations_for,
    preview_activation,
    validate_activation,
)
from .move_after import (
    MOVE_AFTER_SKILLS,
    MOVE_EVENT_KEY,
    CharacterDelta,
    MoveAfterSkill,
    MoveEvent,
    MoveOperation,
    MoveStep,
    ZoneCards,
    character_deltas,
    dispatch_move_after,
    move_after_dispatchable,
    move_after_providers,
    move_after_skill_definitions,
    move_event,
    operation_steps,
)
from .virtual import (
    MAX_VIRTUAL_SOURCES,
    VirtualKind,
    VirtualSourceError,
    kind_source_ceiling,
    pure_virtual_card,
    transformed_card,
    transformed_slash,
    virtual_card_id,
    virtual_dodge,
)
from .lord_request import (
    HUJIA,
    JIE_JIUYUAN,
    JIE_JIUYUAN_FLOW,
    JIE_JIUYUAN_REPLACED_KEY,
    JIJIANG,
    JIUYUAN,
    LORD_REQUEST_DELIVER_KEY,
    LORD_REQUEST_KEY,
    LORD_REQUEST_PAYER_KEY,
    LORD_REQUEST_SKILLS,
    PROVIDERS,
    PROVIDER_ACTOR_KEY,
    PROVIDER_CARD_KEY,
    PROVIDER_REQUIRED_KEY,
    PROVIDER_SATISFIED_KEY,
    PROVIDER_SKILL_KEY,
    LordSkill,
    advance_provider,
    carry_payer,
    dispatch_provider,
    lord_skill_definitions,
    provider_registered,
    start_provider,
)
from .rejudge import (
    GUICAI,
    TIANDU,
    rejudge_activation_plans,
    rejudge_skill_definitions,
    tiandu_handler,
)
from .phase_body import (
    PHASE_BODY_SKILLS,
    XUNXUN,
    XUNXUN_ARRANGE,
    XUNXUN_FLOW,
    PhaseBodySkill,
    phase_body_skill_definitions,
)
from .response_window import (
    JIE_TIEQI,
)
from .target_change import (
    JIE_LIULI,
    JIE_MASHU,
    LIULI,
    MASHU,
    target_change_skill_definitions,
)
from .limits import (
    PAOXIAO,
    QICAI,
    limits_skill_definitions,
)
from .use_after import (
    CONGTAO,
    JIZHI,
    JIZHI_FLOW,
    use_after_skill_definitions,
)
from .judgment_loop import (
    JIE_LUOSHEN,
    LUOSHEN,
    LUOSHEN_OPTIONS,
    LUOSHEN_TAG_TYPE,
    judgment_loop_activation_plans,
    judgment_loop_skill_definitions,
)
from .negation import (
    FENWEI,
    TARGET_INEFFECTIVE_KEY,
    mark_targets_ineffective,
    negation_skill_definitions,
    target_is_ineffective,
)
from .hero_zone import (
    JIE_LIANYING,
    JIE_QIANXUN,
    QIANXUN_FLOW,
    QIANXUN_PLACED_KEY,
    hero_zone_skill_definitions,
)
from .hero_guanyu import (  # noqa: E402  （接入层的公开读口：义云的记录）
    YIYUN,
    yiyun_recorded_suits,
)
from .hero_xiuli import (  # noqa: E402  （接入层的公开读口：奋音的座位标签记录）
    fenyin_record,
)
from .hero_sp3 import (  # noqa: E402  （接入层的公开读口：默识的记录牌名）
    moshi_recorded_names,
)
from .awakening import (
    LVMENG_GONGXIN,
    LVMENG_QINXUE,
    QIANXUE_FLOW,
    QINXUE_DRAW,
    QINXUE_FLOW,
    QINXUE_OPTIONS,
    QINXUE_RECOVER,
    XUSHU_JIANYAN,
    XUSHU_QIANXUE,
    XUSHU_ZHUHAI,
    ZHUHAI_FLOW,
    awakening_activation_plans,
    awakening_skill_definitions,
)
from .life_after import (
    JIE_ZHAXIANG,
    ZHAXIANG_DRAW,
    life_after_skill_definitions,
)
from .hero_cards import blocked_true_names
# 剧本层的「遗物开辟兵法槽」读口（script-batch-2 票 02 / ADR-041）：`sgs.script.settle` 的
# `_open_relic_bagua_slots` 要读这张表，**必须**经本入口导出——子包之外只许 import
# ``sgs.skills``（`tests/test_scaffold.py` 的跨子包深层导入扫描）。先例 = 上面
# `zhangwu_slash_count` 那组「接入层要读、只能走包入口」的重导出。
from .relics import RELIC_BAGUA_SLOTS
from .start import (
    TIANCHENG,
    TIANCHENG_MAX_HP,
    TIANCHENG_REQUIREMENT,
    TIANCHENG_REVEALS,
    WUMING,
    start_skill_definitions,
)

EQUIPMENT_CARD_TYPE_IDS: tuple[str, ...] = tuple(
    skill_id.removeprefix("equip.")
    for skill_id, definition in CATALOG.items()
    if definition.carrier is CarrierKind.EQUIPMENT
)
"""22 张装备的**牌名 id**（11 武器 + 4 防具 + 7 坐骑；M5-01a 起含军争 5 张），不带前缀。"""

EQUIPMENT_SKILL_IDS: frozenset[str] = frozenset(
    definition.skill_id
    for definition in CATALOG.values()
    if definition.carrier is CarrierKind.EQUIPMENT
)
"""装备**技能 id = ``equip.`` + 牌名 id**（票 09 §1）：由 ``CATALOG`` 派生，不另抄一遍。"""

LORD_SKILL_IDS: frozenset[str] = lord_skill_ids()
"""登记在**主公技类型**上的技能 id：:func:`lord_skill_ids` 对 ``CATALOG`` 的 **import 期快照**
（票 01 §载体接入 #8：M2 手抄空集 → M3 由定义字段派生）。

"这是不是主公技"因此只有一个真源（``SkillDef.skill_type``），不再是一张会与定义漂移的
名单；运行期的门控读定义字段（:func:`_identity_gates_out` / :func:`lord_skill_allowed`），
不读这个快照。**这份名单不是"非主公一条都不许有"的过滤器**：身份门控只作用于**武将牌
载体**（wuming 票 06；`SkillSourceKind.HERO_CARD`），运行时**获得**的主公技
（`Player.granted_skills`，来源 ``GRANTED``）任何身份都能发动，投影的获得循环也不按它筛。
"""

PLACEMENT_SKILL_IDS: frozenset[str] = placement_skill_ids()
"""**放置类技能**（往武将牌上放牌）的技能 id：:func:`placement_skill_ids` 对 ``CATALOG``
的 **import 期快照**（M6 票 10）。

"这是不是放置类技能"的唯一真源是 ``SkillDef.places_on_hero_card``；数据侧的三项声明由
加载期与它双向核对（``heroes.placement_missing`` / ``heroes.placement_not_registered``），
引擎在放置入口按定义字段 fail-closed。"""

REJUDGE_SKILL_IDS: frozenset[str] = rejudge_skill_ids()
"""有**改判**能力的技能 id（【鬼才】/【鬼道】一类）：:func:`rejudge_skill_ids` 对
``CATALOG`` 的 **import 期快照**（票 11 §①：M2 手抄空集 → M3 由定义字段派生）。

"这是不是改判技"因此只有一个真源（``SkillDef.rejudge_capable``），不再是一张会与定义
漂移的名单；运行期的座位解析读**存活实例**的定义字段（:func:`rejudge_capable_seats`），
不读这个快照。
"""

__all__ = (
    "JIJIANG_MOU",
    "ZHANGWU",
    "jijiang_mou_pending_seats",
    "jijiang_mou_pending_seats_of",
    "zhangwu_colours",
    "zhangwu_slash_count",
    "ACTIVATIONS",
    "ACTIVATE_TRIGGER",
    "ACTIVATION_PLANS",
    "ACTIVE_SKILLS",
    "CANDIDATE_CAP",
    "CARD_REQUEST_WINDOWS",
    "CARD_RESOLUTION_VISIBILITY",
    "CATALOG",
    "DAMAGE_AFTER_SKILLS",
    "DAMAGE_POINT_KEY",
    "DAMAGE_RECORDED_KEY",
    "DAMAGE_DEAL_POINT_KEY",
    "DAMAGE_DEAL_RECORDED_KEY",
    "EQUIPMENT_CARD_TYPE_IDS",
    "EQUIPMENT_SKILL_IDS",
    "FENWEI",
    "FREE_SPLIT",
    "GUANXING",
    "GUANXING_MAX",
    "GUICAI",
    "HUJIA",
    "JIE_JIUYUAN",
    "CONGTAO",
    "JIE_JIUYUAN_FLOW",
    "JIE_JIUYUAN_REPLACED_KEY",
    "JIE_LIANYING",
    "JIE_LIJIAN",
    "JIE_LIULI",
    "JIE_QIANXUN",
    "JIE_ZHAXIANG",
    "JIJIANG",
    "JIE_MASHU",
    "JIE_TIEQI",
    "JIZHI",
    "JIZHI_FLOW",
    "JIUYUAN",
    "LIULI",
    "LORD_REQUEST_DELIVER_KEY",
    "LORD_REQUEST_KEY",
    "LORD_REQUEST_PAYER_KEY",
    "LORD_REQUEST_SKILLS",
    "LORD_SKILL_IDS",
    "JIE_LUOSHEN",
    "LUOSHEN",
    "LUOSHEN_OPTIONS",
    "LUOSHEN_TAG_TYPE",
    "MASHU",
    "MATCH_ACTOR_KEY",
    "MATCH_OWNER_KEY",
    "RECOVERED_AMOUNT_KEY",
    "MAX_VIRTUAL_SOURCES",
    "MOVE_AFTER_SKILLS",
    "MOVE_EVENT_KEY",
    "MoveOperation",
    "MoveStep",
    "operation_steps",
    "PAOXIAO",
    "PLACEMENT_SKILL_IDS",
    "PHASE_BODY_SKILLS",
    "XUNXUN",
    "XUNXUN_ARRANGE",
    "XUNXUN_FLOW",
    "PROVIDERS",
    "PROVIDER_ACTOR_KEY",
    "PROVIDER_CARD_KEY",
    "PROVIDER_REQUIRED_KEY",
    "PROVIDER_SATISFIED_KEY",
    "PROVIDER_SKILL_KEY",
    "QIANXUN_FLOW",
    "QIANXUN_PLACED_KEY",
    "QICAI",
    "REJUDGE_SKILL_IDS",
    "RejudgeChooser",
    "RejudgeOriginal",
    "RejudgeSource",
    "SUSPENDED_SKILL_KEY",
    "REQUEST_WINDOW",
    "RUNNING_SKILL_KEY",
    "JUDGE_TERMINATED_KEY",
    "JUDGE_INITIATOR_KEY",
    "SKILL_JUDGMENT_CARD_KEY",
    "SKILL_SOURCE_OWNER_KEY",
    "judgment_terminated",
    "SEAT_PREFIX",
    "STATE_CHANGE_KEY",
    "ActivationCandidate",
    "ActivationPlan",
    "AppearanceKind",
    "BadgeKind",
    "BadgeScope",
    "avatar_skill_rows",
    "current_avatar_skill",
    "skill_name_on",
    "PASS_STATE_KEY",
    "ActiveSkill",
    "Arrange",
    "CarrierKind",
    "DamageAfterSkill",
    "Hook",
    "LordSkill",
    "Modifier",
    "ModifierContext",
    "ModifierPoint",
    "ModifierRole",
    "MoveAfterSkill",
    "MoveEvent",
    "PhaseBodySkill",
    "PickCards",
    "PickOption",
    "PickProvide",
    "PickSeats",
    "DerivedSkill",
    "RealmDecl",
    "RealmEnterEffect",
    "RealmExitReason",
    "RealmSideEffect",
    "PriorityClass",
    "Seam",
    "SeamKind",
    "CHARGE_SPENT_KEY",
    "ChargeSpent",
    "SeatModifierKind",
    "SkillDef",
    "SkillFlow",
    "SkillInstance",
    "SkillSource",
    "SkillSourceKind",
    "STEP_VISIBILITY",
    "StateChange",
    "StepVisibility",
    "SkillType",
    "TARGET_INEFFECTIVE_KEY",
    "TIANDU",
    "VirtualKind",
    "VirtualSourceError",
    "GONGXIN",
    "GONGXIN_DECK_TOP",
    "GONGXIN_DISCARD",
    "GONGXIN_FLOW",
    "GONGXIN_OPTIONS",
    "JIANYAN",
    "JIANYAN_FLOW",
    "JIANYAN_OPTIONS",
    "LVMENG_GONGXIN",
    "LVMENG_QINXUE",
    "QIANXUE_FLOW",
    "QINXUE_DRAW",
    "QINXUE_FLOW",
    "QINXUE_OPTIONS",
    "QINXUE_RECOVER",
    "XUSHU_JIANYAN",
    "XUSHU_QIANXUE",
    "XUSHU_ZHUHAI",
    "YIJUE",
    "YIJUE_FLOW",
    "YIJUE_HEAL",
    "YIJUE_HEAL_OPTIONS",
    "YIJUE_SKIP_HEAL",
    "ZHAXIANG_DRAW",
    "life_after_skill_definitions",
    "activate_skill",
    "activation_plan",
    "attached_holders",
    "cause_for_hook",
    "advance_provider",
    "apply_modifiers",
    "arrange_activation_plans",
    "arrange_skill_definitions",
    "blocked_true_names",
    "carry_payer",
    "start_skill_definitions",
    "TIANCHENG",
    "TIANCHENG_MAX_HP",
    "TIANCHENG_REQUIREMENT",
    "TIANCHENG_REVEALS",
    "WUMING",
    "conversion_offers",
    "conversion_offers_by_source",
    "conversion_preactivations",
    "conversion_skill_ids",
    "near_death_conversion_offers",
    "damage_after_skill_definitions",
    "damage_point_index",
    "dispatch_move_after",
    "dispatch_provider",
    "dispatch_seam",
    "seam_present",
    "dispatch_timing",
    "equipment_skill_ids",
    "flow_for",
    "guohuo_preconversion_products",
    "hero_card_zone_key",
    "hero_zone_skill_definitions",
    "instance_key",
    "source_key",
    "is_equipped",
    "is_forced_conversion",
    "is_public_hero_zone",
    "is_transformed_action",
    "judgment_loop_activation_plans",
    "judgment_loop_skill_definitions",
    "kind_source_ceiling",
    "limits_skill_definitions",
    "limited_skill_used",
    "satisfy_awakening_condition",
    "lord_skill_allowed",
    "lord_skill_definitions",
    "lord_skill_ids",
    "mark_limited_skill_used",
    "refresh_limited_skill",
    "mark_round_skill_used",
    "mark_skill_used_this_turn",
    "move_after_dispatchable",
    "move_after_providers",
    "move_after_skill_definitions",
    "mark_targets_ineffective",
    "move_event",
    "negation_skill_definitions",
    "npc_skill_ids",
    "owned_conversion_skill_ids",
    "phase_body_skill_definitions",
    "placement_skill_ids",
    "prune_card_tags",
    "prune_skill_state",
    "provider_registered",
    "register_activation",
    "pure_virtual_card",
    "rejudge_activation_plans",
    "rejudge_capable_seats",
    "rejudge_offers",
    "rejudge_original_to",
    "rejudge_card_zones",
    "rejudge_skill_definitions",
    "rejudge_skill_ids",
    "reset_phase_skill_state",
    "reset_round_skill_state",
    "resolve_conversion_confirmation",
    "reset_turn_skill_state",
    "round_limit_present",
    "ChargePool",
    "charge_capability",
    "charge_cap",
    "charge_initial",
    "round_skill_uses",
    "resolve_instances",
    "run_flow",
    "same_kingdom",
    "seat_awakened",
    "seat_persistent_bonus",
    "seat_persistent_modifiers",
    "skill_level",
    "skill_used_this_turn",
    "state_change",
    "start_provider",
    "step_visibility_of",
    "target_change_skill_definitions",
    "target_is_ineffective",
    "tiandu_handler",
    "terminate_activation_pass",
    "timing_hooks_present",
    "transform_candidates",
    "transformed_card",
    "unusable_transform_sources",
    "conversion_product_types",
    "conversion_sources_by_product",
    "transformed_slash",
    "use_after_skill_definitions",
    "virtual_card_id",
    "virtual_dodge",
    "option_seat",
    "seat_choice",
    "yiyun_recorded_suits",
    "YIYUN",
    "QIANCHONG",
    "SHANGJIAN",
    "JIE_CAOZHI_CHENGZHANG",
    "WANGYUANJI_MINGZHE",
    "WANGYUANJI_WEIMU",
    "qianchong_chosen_type",
    "shangjian_lost_count",
    "LONGYUAN",
    "YIZAN",
    "ZHAOTONG_ZHAOGUANG",
    "yizan_activation_count",
    "fenyin_record",
    "moshi_recorded_names",
    "shanjia_discard_count",
    "shanjia_pick_count",
    "SHI_ZHONGHUI",
    "SIZI",
    "sizi_window",
    "XIEZHI",
    "xiezhi_slash_bonus",
    "MOU_YIJUE",
    "yijue_recorded_seats",
    "MO_ZHELIE",
    "conversion_voice_variant",
    "RELIC_BAGUA_SLOTS",
)


def equipment_skill_ids() -> frozenset[str]:
    """全部装备技能的 id 集合（只读；加载期跨层校验用）。"""
    return EQUIPMENT_SKILL_IDS


def rejudge_capable_seats(state: GameState) -> tuple[int, ...]:
    """当前**有改判能力**的座位（票 11 §①；判定帧的改判响应队列左项）。

    解析**存活实例**（``resolve_instances``：装备区 ∪ 虚拟授予 ∪ 武将牌，武将阵亡 /
    来源消失即自动出队），取其中定义带 :attr:`~sgs.skills.catalog.SkillDef.rejudge_capable`
    的实例的持有者。读定义字段而不是 :data:`REJUDGE_SKILL_IDS` 快照，与主公技门控读
    ``skill_type`` 同一姿态："能力"只有一个真源。

    场上没有改判能力者 ⇒ 空元组 ⇒ 判定帧不构造任何询问、无额外日志节点，
    "队列恒空即终态正确"的既有口径不破（M2 的 34 条基准一行不改）。
    """
    seats: list[int] = []
    for instance in resolve_instances(state):
        if instance.definition.rejudge_capable and instance.owner not in seats:
            seats.append(instance.owner)
    return tuple(seats)


def rejudge_offers(state: GameState, seat: int) -> tuple[RejudgeOffer, ...]:
    """``seat`` 的改判窗口**逐技能**的候选声明（feng-zhangjiao 票 02；窗口载荷的唯一真源）。

    与 :func:`rejudge_capable_seats` 读**同一批存活实例**、同一批定义字段，只是这里把
    每条改判技能的声明摊成一条 :class:`~sgs.state.RejudgeOffer`：候选生成器按它逐条枚举，
    一条技能一个构造子（``SubstituteJudgeCard(skill_id=…)``），故"用哪条技能改判"在记录流
    里读得出。zhugejin-sp-mou 票 03 起还摊开**选牌者**（``rejudge_chooser``）与**扩展来源**
    （``rejudge_sources``）：``SELF`` ∧ 空来源 = 普通档（四条既有技能），窗口按老的 RESPOND
    候选表问；其余两档要铺选择面，由窗口自己分步问。
    原判定牌的去向（``rejudge_original_to``）不在这里——它由引擎按 ``skill_id`` 现查，
    与"这条技能的候选"分列。实例序 = ``resolve_instances`` 的**解析序**（确定性；定义见
    `03` §4「技能描述模型」的「技能定义 / 实例 / 派发的冻结面」表「链序 / 优先级」行）。
    """
    offers: list[RejudgeOffer] = []
    for instance in resolve_instances(state):
        definition = instance.definition
        if instance.owner != seat or not definition.rejudge_capable:
            continue
        offers.append(
            RejudgeOffer(
                skill_id=instance.skill_id,
                zones=definition.rejudge_zones,
                color=definition.rejudge_card_color,
                chooser=definition.rejudge_chooser,
                sources=definition.rejudge_sources,
            )
        )
    return tuple(offers)


def rejudge_original_to(
    state: GameState, seat: int, skill_id: str, *, from_deck: bool = False
) -> RejudgeOriginal:
    """``seat`` 用 ``skill_id`` 改判时，被换下的原判定牌去哪（票 02；缺省 = 弃牌堆）。

    判据只在技能声明上（:attr:`~sgs.skills.catalog.SkillDef.rejudge_original_to`）：引擎
    按改判动作自带的 ``skill_id`` 现查，不写死任何技能 id，也不按"哪个座位"特判。
    查不到（构造局面 / 已失去技能）时退回 ``DISCARD``——那是规则 §11.3 的缺省一档（代替）。

    ``from_deck=True`` = 这一张是**观看的牌堆顶**（``DECK_TOP`` 来源）⇒ 读另一条声明
    :attr:`~sgs.skills.catalog.SkillDef.rejudge_original_to_deck_top`（用户 2026-12-06 裁定：
    谋诸葛瑾【缓释】用牌堆顶替换 ⇒ 原判定牌进弃牌堆；用手牌替换 ⇒ 进自己手牌）。
    """
    for instance in resolve_instances(state, include_suppressed=True):
        if instance.owner == seat and instance.skill_id == skill_id:
            if from_deck:
                return instance.definition.rejudge_original_to_deck_top
            return instance.definition.rejudge_original_to
    return RejudgeOriginal.DISCARD


def rejudge_card_zones(state: GameState, seat: int) -> tuple[Zone, ...]:
    """``seat`` 的改判窗口**可以打出哪些区的牌**（M6 票 14；缺省一张手牌）。

    与 :func:`rejudge_capable_seats` 读**同一批存活实例**、同一批定义字段，只是这里取
    :attr:`~sgs.skills.catalog.SkillDef.rejudge_zones` 的并集：标准【鬼才】（§九 L958）
    "打出一张**手牌**" ⇒ ``(HAND,)``；界【鬼才】（§十九 L2037）"打出**一张牌**" ⇒
    ``(HAND, EQUIP)``。多个改判实例并存时取并集（能力只增不减的一个座位不会因此变窄）。

    该座位没有改判能力时不构造窗口（:func:`rejudge_capable_seats` 已先过滤），此处的
    缺省 ``(HAND,)`` 只是"没有定义可读"的安全港，不是一条可用性判断。
    """
    zones: list[Zone] = []
    for instance in resolve_instances(state):
        if instance.owner != seat or not instance.definition.rejudge_capable:
            continue
        for zone in instance.definition.rejudge_zones:
            if zone not in zones:
                zones.append(zone)
    return tuple(zones) or (Zone.HAND,)


# ---------------------------------------------------------------------------
# 整肃的座位级读口（huangfusong 票 03；zhujun 票 02 起任务住**标记**）
#
# 引擎的两个记账点（``Engine.start_use`` / ``Engine.move_in_frame``）与回合末清理**只许
# import 本包**（`tests/test_source_discipline.py` 的"引擎侧不深入 skills 子模块"）⇒ 三个
# 函数在这里转出，实现住 :mod:`sgs.skills.zhengsu`。
#
# 旧版转出的 ``clear_zhengsu(player)``（清两个座位字段）随字段一起删除：任务的寿命就是
# 标记的寿命，回合末由 ``Engine._clear_turn_effects`` 逐枚 ``remove_marker`` 清（要读那一枚
# 标记的 name / source_seat / source_skill_id）⇒ 转出的是**读口** :func:`zhengsu_markers`。
# ---------------------------------------------------------------------------
from .zhengsu import (  # noqa: E402  （末尾 re-export 是刻意的）
    impossible as zhengsu_impossible,
    note_discard as zhengsu_note_discard,
    note_use as zhengsu_note_use,
    zhengsu_markers,
)
# 魔·魔曹植（mo-caozhi 票 01 / FW04 / FW05）：接入层的座位标签「式微：X/7」读
# `mo_shiwei_progress`（三段进度位，住技能实例的 `skill_state`），**必须**经本入口导出
# ——`tools/sgs_web/` 不许深层导入引擎实现（`tests/test_dod_m4.py`）。先例 =
# `hero_sp12` 的 `qianchong_chosen_type` / `shangjian_lost_count`。
from .hero_mo_caozhi import (  # noqa: E402  （末尾 re-export 是刻意的）
    MO_CHOULI_VOICE_ID,
    MO_SHIWEI,
    MO_SHULI,
    MO_WEIQING,
    MO_YOUSIJING,
    MO_YOUSIJING_VOICE_ID,
    mo_shiwei_progress,
)
# yijiang-2015-caorui 票 01：一将成名-2015·曹叡【恢拓】/【明鉴】/【兴衰】的 id（读数面在
# 各测试与接入层都经本包入口取，不深层 import 技能模块）。
from .hero_yijiang_2015 import (  # noqa: E402  （末尾 re-export 是刻意的）
    CAORUI as CAORUI_HERO_ID,
    HUITUO,
    MINGJIAN,
    MINGJIAN_MARK,
    MINGJIAN_MARK_EFFECT,
    XINGSHUAI,
    XINGSHUAI_MARK,
    XINGSHUAI_MARK_EFFECT,
)

__all__ += (
    "MO_CHOULI_VOICE_ID",
    "MO_YOUSIJING",
    "MO_YOUSIJING_VOICE_ID",
    "MO_SHIWEI",
    "MO_SHULI",
    "MO_WEIQING",
    "mo_shiwei_progress",
    "zhengsu_impossible",
    "zhengsu_markers",
    "zhengsu_note_discard",
    "zhengsu_note_use",
    "CAORUI_HERO_ID",
    "HUITUO",
    "MINGJIAN",
    "MINGJIAN_MARK",
    "MINGJIAN_MARK_EFFECT",
    "XINGSHUAI",
    "XINGSHUAI_MARK",
    "XINGSHUAI_MARK_EFFECT",
)

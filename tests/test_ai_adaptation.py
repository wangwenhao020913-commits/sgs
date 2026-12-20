r"""AI 适配契约（票 17；spec §4.2 / §4.5 / §4.7）：三张登记表的机械面。

契约正文（两套 checklist + 三张表的读法）住 `docs/agents/ai-adaptation.md`；本文件只核
**机械面**——能进仓门禁的只有代码侧断言，"信息通道变没变"这类声明留在票面上。

三条断言，各带一个合成反例（删字段 / 删条目 / 注入非法键必须变红）：

1. **选路表键集**：``set(_SCORERS) == set(QueryKind)``。``heuristic`` 的 docstring 早就
   宣称"键集恰等于 ``QueryKind``，由测试钉住"——本条兑现它（此前只有运行期 ``KeyError``）。
2. **AI 读点表**：``PlayerView`` / ``PlayerPublic`` / 每类询问的**全部** ``model_fields``
   都有登记（读 / 不读 + 一句理由），**含** ``exclude=True`` 的派生面。漏登即红。
3. **``Mode`` 表**：``set(表) == set(Mode)``；每个模式四个格子（关系 / 胜负 / 步骤表 /
   投影）；登记为实现的站点用**字符串引用 + importlib** 解析到可调用者，「不适用」的格子
   必须带一句理由。

**机械面与非机械面的分工**：这里只核"有没有登记 / 能不能解析"。"读 / 不读"这一列本身是
人读的声明——机械面挡不住刻意写假的条目，但**漏登一个新字段一定会红**，逼出那一句裁定。
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Any, get_args

from pydantic import BaseModel

from sgs.agents import heuristic
from sgs.data import MODE_SITE_SLOTS, MODE_SITES, Identity, Mode
from sgs.engine import Engine
from sgs.engine.steps import build_steps
from sgs.state import FrameKind, PlayerPublic, PlayerView, Query, project

from support import PassPlayer

ReadPoint = tuple[bool, str]
ReadTable = Mapping[str, Mapping[str, ReadPoint]]

SHARED_BUCKET = "Query"
"""询问**公共面**的登记桶：``_QueryBase`` 的字段 + 每个子类各自声明的 ``kind``。

只收"每个询问子类都有"的字段（九类的 ``model_fields`` 交集）——否则"给这一类的这个字段
做决定"就会被一条共用条目悄悄绕过去。
"""


# ---------------------------------------------------------------------------
# 协议面：类清单与字段一律从协议里枚举，不另抄一份
# ---------------------------------------------------------------------------


def _query_classes() -> tuple[type[BaseModel], ...]:
    """``Query`` 联合体的全部成员（新加一类询问 ⇒ 自动进入本文件的枚举）。"""
    return tuple(get_args(get_args(Query)[0]))


def _models() -> tuple[type[BaseModel], ...]:
    return (PlayerView, PlayerPublic, *_query_classes())


def _shared_query_fields() -> frozenset[str]:
    common: set[str] | None = None
    for cls in _query_classes():
        fields = set(cls.model_fields)
        common = fields if common is None else common & fields
    return frozenset(common or ())


def _concrete_buckets() -> tuple[str, ...]:
    return ("PlayerView", "PlayerPublic", *(cls.__name__ for cls in _query_classes()))


def _is_query(model: type[BaseModel]) -> bool:
    return model in _query_classes()


# ---------------------------------------------------------------------------
# 断言 1：选路表键集恰等于 QueryKind
# ---------------------------------------------------------------------------


def _scorer_key_gaps(table: Mapping[Any, Any]) -> tuple[frozenset[Any], frozenset[Any]]:
    """``(缺的 kind, 多出来的键)``；两个都空 = 键集相等。"""
    keys = frozenset(table)
    kinds = frozenset(heuristic.QueryKind)
    return kinds - keys, keys - kinds


def test_every_query_kind_has_a_scorer():
    missing, extra = _scorer_key_gaps(heuristic._SCORERS)

    assert not missing, f"这些 QueryKind 没有 scorer（新增询问必须同票交打分分支）：{sorted(map(str, missing))}"
    assert not extra, f"_SCORERS 里有 QueryKind 之外的键：{sorted(map(str, extra))}"


def test_every_scorer_is_callable():
    for kind, scorer in heuristic._SCORERS.items():
        assert callable(scorer), f"{kind} 的 scorer 不可调用：{scorer!r}"


def test_removing_one_scorer_goes_red():
    """合成反例：删一条分支，键集断言必须变红（防"表恰好空转通过"）。"""
    doctored = {k: v for k, v in heuristic._SCORERS.items() if k is not heuristic.QueryKind.ARRANGE}

    missing, _ = _scorer_key_gaps(doctored)

    assert missing == frozenset({heuristic.QueryKind.ARRANGE})


def test_injecting_an_unknown_kind_goes_red():
    """合成反例：注入一个不存在的 kind，键集断言必须变红。"""
    doctored = {**heuristic._SCORERS, "NOT_A_QUERY_KIND": lambda query, action: 0.0}

    _, extra = _scorer_key_gaps(doctored)

    assert extra == frozenset({"NOT_A_QUERY_KIND"})


# ---------------------------------------------------------------------------
# 断言 2：AI 读点表覆盖全部字段
# ---------------------------------------------------------------------------


def _read_point_gaps(table: ReadTable) -> list[str]:
    """读点表的全部缺口（空列表 = 通过）。

    五条规则：① 桶名必须是协议里的模型或共用桶；② 共用桶只收九类询问的交集；
    ③ 每个字段都必须在**它所属的那一类**（或询问的共用桶）里登记；④ 登记不得是幽灵字段
    （类上不存在）也不得两处重复；⑤ 每条的读标记是 ``bool``、理由非空。
    """
    gaps: list[str] = []
    concrete = _concrete_buckets()
    known = {SHARED_BUCKET, *concrete}
    for bucket in sorted(table):
        if bucket not in known:
            gaps.append(f"登记桶 {bucket!r} 不是协议里的模型")

    shared_fields = _shared_query_fields()
    shared_table = table.get(SHARED_BUCKET, {})
    for field in sorted(set(shared_table) - shared_fields):
        gaps.append(f"{SHARED_BUCKET}.{field} 不是每个询问子类都有的字段（共用桶只收交集）")

    for model in _models():
        name = model.__name__
        own = table.get(name, {})
        covered = set(own)
        if _is_query(model):
            covered |= set(shared_table)
        for field in model.model_fields:
            if field not in covered:
                gaps.append(f"{name}.{field} 没有登记（漏登即红）")
        for field in sorted(set(own) - set(model.model_fields)):
            gaps.append(f"{name}.{field} 不是 {name} 的字段（幽灵登记）")
        if _is_query(model):
            for field in sorted(set(own) & set(shared_table)):
                gaps.append(f"{name}.{field} 与共用桶重复登记（同一决定只登记一次）")

    buckets: dict[str, Mapping[str, ReadPoint]] = {SHARED_BUCKET: shared_table}
    buckets.update({name: table.get(name, {}) for name in concrete})
    for bucket, entries in sorted(buckets.items()):
        for field, entry in sorted(entries.items()):
            point = f"{bucket}.{field}"
            if not (isinstance(entry, tuple) and len(entry) == 2):
                gaps.append(f"{point} 的登记不是 (读?, 理由) 二元组：{entry!r}")
                continue
            read, reason = entry
            if not isinstance(read, bool):
                gaps.append(f"{point} 的读标记不是 bool：{read!r}")
            if not str(reason).strip():
                gaps.append(f"{point} 的理由是空的（每个字段都要一句理由）")
    return gaps


def _covered_fields() -> list[str]:
    """表**实际覆盖**到的字段实例（``类.字段``），供覆盖元断言使用。

    判据读的是**表**而不是协议的字段交集：表要是空了/退化了，这里必须跟着塌下去，否则
    "≥40 个字段"的元断言就成了自证。
    """
    covered: list[str] = []
    shared = set(heuristic._AI_READ_POINTS.get(SHARED_BUCKET, {}))
    for model in _models():
        name = model.__name__
        own = set(heuristic._AI_READ_POINTS.get(name, {}))
        for field in model.model_fields:
            if field in own or (_is_query(model) and field in shared):
                covered.append(f"{name}.{field}")
    return covered


def _with_changes(
    table: Mapping[Any, Mapping[str, Any]], changes: Mapping[Any, Any]
) -> dict[Any, Any]:
    """复制一份登记表并施加改动（``None`` 值 = 删掉那一格）；合成反例用，不碰真表。"""
    copied: dict[Any, dict[str, Any]] = {key: dict(entries) for key, entries in table.items()}
    for key, entries in changes.items():
        target = copied.setdefault(key, {})
        for name, entry in entries.items():
            if entry is None:
                target.pop(name, None)
            else:
                target[name] = entry
    return copied


def _doctored(**changes: Mapping[str, Any]) -> dict[str, dict[str, ReadPoint]]:
    return _with_changes(heuristic._AI_READ_POINTS, changes)


def test_the_read_table_covers_every_field_of_every_query():
    gaps = _read_point_gaps(heuristic._AI_READ_POINTS)

    assert not gaps, "AI 读点表有缺口：\n" + "\n".join(gaps)


def test_the_enumeration_really_reached_the_protocol():
    """覆盖元断言：枚举没扫到东西时，"全覆盖"会空转通过。"""
    covered = _covered_fields()
    excluded = [
        f"{model.__name__}.{name}"
        for model in _models()
        for name, field in model.model_fields.items()
        if field.exclude
    ]

    assert len(covered) >= 40, f"只覆盖了 {len(covered)} 个字段；枚举目标可能指错了"
    assert excluded, "state 协议里找不到 exclude=True 的派生面？枚举目标可能指错了"
    missing = sorted(set(excluded) - set(covered))
    assert not missing, f"exclude=True 的派生面没进读点表：{missing}"


def test_forgetting_one_field_registration_goes_red():
    """合成反例：删掉一条登记，覆盖检查必须变红。"""
    gaps = _read_point_gaps(_doctored(PlayerPublic={"identity": None}))

    assert any("PlayerPublic.identity" in gap for gap in gaps), gaps


def test_registering_a_ghost_field_goes_red():
    """合成反例：登记一个协议里不存在的字段，必须变红（防"多写一行也算登记"）。"""
    gaps = _read_point_gaps(_doctored(PlayerView={"no_such_field": (True, "幽灵")}))

    assert any("PlayerView.no_such_field" in gap for gap in gaps), gaps


def test_an_empty_read_point_reason_goes_red():
    """合成反例：理由留空必须变红（"读 / 不读"要能被人复核，理由就是那一句）。"""
    gaps = _read_point_gaps(_doctored(PlayerView={"seat": (True, "   ")}))

    assert any("PlayerView.seat" in gap and "理由" in gap for gap in gaps), gaps


def test_a_shared_entry_for_a_single_class_field_goes_red():
    """合成反例：把只属于一类的字段塞进共用桶，必须变红。"""
    gaps = _read_point_gaps(_doctored(Query={"dying": (True, "只有桃询问有")}))

    assert any(f"{SHARED_BUCKET}.dying" in gap for gap in gaps), gaps


# ---------------------------------------------------------------------------
# 断言 2′：询问的序列化面 = 冻结报文（票 01 的 Q6=B）
# ---------------------------------------------------------------------------


def test_the_skill_activation_query_keeps_its_frozen_serialized_face():
    """票 01（Q6=B）：本轮候选清单是**本地面**，``SkillActivationQuery`` 的序列化面一个字段
    都不加。

    15 份录像逐字节带着这张询问的报文（``min_picks`` / ``max_picks`` / ``slots`` 一类冻结
    字段）。本条把「哪些字段不进记录流」钉成**字段级**判据：``exclude=True`` 的名单变了
    就红——新加的本地面（``skill_ids`` / ``activation_preactivations``）也必须在名单里，
    否则 47 条金录像立刻变红（那是 ``tools/check_goldens.sh`` 的另一半判据）。
    """
    from sgs.state import SkillActivationQuery

    excluded = {
        name for name, field in SkillActivationQuery.model_fields.items() if field.exclude
    }
    assert excluded == {
        "transform_preactivations",
        "transform_actions",
        "preactivation",
        "skill_ids",
        "activation_preactivations",
        # bingshi-shi-lusu 票 05：这一问归哪条技能（**全限定** id）在提问那一刻定格；
        # `exclude=True` ⇒ 不进记录流（旧录像没有它，接入层按旧判据兜底）。
        "ask_skill",
    }, (
        "SkillActivationQuery 的 exclude=True 字段集变了：这正是「不进记录流」的那份名单；"
        "加一个进记录流的字段 = 15 份录像 / 47 条金录像一起变红"
    )
    # ``revealed`` 没有字段级 exclude，但序列化器在**为空**时把它整键删掉（``_QueryBase``
    # 的 ``_serialize``），故恒定落盘的字段集要把它单列出去。
    serialized = {
        name
        for name, field in SkillActivationQuery.model_fields.items()
        if not field.exclude and name != "revealed"
    }
    assert serialized == {
        "kind",
        "seq",
        "actor",
        "timing",
        "prompt",
        "legal_actions",
        "view",
        "skill_id",
        "optional",
        "min_picks",
        "max_picks",
        "slots",
    }, "冻结报文的字段集（票 01 前后逐字相同）"


# ---------------------------------------------------------------------------
# 断言 2″：要牌窗口的闭集 = 代码侧登记表（yijiang-2014-round2 票 16 / E2）
# ---------------------------------------------------------------------------


def test_the_card_request_windows_are_registered_without_touching_the_query_face():
    """票 16 把「需要 / 可以使用或打出」的窗口收成 ``CARD_REQUEST_WINDOWS``（代码侧登记表）。

    对 AI 适配来说这是**一条加法**：AI 看见这些窗口的通道仍然只有 ``RespondQuery`` 的
    ``cause`` / ``required``（候选面在 ``legal_actions`` 里），登记表**不新增询问字段**、
    也不新增读点。于是本机制的 AI 适配面 = 两条闭集 + 一条读点登记：

    1. ``WindowCause`` 的值集不变——它**直接落盘**（录像字节），也是 ``_score_respond``
       的分支键；新加一扇窗口必须是一次有意的裁定（AI 打分口径 + 金录像一起变红），
       所以不能在技能代码里顺手塞一个新成员；
    2. ``RespondQuery`` 的字段集不变——把"这扇窗口谁可以参与 / 要哪张牌"做成查询字段会
       同时改 AI 读点与录像字节；登记表是**代码侧**事实，不进询问；
    3. 读点表里 ``RespondQuery`` 的四项仍在册，且 ``required`` 仍是"不读"（候选里只有
       合法的；登记表不改变这条——需要改读法时那是另一张票的裁定）。

    窗口的**站点**登记与 ``WindowCause`` 的**覆盖**在
    ``tests/test_card_request_windows.py``（全树审计）；本条只核 AI 看得见的那一面。
    """
    from sgs.state import RespondQuery, WindowCause

    assert {cause.value for cause in WindowCause} == {
        "NULLIFY",
        "BARBARIAN_INVASION",
        "ARROW_BARRAGE",
        "DUEL",
        "BORROWED_SWORD",
        "LORD_REQUEST",
        "REJUDGE",
        "LUANWU",
        "TAOXIN",
        # mou-jiangwei 票 01：谋姜维【挑衅】① 的目标二选一（Pass = 交出牌，且窗口声明
        # `distance_exempt`）⇒ 与夏侯霸的 TAOXIN **分列**（Pass 后果与文案都不同）。
        "MOU_TAOXIN",
        # mo-guanyu 票 03：陷围 / 鸷烈境②的**必须使用【杀】**窗口（`mandatory=True`，无 Pass）。
        "XIANWEI",
        "ZHELIE",
        # mo-guanyu 票 01 追补（用户 2026-12-15 报障「追杀的杀没法用武魔自选属性」）：武魔
        # 三级的追杀窗口（固定目标 + 豁免距离/次数，确认追杀之后没有 Pass，转化清单铺三种
        # 产物）。与 XIANWEI / ZHELIE 同扇 `_mandatory_slash` 窗，成因分列只为一件事：
        # 提示条要写成「武魔：请对 N 号位再使用一张【杀】」。
        "WUMO_CHASE",
    }, (
        "要牌窗口的成因闭集变了：新窗口必须先在 "
        "sgs.skills.catalog.CARD_REQUEST_WINDOWS 登记（含 AI 打分口径），"
        "这条与 tests/test_card_request_windows.py 的覆盖断言一起红"
    )

    assert set(RespondQuery.model_fields) == {
        "seq",
        "actor",
        "timing",
        "prompt",
        "legal_actions",
        "view",
        "revealed",
        "transform_preactivations",
        "transform_actions",
        "kind",
        "cause",
        "required",
        "target",
        "window_frame",
        # 票 05 的归属定格（exclude=True，不进记录流 / 不改录像字节）。
        "ask_skill",
    }, (
        "RespondQuery 的字段集变了：要牌窗口的登记表是代码侧事实，"
        "不许把它（或它的参与者标记）做成询问字段——那会同时改 AI 读点与录像字节"
    )

    read = heuristic._AI_READ_POINTS["RespondQuery"]
    assert set(read) == {"cause", "required", "target", "window_frame"}, (
        f"RespondQuery 的读点登记变了：{sorted(read)}"
    )
    assert read["cause"][0] is True, "AI 按成因分叉（无懈 / 乱武各有专项打分）"
    assert read["required"][0] is False, (
        "``required`` 仍登记为「不读」（候选里只有合法的）；要改读法请另开票裁"
    )


# ---------------------------------------------------------------------------
# 断言 2‴：纯显示票**不加** AI 读点（M7 票 23）
# ---------------------------------------------------------------------------


def test_the_battle_display_fields_added_no_ai_read_point() -> None:
    """M7 票 23（战斗三处显示 + 只读遗物列表）是**纯显示**：读点表一行都没加。

    判据是**正向**的（不是"没有漏登记"）：逐桶键集与总行数钉死。三处显示与遗物列表都是
    **网页载荷**字段（``display.pve_seat_display`` / ``projection.visible_snapshot`` 补的
    派生），不进 ``PlayerView`` / ``PlayerPublic`` / 九类询问——AI 看得见的输入一位没变。
    要动这张表（读新字段 / 新询问字段）请另开票：改表就要重评 AI 读法，别在显示票里顺手加。

    **票 23 之后的两处登记**（不是"顺手加"，都在票面裁过）：

    - ``PlayerView.processing_concealed``（ai-view 票 12）：交换 / 扣置进处理区的牌 id，
      登记为**不读**——本票只让网页展示能画牌背，``processing`` 的读点 / 守恒量一字未动；
    - ``PlayerView.public_counts`` / ``PlayerView.public_history``（ai-view 票 06）：公开面
      （聚合计数 + 最近 K 条事件）进视图，两者都登记为**不读**——本票只让视图能看见；
      定价（身份后验 / 集火）与似然表是票 07 的读法变更。
    - ``PlayerPublic.zhichi_active``（yijiang-2011-chengong-masu 票 01 Q10，用户 2026-12-04
      签「给 AI 看」）：陈宫【智迟】的生效状态进公开视图、登记为**读**（``_damage_to`` 据此
      不拿【杀】/锦囊白打）；它不改记牌守恒量，也不进记录流（``exclude=True``）。
    - ``PlayerPublic.charge_points``（zhugejin-sp-mou 票 00）：蓄力点池进公开视图、登记为
      **不读**——"付不起"由技能计划的 ``available``（引擎侧）挡住；"有没有蓄力技"是
      ``charge_capability`` 的目录查询，点数 0 区分不出来。票 00 的交待里写的是"读"，
      落地时按引擎事实改成"不读"（见票 02 的 AI 登记）。
    - ``PlayerView.deck_top``（feng-simayi 票 02，用户 2026-12-07 裁 Q3 = A「给 AI 看」）：
      牌堆顶对我可见的那几张进自见视图、登记为**读**——``_score_card_use`` 据此给"用牌堆顶
      那张"加价（它不消耗手牌）；**不进** ``_visible_card_faces`` / 守恒量（还在牌堆里，
      ``deck_count`` 已含它）。
    - ``PlayerView.borrowed_hand``（bingshi-shi-lusu 票 02）：我能如手牌般使用 / 打出的
      **别的座位的手牌**进自见视图、登记为**读**——候选池直接把它们铺进 ``legal_actions``
      （``_usable_hand`` / ``_hand_like_sources``），普通出牌打分因此就能用；牌面进
      ``_visible_card_faces``（持有者看得见 ⇒ 未知池变小），守恒量仍按来源座位的
      ``hand_count`` 计、不重复。没有载体的对局恒空。
    - ``PlayerView.variant``（ai-v18 票 01 / spec §2.2）：**建局变体**（``rule_config.pve.variant``
      的投影，``exclude=True``、不进记录流）进视图、登记为**读**——它是**斗地主修正表**唯一的
      开闸读点（只有 ``"doudizhu"`` 才算『共用修正 + 身份修正』）；身份仍读
      ``PlayerPublic.identity``，变体**不按人数推**。改 ``PlayerView.turn_seat`` 那行的读标记
      也是同一张票：斗地主修正特征读它算行动顺序（零修正时 v16 一个数都不动）。
    - ``PlayerPublic.gender`` / ``PlayerView.self_card_use_counts``（ai-neural-pilot 01a）：
      白板公开的性别与当前行动座位原始计数；均 ``exclude=True``、登记为**不读**，现有 v16
      的行为/记录流不变。它们在 01a 的 H1 兼容里另有旧测试/摘要版本适配。
    """
    table = heuristic._AI_READ_POINTS
    shape = {bucket: tuple(sorted(entries)) for bucket, entries in table.items()}

    assert shape == {
        "PlayerView": (
            "borrowed_hand",
            "deck_count",
            "deck_top",
            "discard",
            "hero_zone_cards",
            "phase",
            "players",
            "processing",
            "processing_concealed",
            "public_counts",
            "public_history",
            "seat",
            "self_card_use_counts",
            "self_hand",
            "turn_seat",
            "variant",
        ),
        "PlayerPublic": (
            "alive",
            "armor",
            "chained",
            "charge_points",
            "equip",
            "flipped",
            "gender",
            "hand_count",
            "hero",
            "hero_zone_count",
            "hp",
            "hp_max",
            "identity",
            "judge",
            "kingdom",
            "markers",
            "sealed_zones",
            "seat",
            "wine_active",
            "zhichi_active",
        ),
        "Query": (
            "actor",
            # 票 05 的归属定格：`exclude=True`、AI 不读（理由见读点表）。
            "ask_skill",
            "kind",
            "legal_actions",
            "prompt",
            "revealed",
            "seq",
            "timing",
            "transform_actions",
            "transform_preactivations",
            "view",
        ),
        "ArrangeQuery": ("structural",),
        "DistributeQuery": ("max_total", "per_seat_max", "seats", "skill_id"),
        "PlayPhaseQuery": (
            "auto_start",
            "card_preactivations",
            "designation_actions",
            "preactivations",
        ),
        "PeachQuery": ("dying",),
        "DiscardQuery": ("count",),
        "RespondQuery": ("cause", "required", "target", "window_frame"),
        "SelectCardsQuery": ("provide_type", "skill_id", "slots", "spec"),
        "SkillActivationQuery": (
            "activation_preactivations",
            "max_picks",
            "min_picks",
            "optional",
            "preactivation",
            "skill_id",
            "skill_ids",
            "slots",
        ),
        "SelectOptionQuery": (
            "disabled",
            "hero_card",
            "option_cards",
            "option_texts",
            "options",
            "prior",
            "skill_id",
        ),
        "SelectOptionsQuery": (
            "disabled",
            "max_selected",
            "min_selected",
            "option_texts",
            "options",
            "ordered",
            "skill_id",
            "structural",
        ),
    }
    # 75 = 74 + qunying 票 11 的 ``PlayPhaseQuery.auto_start``：它**不是**网页载荷字段，而是
    # 新增的询问字段（界面自动展开标记），必须登记（上一条"每个字段都要登记"同理）；
    # 登记为「不读」——AI 的复合候选仍从同一份 ``preactivations`` 填表。
    # 76 = 75 + ai-view 票 12 的 ``PlayerView.processing_concealed``：协议字段
    # （``exclude=True``、进询问），登记为「不读」——本票只给网页展示，不改打分。
    # 78 = 76 + ai-view 票 06 的 ``PlayerView.public_counts`` / ``public_history``：
    # 公开面进视图（``exclude=True``、进询问），两格都登记为「不读」——本票只让视图能看见，
    # 定价与似然表是票 07 的读法变更。
    # 79 = 78 + yijiang-2011-chengong-masu 票 01 的 ``PlayerPublic.zhichi_active``：公开事实
    # （座位卡上就画着「智迟」）、登记为「读」——`_damage_to` 据此不拿【杀】/锦囊白打。
    # 80 = 79 + bug-batch 票 13 的 ``SelectOptionsQuery.ordered``：``exclude=True`` 的询问
    # 字段（次序即语义），登记为「不读」——AI 的集合估值与结算顺序无关。
    # 81 = 80 + zhugejin-sp-mou 票 00 的 ``PlayerPublic.charge_points``：蓄力点池进公开
    # 视图（``exclude=True``、座位卡画 X/Y），登记为「不读」——付不起由技能计划挡住，
    # "有没有蓄力技"是目录查询，点数 0 区分不出来。
    # 82 = 81 + feng-simayi 票 02 的 ``PlayerView.deck_top``：牌堆顶对我可见的那几张进
    # **自见**视图（``exclude=True``），登记为「读」——`_score_card_use` 据此给"用牌堆顶
    # 那张"加价（不消耗手牌）；不进 ``_visible_card_faces``（还在牌堆里）。
    # 83 = 82 + bingshi-shi-lusu 票 02 的 ``PlayerView.borrowed_hand``：我能如手牌般使用 /
    # 打出的**别的座位手牌**进**自见**视图（``exclude=True``），登记为「读」——候选池直接
    # 把它们铺进 ``legal_actions``，牌面进 ``_visible_card_faces``；守恒量仍按来源的
    # ``hand_count`` 计。没有载体的对局恒空（金录像逐字节不变）。
    # 84 = 83 + shanbao-sunce 票 01 的 ``SelectOptionQuery.prior``：前序步骤答案
    # （``exclude=True``）登记为「读」——【英魂】的选项估值读 ``prior["seat"]``；
    # 该字段当初随孙策票落进协议却漏了本表（HEAD 上本文件红 2 条），02 顺手补登记。
    # 85 = 84 + bingshi-shi-lusu 票 05 的 ``Query.ask_skill``：这一问归哪条技能
    # （**全限定** id、``exclude=True``）在提问那一刻定格，服务接入层的文案 / 派生面用它；
    # AI 的分步策略仍按 ``skill_id`` 的短 id 前缀查表，故登记为**不读**。
    # 86 = 85 + mo-caozhi 票 01 的 ``SelectOptionQuery.option_cards``：选项 id → 牌 id
    # （界面据此把牌画成按钮）。登记为**不读**——AI 的选项估值仍按 ``action.choice`` 查
    # `_OPTION_VALUES`（与 ``option_texts`` 同一条口径）。
    # 87 = 86 + ai-v18 票 01 的 ``PlayerView.variant``：建局变体（``rule_config.pve.variant``
    # 的投影、``exclude=True``）登记为**读**——斗地主修正表唯一的开闸读点（spec §2.2）。
    # 89 = 87 + ai-neural-pilot 01a 的 PlayerPublic.gender / PlayerView.self_card_use_counts：
    # 两个研究试点公开字段（均 exclude=True）登记为**不读**，现有 v16 行为不变。
    assert sum(len(entries) for entries in table.values()) == 89, (
        "读点总行数变了：新增询问字段要先登记读点（读 / 不读都要一句理由），"
        "网页载荷字段不许进 AI 读点表"
    )

    # 合成反例：真把显示字段（如 `template_name`）登记进来就必须红——它是网页载荷键，
    # 不是协议字段；"没漏登记"与"不许长行"两条机械面同时咬住。
    gaps = _read_point_gaps(_doctored(PlayerPublic={"template_name": (True, "显示字段")}))

    assert any("PlayerPublic.template_name" in gap for gap in gaps), gaps


# ---------------------------------------------------------------------------
# 断言 3：Mode 表（每个模式四个格子，站点可解析）
# ---------------------------------------------------------------------------


def _resolve(ref: str) -> Any:
    """``"模块路径:属性路径"`` → 对象（``data`` 不反向依赖 ``engine``，故用字符串引用）。"""
    module_name, _, attribute = ref.partition(":")
    if not module_name or not attribute:
        raise ValueError(f"引用必须是 `模块:属性` 形态：{ref!r}")
    target: Any = importlib.import_module(module_name)
    for part in attribute.split("."):
        target = getattr(target, part)
    return target


def _mode_site_gaps(table: Mapping[Any, Mapping[str, Any]]) -> list[str]:
    """``Mode`` 表的全部缺口（空列表 = 通过）。"""
    gaps: list[str] = []
    for mode in sorted(Mode, key=lambda member: member.value):
        if mode not in table:
            gaps.append(f"{mode.value} 没有登记")
            continue
        cells = table[mode]
        for slot in MODE_SITE_SLOTS:
            if slot not in cells:
                gaps.append(f"{mode.value}.{slot} 没有登记")
        for slot in sorted(set(cells) - set(MODE_SITE_SLOTS)):
            gaps.append(f"{mode.value}.{slot} 不是登记的格子（只有 {'/'.join(MODE_SITE_SLOTS)}）")
        for slot in MODE_SITE_SLOTS:
            cell = cells.get(slot)
            if cell is None:
                continue
            point = f"{mode.value}.{slot}"
            if not str(cell.reason).strip():
                gaps.append(f"{point} 的理由是空的")
            if not cell.refs:
                continue
            for ref in cell.refs:
                try:
                    resolved = _resolve(ref)
                except (ImportError, AttributeError, ValueError) as error:
                    gaps.append(f"{point} 的引用 {ref!r} 解析不到：{error}")
                    continue
                if not callable(resolved):
                    gaps.append(f"{point} 的引用 {ref!r} 不是可调用者：{resolved!r}")
    for mode in sorted(set(table) - set(Mode), key=str):
        gaps.append(f"{mode} 不是 Mode 的成员（幽灵登记）")
    return gaps


def _mode_gaps_with(changes: Mapping[Any, Mapping[str, Any]]) -> list[str]:
    return _mode_site_gaps(_with_changes(MODE_SITES, changes))


def test_the_mode_table_has_every_mode_slot_and_resolvable_sites():
    """两种模式 × 四格齐全 + 每个实现站点 ``importlib`` 解析到可调用者（正反两面的正面）。"""
    gaps = _mode_site_gaps(MODE_SITES)

    assert not gaps, "Mode 表有缺口：\n" + "\n".join(gaps)


def test_the_mode_table_still_finds_implemented_sites():
    """覆盖元断言：整列退化成「不适用」时，解析断言会空转通过。"""
    implemented = [
        f"{mode.value}.{slot}"
        for mode, cells in MODE_SITES.items()
        for slot, cell in cells.items()
        if cell.refs
    ]
    steps = [ref for cells in MODE_SITES.values() for ref in cells["steps"].refs]

    assert len(implemented) >= 4, f"只登记了 {len(implemented)} 个实现站点；表可能退化成全「不适用」"
    assert steps, "步骤表一列不该是「不适用」——两种模式都要装配步骤表"


def test_dropping_a_mode_goes_red():
    """合成反例：漏登记一个模式，必须变红。"""
    table = {mode: dict(cells) for mode, cells in MODE_SITES.items()}
    table.pop(Mode.NO_IDENTITY)

    gaps = _mode_site_gaps(table)

    assert any(Mode.NO_IDENTITY.value in gap for gap in gaps), gaps


def test_dropping_a_slot_goes_red():
    """合成反例：四个格子缺一个，必须变红。"""
    gaps = _mode_gaps_with({Mode.NO_IDENTITY: {"projection": None}})

    assert any("projection" in gap for gap in gaps), gaps


def test_an_unresolvable_site_reference_goes_red():
    """合成反例：写一个解析不到的引用，必须变红（"有值"不等于"可核"）。"""
    from sgs.data import ModeSite

    gaps = _mode_gaps_with(
        {Mode.NO_IDENTITY: {"steps": ModeSite(("sgs.no_such_module:x",), "坏引用")}}
    )

    assert any("解析不到" in gap for gap in gaps), gaps


def test_an_empty_mode_site_reason_goes_red():
    """合成反例：「不适用」的格子没有理由，必须变红。"""
    from sgs.data import ModeSite

    gaps = _mode_gaps_with({Mode.NO_IDENTITY: {"relation": ModeSite((), "  ")}})

    assert any(f"{Mode.NO_IDENTITY.value}.relation" in gap for gap in gaps), gaps


# ---------------------------------------------------------------------------
# 第四张表：池**按已选收缩**的座位步 `_DYNAMIC_POOL_SEAT_STEPS`（table-ux-overhaul 票 13）
#
# 契约正文 = `docs/agents/ai-adaptation.md` §4「维护责任表」的那一行（"新的靶向座位步"）。
# 与 `_HOSTILE_SEAT_STEPS` / `_HAND_REQUIRED_SEAT_STEPS` 同姿态：表住代码里，机械面钉它
# 不是死账——每个键必须指到**真实存在、且池真的随已选收窄**的座位步。
# ---------------------------------------------------------------------------


def _dynamic_pool_state():
    """除疠的最小局面：0 = 界华佗（群），1 / 2 同属魏，3 属蜀，四人都有一张牌。

    ``_chuli_targets`` 要"有牌可弃"才进池，故每个候选座位各给一张手牌；两个魏将让
    "势力互异"这条约束真的能把池收窄一格。
    """
    from sgs.data import Kingdom, load_content_pack

    from support import SeatSpec, build_state, deck_excluding

    pack = load_content_pack(deck_profile="standard_108")
    hand = tuple(range(4))
    return build_state(
        pack=pack,
        seats=[
            SeatSpec(hand=(hand[0],), hero="jie_huatuo", kingdom=Kingdom.QUN),
            SeatSpec(hand=(hand[1],), kingdom=Kingdom.WEI),
            SeatSpec(hand=(hand[2],), kingdom=Kingdom.WEI),
            SeatSpec(hand=(hand[3],), kingdom=Kingdom.SHU),
        ],
        deck=deck_excluding(pack, *hand),
        turn_seat=0,
    )


def test_every_dynamic_pool_seat_step_is_a_real_contracting_step() -> None:
    """`_DYNAMIC_POOL_SEAT_STEPS` 的每个键都指到真步骤，且那个池**真的**随已选收窄。

    两个方向都判红（这是"技能发动了、什么都没发生"那个报障的机械面）：

    - 键指不到任何清单里的座位步（改名 / 死账）⇒ AI 的收窄永远不会发生；
    - 指到了、但那个池其实**不收缩**（登记多余）⇒ AI 白收窄一遍，把合法目标丢掉。

    新技能出现"池按已选收缩"时，把它登记进 `_DYNAMIC_POOL_SEAT_STEPS` 并跑这条：红行会
    打印到底是哪一半不成立。
    """
    from sgs.skills.active import ACTIVE_SKILLS
    from sgs.skills.catalog import CATALOG
    from sgs.skills.flow import PickSeats
    from sgs.state import step_option_key

    # 流水线的两个声明口：A 族的 `ActiveSkill.flow` 与声明级 `SkillDef.flow`（A 族在
    # `CATALOG` 里的 `SkillDef.flow` 是 `None`——清单由 `ActiveSkill.flow` 渲染）。
    flows = [
        (skill_id, definition.flow)
        for skill_id, definition in CATALOG.items()
        if definition.flow is not None
    ]
    flows.extend(
        (skill.skill_id, skill.flow)
        for skill in ACTIVE_SKILLS
        if getattr(skill, "flow", None) is not None
    )

    state = _dynamic_pool_state()
    for key in sorted(heuristic._DYNAMIC_POOL_SEAT_STEPS):
        short, _sep, step_name = str(key).partition(":")
        matches = [
            (skill_id, step)
            for skill_id, flow in flows
            if str(skill_id).rsplit(".", 1)[-1] == short
            for step in flow.steps
            if isinstance(step, PickSeats) and step.key == step_name
        ]
        assert len(matches) == 1, (
            f"{key} 没有唯一的真实座位步（找到 {len(matches)} 处）："
            f"{[skill_id for skill_id, _step in matches]}"
        )
        skill_id, step = matches[0]
        assert step_option_key(skill_id, step.key) == key
        assert callable(step.pool), f"{key} 的 pool 不是可调用档（不是「按已选收缩」的池）"
        full = tuple(step.pool(state, None, 0, ()))
        assert len(full) >= 2, f"{key} 的前提不成立：首问池只有 {full}"
        narrowed = tuple(step.pool(state, None, 0, (full[0],)))
        assert set(narrowed) < set(full), (
            f"{key} 的池**没有**随已选收窄（首问 {full}，选 {full[0]} 之后 {narrowed}）——"
            "登记多余，AI 会白丢合法目标"
        )
        assert full[0] not in narrowed, f"{key} 的池没有排除已选的 {full[0]}"


def test_the_ai_step_key_is_the_one_the_engine_writes_into_the_query() -> None:
    """AI 分组表的键 = 引擎写进 `SELECT_OPTION.skill_id` 的那个文本（**一处**拼法）。

    两侧曾经各抄一次 `f"{short}:{step}"`：引擎那份住 `skills/flow.py`、AI 那份住
    `agents/heuristic.py`。现在住 `sgs.state.step_option_key`（协议字段的形状），本断言钉
    两侧读的是同一个实现——不是"恰好现在一样"。
    """
    from types import SimpleNamespace

    from sgs.skills.flow import _flow_option_id
    from sgs.state import step_option_key

    frame = SimpleNamespace(data={"skill_id": "hero.jie_huatuo.chuli"})
    assert _flow_option_id(frame, "seat", 0, multi=False) == step_option_key(
        "hero.jie_huatuo.chuli", "seat"
    )
    assert _flow_option_id(frame, "seat", 1, multi=True) == step_option_key(
        "hero.jie_huatuo.chuli", "seat", 1
    )
    # 被动技那一档（帧里只有 `running_skill`）同样走同一个形状。
    passive = SimpleNamespace(data={"running_skill": "hero.daqiao.liuli"})
    assert _flow_option_id(passive, "seat", 0, multi=False) == "liuli:seat"


# ---------------------------------------------------------------------------
# PvE 模式的四格（M7 票 07 登记 → 票 08 接行为）：**指得到**且**引擎真的走它**
#
# 票 07 只落数据面 + 版本面，关系判定（`ALLY → (0, 1)` / `ENEMY → (1, 0)`）归票 08；当时
# 用一条 `strict` xfail 钉住"友 / 敌恒答 (0, 0)"的空窗。票 08 接上后那条标记摘掉，换成
# 正面断言——而且不能只靠 `importlib` 解析（`CODING_STANDARDS.md` 第 1 条：落点要连读取方
# 一起看，"能解析"不证明"调用方在用它"）：三条断言各走一次**真启动的引擎**：
#
# - `relation`：注册的 reader 对 `Engine.new_game` 产出的投影读出确定的友 / 敌
#   （`_initial_player` 置 `identity_visible` → `project` → `_identity_relation`）；
# - `victory`：引擎模块里的那个函数对象就是注册的 `solve_pve_outcome`，且真跑完一局的
#   终局与用它重算的答案逐项相同；
# - `steps`：`engine.steps` 就是 `build_steps(Mode.PVE)`，DEATH 帧用 `DEATH_STEPS`。
# ---------------------------------------------------------------------------


def _pve_engine(
    *,
    identities: tuple[Identity, ...] = (Identity.ALLY, Identity.ENEMY, Identity.ALLY),
    victory=None,
):
    """真开局的一局 PvE（阵营全部公开由引擎自己置真，不是测试手改）。"""
    from sgs.data import PveConfig, PveVictory, PveVictoryKind, RuleConfig, load_content_pack

    rule = RuleConfig(
        player_count=len(identities),
        mode=Mode.PVE,
        pve=PveConfig(
            identities=identities,
            principal=0,
            victory=victory or PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )
    return Engine.new_game(
        seed=20261119, rule_config=rule, pack=load_content_pack(deck_profile="standard_108")
    )


def _registered(slot: str):
    """``MODE_SITES["pve"][slot]`` 的**唯一**实现站点（解析到对象）。"""
    refs = MODE_SITES[Mode.PVE][slot].refs
    assert len(refs) == 1, f"pve.{slot} 应有唯一实现站点，实得 {refs}"
    return _resolve(refs[0])


def test_the_ai_reads_a_pve_enemy_as_an_enemy():
    """票 07 那条 `strict` xfail 的转正版：注册的 reader 在真引擎的投影上读出确定的友 / 敌。

    名字沿用票 07 的引用（它的 Answer 把这条写成"空窗标记"，票 08 摘标记后**同名转绿**），
    断言换成三条正面事实：注册的就是 AI 真正用的 `_identity_relation`、真 PvE 开局把阵营
    全部亮明、自己 / 敌座 / 友座读出 `(0,1)` / `(1,0)` / `(0,1)`。
    """
    relation = _registered("relation")
    engine = _pve_engine()
    view = project(engine.state, 0)

    assert relation is heuristic._identity_relation, "注册的就是 AI 真正用的那个 reader"
    assert all(player.identity_visible for player in engine.state.players), (
        "前提：真 PvE 开局把阵营全部亮明（票 01 §3）"
    )
    assert relation(view, 0) == (0.0, 1.0), "自己恒 (0, 1)"
    assert relation(view, 1) == (1.0, 0.0), "敌座 ⇒ 敌"
    assert relation(view, 2) == (0.0, 1.0), "友座 ⇒ 友"


def test_the_pve_victory_cell_is_the_function_the_engine_calls():
    from sgs.data import PveVictory, PveVictoryKind
    from sgs.engine import game as game_module

    victory = _registered("victory")
    assert victory is game_module.solve_pve_outcome, "引擎模块 import 的就是这个对象"

    # 存活 1 轮：三名 PassPlayer 谁都不打牌 ⇒ 轮次推进到 2 时引擎自己收兵。
    engine = _pve_engine(
        victory=PveVictory(kind=PveVictoryKind.SURVIVE_ROUNDS, rounds=1)
    )
    engine.run([PassPlayer() for _ in range(3)])

    config = engine.state.rule_config.pve
    outcome = engine.pending_outcome
    assert config is not None and engine.finished and outcome is not None
    alive = frozenset(player.seat for player in engine.state.players if player.alive)
    expected = victory(config=config, alive=alive, round_no=engine.state.round)
    assert expected is not None
    assert (outcome.side, outcome.winners, outcome.reason) == (
        expected.side,
        expected.winners,
        expected.reason,
    ), "宣布的终局 = 用同一函数在终局状态上重算的答案"
    assert engine.records[-1].kind == "game_end"


def test_the_pve_steps_cell_is_the_table_the_engine_builds():
    from sgs.engine.steps import DEATH_STEPS, IDENTITY_DEATH_STEPS

    steps = _registered("steps")
    engine = _pve_engine()

    assert steps is build_steps
    assert engine.steps == build_steps(Mode.PVE), "引擎装配的就是注册的那张表"
    assert engine.steps[FrameKind.DEATH] is DEATH_STEPS
    assert engine.steps[FrameKind.DEATH] is not IDENTITY_DEATH_STEPS

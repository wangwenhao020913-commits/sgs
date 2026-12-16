r"""技能**通用等级**的框架判据（bingshi-shi-zhonghui 票 05；用户 2026-12-06 Q15 = B）。

用户原话（逐字）：「可升级类技能在详情界面要能显示出来是几级（像觉醒技显示是否觉醒那样），
可升级技能有个通用属性“等级”，不同等级效果不同，具体没有通用模板，还是根据每个技能而定。
有的技能可以升级、降级其他技能，有的技能可以自我升级、降级，预设一个通用的升级、降级方法
即可」。故本文件的判据只覆盖**框架**那一半：

1. **声明**：``SkillDef.level_min`` / ``level_max`` 缺省 1/1；``level_max > level_min`` 才可升降；
   数据侧 ``HeroSkill.level_min/max`` 与代码侧逐值对账（只对启用的武将强制）。
2. **状态**：``Player.skill_levels`` 按座位 + 全限定技能 id 存**当前等级**，**缺键 = 1**；
   每座位一份；等级是**技能**的状态（武将牌实例 / 获得实例共用一个键）。
3. **写口**：``Engine.upgrade_skill`` / ``downgrade_skill``（同一道 clamp）——目标座位必须真
   有该实例（失效也算，失去不算），``amount <= 0`` 抛错，夹到边界时零变化、返回 ``False``；
   成功写状态并发公开的 ``skill_level_change`` delta；失去技能时等级随实例一起清掉。
4. **读口**：``sgs.skills.skill_level``（技能回调 / 投影 / 测试共用）。
5. **显示**：详情清单（``seat_skill_display``）与牌桌技能格（``build_skills``）都只在
   ``level_max > 1`` 时带 ``level`` / ``level_max`` 两个键，且两处**同源**；前端把「N级」画在
   既有的 ``.skill-life`` 徽标位上（与「已用 / 未用」「已觉醒 / 未觉醒」同一行），不新增 DOM。

**默认 1/1 ⇒ 既有技能零变化**：本文件同时钉住"全部既有定义都是 1/1"，因而既有技能 / 记录流 /
网页载荷逐字节不变。不同等级的效果**没有通用模板**（用户 Q15B 明确）：本框架只给
"这条技能现在几级"的读写口，效果由每条技能自己按 ``skill_level(...)`` 分叉。
"""

from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src", REPO_ROOT / "tests"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import (  # noqa: E402
    DataLoadError,
    hero_card_skill_id,
    load_content_pack,
    load_hero_tables,
    load_heroes,
    validate_heroes,
)
from sgs.engine import (  # noqa: E402
    Engine,
    SkillLevelChangeRecord,
    dump_journal,
    read_journal,
    record_json,
)
from sgs.skills import (  # noqa: E402
    CATALOG,
    CarrierKind,
    SkillDef,
    resolve_instances,
    skill_level,
)
from sgs.skills import catalog as catalog_module  # noqa: E402
from sgs.state import SkillLevelChangeDelta  # noqa: E402
from sgs_web.projection import (  # noqa: E402
    build_skills,
    seat_skill_display,
    visible_record,
)

from support import SeatSpec, build_state  # noqa: E402

PACK = load_content_pack(deck_profile="basic_53")
"""M1 的 53 张档：本文件只关心技能状态，不需要军争 / 身份牌。"""

LEVELABLE = "hero.fake.levelable"
"""可升级（1/2）的合成技能 id：只活在 ``CATALOG`` 的临时注入里。"""

ZERO_FLOOR = "hero.fake.zero_floor"
"""下限为 0 的可升级技能（0/2）：钉住 level_min=0 时能降到 0。"""

SUPPRESSOR = "hero.fake.suppressor"
"""施加技能失效的合成来源 id（判据只读座位级失效记录）。"""

REAL_HERO = "jie_guanyu"
"""显示判据用真武将（界关羽：【武圣】+【义绝】两条普通技，武将面数据齐全）。"""

WUSHENG = "hero.jie_guanyu.wusheng"
YIJUE = "hero.jie_guanyu.yijue"

KNOWN_UPGRADEABLE: dict[str, tuple[int, int]] = {
    "hero.shi_zhonghui.kechang": (1, 2),
    # feng-simayi 票 01：锋·司马懿【鹰视】是**三级**技能（牌面一级 / 二级 / 三级各一段），
    # 故例外区间是 1/3 而不是 1/2——本表存在意义不变（例外仍必须显式登记）。
    "hero.feng_simayi.yingshi": (1, 3),
    # sp12-zhaotong-zhaoguang 票 01：赵统赵广【翊赞】= 两级同一技能（一 / 二级由 level 表示）；
    # 2026-12-12 全量门禁抓出来的漏登记。
    "hero.zhaotong_zhaoguang.yizan": (1, 2),
    # yijiang-2011-caozhi 票 02（用户 2026-12-16 签 G1/G9）：界曹植【酒诗】= 两级同一技能
    # （1 级受伤时翻面并取一张锦囊 / 2 级把取牌搬成常驻的翻面监听）⇒ 例外区间 1/2。
    "hero.jie_caozhi_mobile.jiushi": (1, 2),
    # mo-guanyu 票 01：魔·关羽【武魔】= 四级同一技能（一至四级各一段）⇒ 例外区间 1/4。
    "hero.mo_guanyu.wumo": (1, 4),
}
"""**已登记的可升级技能**（全限定 id）。默认 1/1 是框架的铁律，例外必须**显式**登记。

`hero.shi_zhonghui.kechang` = 首个载体（bingshi-shi-zhonghui 票 08 的数据行 + 票 11 的
``SkillDef``）：它的数据半（`HeroSkill.level_min=1, level_max=2`）在票 08 落、``SkillDef``
半在票 11 落。本文件的"缺省 1/1"判据允许这张表里的技能例外，但**例外区间也显式登记**
（feng-simayi 票 01 的【鹰视】是 1/3，不是"随便什么区间都行"）——漏登记会让数据行**红**，
这正是本表存在的意义：没有技能能静默多出一个可升级面。
"""


def _definition(
    skill_id: str, *, level_min: int = 1, level_max: int = 2
) -> SkillDef:
    """一条可升级的合成技能定义（无钩子 / 无流水线：只钉状态读写口）。"""
    return SkillDef(
        skill_id=skill_id,
        locked=False,
        carrier=CarrierKind.HERO,
        level_min=level_min,
        level_max=level_max,
    )


@contextmanager
def _patched_catalog(*definitions: SkillDef):
    """临时把合成定义挂进 ``CATALOG``（与 ``tests/support/positions.py`` 同一姿态）。

    整体替换模块级 ``CATALOG`` 会让 ``resolve_instances`` 的内容键缓存整批作废；
    退出时恢复原表并再作废一次。
    """
    saved = catalog_module.CATALOG
    catalog_module.CATALOG = MappingProxyType(
        {**saved, **{definition.skill_id: definition for definition in definitions}}
    )
    try:
        yield
    finally:
        catalog_module.CATALOG = saved


@contextmanager
def _patched_projection_catalog(*definitions: SkillDef):
    """详情 / 牌桌清单读的是投影模块自己那份 ``CATALOG`` 快照（同上，临时代替）。"""
    import sgs_web.projection as projection_module

    saved = projection_module.CATALOG
    projection_module.CATALOG = MappingProxyType(
        {**saved, **{definition.skill_id: definition for definition in definitions}}
    )
    try:
        yield
    finally:
        projection_module.CATALOG = saved


def _engine(*, seats: int = 2, hero: str | None = None) -> Engine:
    """一个构造局面（首座可选带武将）；不起回合环、不派发任何时机。"""
    specs = [SeatSpec(hero=hero)] + [SeatSpec() for _ in range(seats - 1)]
    state = build_state(pack=PACK, seats=specs, deck=tuple(range(10)), turn_seat=0)
    return Engine.from_state(state, seed=1)


@contextmanager
def _levelable_engine(*definitions: SkillDef, seats: int = 2, seat: int = 0):
    """建局并把合成技能**获得**给 ``seat``，且**在注入的 CATALOG 仍生效时**交给测试。"""
    with _patched_catalog(*definitions):
        engine = _engine(seats=seats)
        for definition in definitions:
            assert engine.grant_skill(seat, definition.skill_id) is True
        yield engine


def _levels(engine: Engine, seat: int = 0) -> dict[str, int]:
    return dict(engine.state.player(seat).skill_levels)


def _upgradeable_real_definition(skill_id: str) -> SkillDef:
    """真技能的可升级副本（1/2）：保留它原有的钩子 / 声明，只把上限抬到 2。"""
    return replace(CATALOG[skill_id], level_min=1, level_max=2)


# ---------------------------------------------------------------------------
# 1. 声明：缺省 1/1，既有技能一个都不可升降
# ---------------------------------------------------------------------------


def test_defaults_are_one_and_existing_skills_are_not_upgradeable() -> None:
    """``level_min`` / ``level_max`` 缺省 1/1 ⇒ 既有技能与既有载荷**零变化**。

    判据三层：① 代码侧全部既有定义都是 1/1（升 / 降都返回 ``False``、不发 delta）；
    ② 数据侧没写 level 的既有条目读出 1/1；③ 缺键的座位读等级 = 1（不是 0）。
    """
    defaults = SkillDef("hero.fake.bare", False, CarrierKind.HERO)
    assert (defaults.level_min, defaults.level_max) == (1, 1)

    for definition in CATALOG.values():
        if definition.skill_id in KNOWN_UPGRADEABLE:
            assert (definition.level_min, definition.level_max) == KNOWN_UPGRADEABLE[
                definition.skill_id
            ], f"{definition.skill_id} 的区间与登记表不符"
            continue
        assert (definition.level_min, definition.level_max) == (1, 1), (
            f"{definition.skill_id} 的默认等级不是 1/1——没有技能能静默多出可升级面"
            "（有意的例外加进 KNOWN_UPGRADEABLE）"
        )

    engine = _engine(hero=REAL_HERO)
    assert _levels(engine) == {}, "开局的等级表是空的（缺键 = 1，不预写）"
    assert skill_level(engine.state, 0, WUSHENG) == 1, "缺键读 1（不是 0）"
    before = len(engine.records)
    assert engine.upgrade_skill(0, WUSHENG) is False, "默认 1/1 的技能不可升级"
    assert engine.downgrade_skill(0, WUSHENG) is False, "默认 1/1 的技能不可降级"
    assert len(engine.records) == before, "零变化不发 delta"

    for table in load_hero_tables():
        for hero in table.heroes:
            for skill in hero.skills:
                key = f"hero.{hero.id}.{skill.id}"
                if key in KNOWN_UPGRADEABLE:
                    assert (skill.level_min, skill.level_max) == KNOWN_UPGRADEABLE[key], (
                        f"{key} 的数据侧区间与登记表不符"
                    )
                    continue
                assert (skill.level_min, skill.level_max) == (1, 1), (
                    f"{hero.id}·{skill.id} 的数据侧等级不是缺省 1/1"
                    "（有意的例外加进 KNOWN_UPGRADEABLE）"
                )

# ---------------------------------------------------------------------------
# 2. 升 / 降：clamp、返回 False、amount 的正整数
# ---------------------------------------------------------------------------


def test_upgrade_clamps_at_level_max_and_returns_false_at_the_bound() -> None:
    """升级夹在 ``level_max``：到顶再升 = 零变化、``False``、**不发** delta。"""
    with _levelable_engine(_definition(LEVELABLE)) as engine:
        assert engine.upgrade_skill(0, LEVELABLE) is True
        assert skill_level(engine.state, 0, LEVELABLE) == 2
        assert _levels(engine) == {LEVELABLE: 2}

        before = len(engine.records)
        assert engine.upgrade_skill(0, LEVELABLE) is False, "已到 level_max：再升是零变化"
        assert engine.upgrade_skill(0, LEVELABLE, 5) is False, "跨多级也夹在 level_max"
        assert skill_level(engine.state, 0, LEVELABLE) == 2
        assert len(engine.records) == before, "零变化不发 delta"

        deltas = [
            record
            for record in engine.records
            if getattr(record, "delta_type", None) == "skill_level_change"
        ]
        assert len(deltas) == 1 and (deltas[0].before, deltas[0].after) == (1, 2)


def test_downgrade_clamps_at_level_min() -> None:
    """降级夹在 ``level_min``：level_min=1 不能降到 0；level_min=0 的技能能到 0。"""
    with _levelable_engine(
        _definition(LEVELABLE), _definition(ZERO_FLOOR, level_min=0)
    ) as engine:
        assert engine.upgrade_skill(0, LEVELABLE) is True
        assert engine.downgrade_skill(0, LEVELABLE) is True
        assert skill_level(engine.state, 0, LEVELABLE) == 1
        before = len(engine.records)
        assert engine.downgrade_skill(0, LEVELABLE) is False, "1 级不能再降（level_min=1）"
        assert skill_level(engine.state, 0, LEVELABLE) == 1
        assert len(engine.records) == before, "零变化不发 delta"

        assert engine.upgrade_skill(0, ZERO_FLOOR, 2) is True
        assert skill_level(engine.state, 0, ZERO_FLOOR) == 2
        assert engine.downgrade_skill(0, ZERO_FLOOR, 1) is True
        assert engine.downgrade_skill(0, ZERO_FLOOR, 1) is True
        assert skill_level(engine.state, 0, ZERO_FLOOR) == 0, "level_min=0 的技能可以降到 0"
        assert engine.downgrade_skill(0, ZERO_FLOOR) is False, "0 级不能降到 -1"

        with pytest.raises(ValueError):
            engine.upgrade_skill(0, LEVELABLE, 0)
        with pytest.raises(ValueError):
            engine.downgrade_skill(0, LEVELABLE, 0)


# ---------------------------------------------------------------------------
# 3. 跨座位 / 目标前提 / 失效
# ---------------------------------------------------------------------------


def test_upgrade_another_seats_skill() -> None:
    """``seat`` 可以是**任何**座位：用户要"有的技能可以升级其他技能"。

    每座位一份等级：把座位 1 的技能升到 2 级，座位 0 的同一技能不受影响（缺键 = 1）。
    """
    with _patched_catalog(_definition(LEVELABLE)):
        engine = _engine(seats=2)
        assert engine.grant_skill(1, LEVELABLE) is True
        # FrameHost / 技能回调形态（票 11 的 `host.upgrade_skill(frame, owner, KECHANG, 1)`）：
        # 帧外写状态时 frame=None，记录坐标 frame_id = 0。
        assert engine.upgrade_skill(None, 1, LEVELABLE, 1) is True

        assert engine.skill_level(1, LEVELABLE) == 2, "引擎侧转发读口与模块函数同源"
        assert skill_level(engine.state, 1, LEVELABLE) == 2
        assert skill_level(engine.state, 0, LEVELABLE) == 1, "同一技能在别的座位是另一份等级"
        assert _levels(engine, 0) == {}
        assert _levels(engine, 1) == {LEVELABLE: 2}


def test_upgrade_rejects_a_skill_the_seat_does_not_have() -> None:
    """目标座位**没有**该技能的存活实例 ⇒ ``False``、零变化、不发 delta。"""
    with _levelable_engine(_definition(LEVELABLE)) as engine:
        before = len(engine.records)

        assert engine.upgrade_skill(1, LEVELABLE) is False, "座位 1 没有这条技能"
        assert engine.downgrade_skill(1, LEVELABLE) is False
        assert engine.upgrade_skill(0, "hero.fake.no_such_skill") is False
        assert (skill_level(engine.state, 1, LEVELABLE), _levels(engine, 1)) == (1, {})
        assert len(engine.records) == before, "被拒绝的升降零变化、不发 delta"


def test_upgrade_works_while_the_skill_is_suppressed() -> None:
    """失效 ≠ 失去：被座位级失效挡住的技能**仍可**升降（等级是技能的状态）。"""
    with _levelable_engine(_definition(LEVELABLE)) as engine:
        assert engine.suppress_skills(0, SUPPRESSOR) is True
        live = {
            instance.skill_id
            for instance in resolve_instances(engine.state)
            if instance.owner == 0
        }
        assert LEVELABLE not in live, "前置：这条技能此刻真的失效（正常解析里看不到）"

        assert engine.upgrade_skill(0, LEVELABLE) is True
        assert skill_level(engine.state, 0, LEVELABLE) == 2


# ---------------------------------------------------------------------------
# 4. 失去技能 ⇒ 清等级
# ---------------------------------------------------------------------------


def test_losing_the_skill_removes_its_level() -> None:
    """失去（永久 / 可逆）走同一条 ``_skill_gone`` 后果链 ⇒ 等级随实例一起清掉。"""
    with _levelable_engine(_definition(LEVELABLE)) as engine:
        # 三参的 FrameHost 形态（frame, seat, skill_id；amount 缺省 1）也要能升。
        assert engine.upgrade_skill(None, 0, LEVELABLE) is True
        assert _levels(engine) == {LEVELABLE: 2}

        assert engine.lose_skill(0, LEVELABLE) is True
        assert _levels(engine) == {}, "永久失去技能后等级键必须消失"
        assert skill_level(engine.state, 0, LEVELABLE) == 1, "缺键回到 1"
        # 永久失去 ⇒ 实例不再产出，故升降仍被拒绝（不是"从 1 级重来一条"）。
        assert engine.upgrade_skill(0, LEVELABLE) is False

    with _levelable_engine(_definition(LEVELABLE)) as fresh:
        assert fresh.upgrade_skill(0, LEVELABLE) is True
        assert fresh.revoke_skill(0, LEVELABLE) is True, "可逆失去（左慈换化身那档）"
        assert _levels(fresh) == {}, "可逆失去同样清等级（共用后果链）"
        assert fresh.grant_skill(0, LEVELABLE) is True
        assert skill_level(fresh.state, 0, LEVELABLE) == 1, "再获得从 1 级起算"


# ---------------------------------------------------------------------------
# 5. 变化事实：公开 + 记录流可重建
# ---------------------------------------------------------------------------


def test_skill_level_change_is_public_and_replays(tmp_path: Path) -> None:
    """``skill_level_change`` 是**公开**事实，且记录流的 delta 序列能重建等级表。

    判据：① 记录类型是 ``SkillLevelChangeRecord``（``wrap_delta`` 的成员，``read_journal``
    认得）；② ``before`` / ``after`` 足够重建（不需要另存 amount）；③ journal 往返后按
    delta 序列折叠出的等级表 == 引擎状态里的 ``Player.skill_levels``。
    """
    with _levelable_engine(_definition(LEVELABLE)) as engine:
        assert engine.upgrade_skill(0, LEVELABLE) is True
        assert engine.downgrade_skill(0, LEVELABLE) is True
        assert engine.upgrade_skill(0, LEVELABLE) is True

        deltas = [
            record
            for record in engine.records
            if getattr(record, "delta_type", None) == "skill_level_change"
        ]
        assert [type(record) for record in deltas] == [SkillLevelChangeRecord] * 3
        assert [(record.before, record.after) for record in deltas] == [
            (1, 2),
            (2, 1),
            (1, 2),
        ]
        assert all(
            record.seat == 0 and record.skill_id == LEVELABLE for record in deltas
        )

        reconstructed: dict[str, int] = {}
        for record in deltas:
            reconstructed[record.skill_id] = record.after
        assert reconstructed == _levels(engine), "delta 序列必须能重建 Player.skill_levels"

        path = tmp_path / "journal.jsonl"
        path.write_text(dump_journal(engine.records), encoding="utf-8")
        replayed = read_journal(path)
        folded: dict[str, int] = {}
        for record in replayed:
            if getattr(record, "delta_type", None) == "skill_level_change":
                folded[record.skill_id] = record.after
        assert folded == _levels(engine), "journal 往返后的 delta 序列同样重建等级表"

        raw = json.loads(record_json(deltas[0]))
        assert raw["delta_type"] == "skill_level_change"
        assert (raw["seat"], raw["skill_id"], raw["before"], raw["after"]) == (
            0,
            LEVELABLE,
            1,
            2,
        )


def test_skill_level_change_delta_does_not_leak_hidden_state() -> None:
    """公开事实：载荷只有座位 + 技能 id + 前后等级，没有可裁的隐藏面。

    与 ``tests/test_m5_no_leak.py`` 的逐类登记同源：那张表把本类型登记成
    ``_delta_records()`` 的一行，这里再钉一次下发面 —— 任何查看者（含非持有者）拿到的
    载荷与原记录逐字节相同。
    """
    record = SkillLevelChangeRecord(
        seq=901,
        frame_id=0,
        depth=0,
        seat=1,
        skill_id=LEVELABLE,
        before=1,
        after=2,
    )
    raw = json.loads(record_json(record))
    assert set(raw) == {
        "kind",
        "seq",
        "frame_id",
        "depth",
        "delta_type",
        "seat",
        "skill_id",
        "before",
        "after",
    }, f"技能等级变化的载荷形状变了：{sorted(raw)}"

    for viewer in (0, 1, None):
        payload = visible_record(record, viewer=viewer)
        assert payload == raw, f"技能等级是公开事实，viewer={viewer} 不该被裁剪"
    text = json.dumps([visible_record(record, viewer=0)], ensure_ascii=False)
    for hidden_key in ('"cards"', '"identity"', '"card_id"', '"hand"'):
        assert hidden_key not in text, f"等级载荷里混入了隐藏面字段：{hidden_key}"

    delta = SkillLevelChangeDelta(seat=1, skill_id=LEVELABLE, before=1, after=2)
    assert delta.delta_type == "skill_level_change"


# ---------------------------------------------------------------------------
# 6. 显示：详情清单 / 牌桌技能格同源，只有可升级技能带等级键
# ---------------------------------------------------------------------------


def _display_session(engine: Engine) -> SimpleNamespace:
    """``seat_skill_display`` / ``build_skills`` 只需要引擎（与 test_web.py 同姿态）。"""
    return SimpleNamespace(engine=engine, pending=None)


def test_hero_detail_shows_a_level_badge_only_for_upgradeable_skills() -> None:
    """详情「N级」徽标只在 ``level_max > 1`` 时下发；普通技能载荷逐字节不变。

    载荷判据（``seat_skill_display``）+ 源码判据（``hero-detail.js:detailSkillLifecycle``
    复用既有 ``.skill-life`` 徽标位、不新增 DOM）+ 配色（``style.css`` 的
    ``.skill-life.level``）。
    """
    definition = _upgradeable_real_definition(WUSHENG)
    with _patched_catalog(definition), _patched_projection_catalog(definition):
        engine = _engine(hero=REAL_HERO)
        session = _display_session(engine)
        before = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}

        assert (before[WUSHENG]["level"], before[WUSHENG]["level_max"]) == (1, 2), (
            "可升级技能从 1 级起就带 level / level_max（用户要的是「现在是几级」）"
        )
        assert set(before[YIJUE]).isdisjoint({"level", "level_max"}), (
            "不可升级的普通技能一个等级键都不许多（既有载荷逐字节不变）"
        )

        assert engine.upgrade_skill(0, WUSHENG) is True
        after = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
        assert (after[WUSHENG]["level"], after[WUSHENG]["level_max"]) == (2, 2)
        assert set(after[YIJUE]).isdisjoint({"level", "level_max"})

    detail_js = (REPO_ROOT / "tools" / "sgs_web" / "static" / "hero-detail.js").read_text(
        encoding="utf-8"
    )
    start = detail_js.index("function detailSkillLifecycle(")
    lifecycle = detail_js[start : detail_js.index("\n}", start) + 2]
    assert "Number(skill.level_max) > 1" in lifecycle, (
        f"前端只对可升级技能出徽标：{lifecycle}"
    )
    assert "Number(skill.level) || 1" in lifecycle, "缺 level 按 1 级（旧载荷不发等级）"
    assert '"level"' in lifecycle and "级" in lifecycle, "徽标 key = level、文案 =「N级」"
    assert detail_js.count("`skill-life ${life.key}`") == 1, (
        "复用既有 .skill-life 徽标位（与「已用/未用」「已觉醒/未觉醒」同一行，不新增 DOM）"
    )
    style = (REPO_ROOT / "tools" / "sgs_web" / "static" / "battle-ui.css").read_text(
        encoding="utf-8"
    )
    assert ".skill-life.level" in style, (
        "等级徽标要有自己的配色（与 .awakened / .limited-used 同组，就在它们旁边）"
    )


def test_build_skills_and_seat_skill_display_agree_on_level() -> None:
    """两处清单（详情 / 牌桌技能格）读**同一份** ``_skill_entry`` ⇒ 等级逐值相同。"""
    definition = _upgradeable_real_definition(WUSHENG)
    with _patched_catalog(definition), _patched_projection_catalog(definition):
        engine = _engine(hero=REAL_HERO)
        assert engine.upgrade_skill(0, WUSHENG) is True
        session = _display_session(engine)

        detail = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
        board = {entry["skill_id"]: entry for entry in build_skills(session, 0)}
        for skill_id in (WUSHENG, YIJUE):
            assert (
                detail[skill_id].get("level"),
                detail[skill_id].get("level_max"),
            ) == (
                board[skill_id].get("level"),
                board[skill_id].get("level_max"),
            ), f"{skill_id} 的两处清单等级漂了"
        assert (detail[WUSHENG]["level"], board[WUSHENG]["level"]) == (2, 2)
        assert board[YIJUE].get("level") is None


# ---------------------------------------------------------------------------
# 7. 数据 ↔ 代码两半对账
# ---------------------------------------------------------------------------


def test_data_and_code_level_fields_match_for_enabled_heroes() -> None:
    """数据侧 ``HeroSkill.level_min/max`` 与 ``SkillDef`` 逐值相同（只对启用武将强制）。

    三段判据：① 真实武将表里每条已启用武将的技能，数据读出的 level 与 CATALOG 定义一致；
    ② 结构判据 ``0 <= level_min <= level_max`` 对**所有**武将都查（含 disabled——"不静默错"）；
    ③ 启用武将上"数据 1/2、代码 1/1"是**语义错误**（``heroes.level_mismatch``，消息点名
    ``skills[*].level_min/max``），而对 disabled 武将不报错（同 ``charge`` 的条件化姿态）。
    """
    for table in load_hero_tables():
        for hero in table.heroes:
            if not hero.enabled:
                continue
            for skill in hero.skills:
                definition = CATALOG[hero_card_skill_id(hero, skill)]
                assert (skill.level_min, skill.level_max) == (
                    definition.level_min,
                    definition.level_max,
                ), f"{hero.id}·{skill.id} 的数据 / 代码等级不一致"

    raw = load_heroes().model_dump(mode="json")
    caocao = raw["heroes"][[hero["id"] for hero in raw["heroes"]].index("caocao")]
    caocao["enabled"] = True
    caocao["skills"][0]["level_min"] = 2
    caocao["skills"][0]["level_max"] = 1
    with pytest.raises(DataLoadError) as excinfo:
        validate_heroes(raw, file="heroes.standard.json")
    assert "level_min" in str(excinfo.value) or "level_max" in str(excinfo.value), (
        f"结构判据要报出等级字段：{excinfo.value}"
    )

    caocao["skills"][0]["level_min"] = 1
    caocao["skills"][0]["level_max"] = 2
    with pytest.raises(DataLoadError) as mismatch:
        validate_heroes(raw, file="heroes.standard.json")
    errors = mismatch.value.errors
    assert [error.rule_id for error in errors] == ["heroes.level_mismatch"], (
        f"启用武将的数据 1/2 与代码 1/1 不一致必须恰好报这条：{errors}"
    )
    assert "level_min" in errors[0].loc or "level_min" in errors[0].expected, (
        f"错误消息要点名 skills[*].level_min/max：{errors[0]}"
    )

    caocao["enabled"] = False
    table = validate_heroes(raw, file="heroes.standard.json")
    assert table.by_id("caocao").skills[0].level_max == 2, (
        "disabled 武将只查结构、不查与代码的两半对账（与 charge 同姿态）"
    )

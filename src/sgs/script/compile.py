"""房间编译：``Room → 一局能起的 PvE`` + **进入节点 = 一次抽完**（M7 票 17）。

依据 **票 03 §3（座位 / 敌人来源 / 胜负 / 全局技能 / 大节曲线）**、**票 03 §5（子流）**
与 **票 04 §0 纪律 2（进入节点时把该节点的随机一次抽完）**。

两个入口共用一条随机流水线：

:func:`compile_battle`
    ``Room → PveConfig``。座位表（主角恒 0 号 / ``allies`` 0~2 / ``enemies`` 1~4 / **有兵时
    末尾追加一个 ally 的「兵」座位**）、阵营、保护对象、胜负、Boss 座位、授予（出战技能 +
    遗物 + 每个 AI 座位的模板技能 + 兵的技能）、副本全局技能的缩放**全部落进 header**——同一份
    快照 + 同 seed 因此能自证出同一局。它同时抽出这一场的**种子**（``script.battle:<节点>`` 的
    第一个数）。

:func:`enter_node`
    ``节点 → RunState``：每个房间种类各自的随机**一次抽完**并物化进 ``pending.spec``，节点内
    不再取随机；抽到的事件同时记进 ``seen_events``（同一份 run、同一次落盘）。进入前先算
    可到达集（:func:`sgs.script.available_next`）：算不出来就抛票 16 的那个错误
    （:class:`~sgs.script.DeadEndError` / :class:`~sgs.script.ScriptError`），绝不静默软锁。
    **问号池抽空**（事件与战斗都没得抽）时节点不进 ``pending``：直接发
    :data:`sgs.script.rewards.EMPTY_POOL_COINS` 并就地标完成（M8 票 03 的铜钱分支）。

四条读法（票面没写死，本模块按此口径钉住，见票 17 的 ``## Answer``）：

1. **``<节点>`` = 进度键** ``"<layer_id>/<node_id>"``（与 ``pending.node_id`` 同形）：
   节点 id 是层内编号，两层各有 ``n1`` 是常态，用进度键才让子流在整轮里唯一。
2. **模板随机技能只抽一次**：``random.count`` 先抽个数，再在同一
   ``script.enemy:<节点>:<座位>`` 上**按条目加权无放回**抽技能（池里的重复 id = 权重），
   抽出的结果按 id 去重、并排除该座位自己的初始技能；``<座位>`` 是 **PveConfig 的绝对
   座位号**（0 号恒为主角）。
3. **大节曲线只缩放敌方**：``Layer.default_scaling`` 没有 ``side`` 字段，而它的用途是
   "越往后越强"（票 03 §3）⇒ 落到敌方；房间写了 ``global_skills`` 就**覆盖**它（不是
   相加），与票 03 §3 的"继承与覆盖"一致。
4. **剧本级全局技能是叠加挂点**（M8 票 07 / ADR-035）：房间级 ``battle.global_skills``
   （或它排他替换掉的曲线）是**基底**，``Script.global_skills`` 接在它后面 —— ``scale``
   形态加成相加（同一 ``script.battle:<节点>`` 流上顺序抽），``grant`` 形态给该阵营**每个
   座位**各一条技能；``when`` 在编译期求值，不满足 ⇒ 该技能**整条不出现**。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from sgs.data import (
    Battle,
    EnemyDraw,
    Event,
    GlobalSkill,
    GlobalSkillRef,
    GlobalSkillSide,
    Identity,
    Layer,
    MAX_TEMPLATE_INITIAL_SKILLS,
    MAX_TEMPLATE_SKILLS,
    Node,
    OpenReachEffect,
    PveConfig,
    PveSeat,
    PveVictoryKind,
    QuestionEntry,
    QuestionSource,
    Requirement,
    Room,
    RoomKind,
    Scale,
    Scaling,
    Script,
    ScriptLibrary,
    Seat,
    SeatRole,
    SkillGrant,
    SkillValueTable,
    Template,
    hero_by_id,
    room_clear_flags,
)
from sgs.engine import RandomSource

from . import lookup, rewards
from .board import available_next, next_layer_index, position_override
from .errors import ScriptError
from .rng import (
    battle_stream,
    draw_stream,
    enemy_stream,
    event_stream,
    uniform_sample,
    unknown_stream,
    weighted_sample,
)
from .state import (
    BattleSpec,
    EventSpec,
    Id,
    MAX_RELICS,
    NodeStatus,
    Pending,
    PendingSpec,
    RevealedSpec,
    RunState,
    SEED_LIMIT,
    ShopSpec,
    ShopStock,
    TagEvent,
    UnknownSpec,
    bagua_skills,
    equipped_skills,
    progress_key,
)

__all__ = [
    "CompiledBattle",
    "ResolvedScale",
    "compile_battle",
    "enter_node",
    "hero_seat",
    "resolve_scaling",
]

MAX_SKILL_GRANTS_PER_SEAT: Final = MAX_TEMPLATE_SKILLS
"""每个 **AI 座位**（AI 队友 / 敌人）的技能上限（票 09 的矩阵 + 票 03 D7）：6。

= 4 条初始 + 最多 2 条随机；主角是另一档（4 条出战槽，见
``sgs.data.scripts.MAX_TEMPLATE_INITIAL_SKILLS``）。编译期超过它就编不出 header。
"""

_MAX_SEAT_BONUS: Final = 9
"""座位三档加成的上界（与 ``sgs.data.PveSeat`` 的校验矩阵同一把尺）。"""

TROOP_SEAT_NAME: Final = "兵"
"""有兵时追加的那个 ally 合成座位的名字（M8 票 05 / spec §7：名「兵」）。

兵不是武将表记录（``hero=None``），故名字就是它唯一的身份事实——与合成敌人座位同一条
``PveSeat`` 纪律（``hero`` 为空必须有 ``name``）。
"""


class _Frozen(BaseModel):
    """本模块模型的共同纪律：不可变、无多余字段。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ResolvedScale(_Frozen):
    """「对哪一侧、用哪三个区间」——房间引用 / 大节曲线 / 剧本级引用合成后的同一种形状。"""

    side: GlobalSkillSide
    scale: Scale


class _ResolvedGrant(_Frozen):
    """一条 ``grant`` 形态的副本全局技能：给 ``side`` 的**每个座位**各授予 ``skill``（票 07）。"""

    side: GlobalSkillSide
    skill: Id


class CompiledBattle(_Frozen):
    """一次编译的产物：能起的一局 + 它自己的种子 + 敌方模板（结算奖励要读）。

    ``pve`` 就是 **header 的自证材料**（票 01 §2）：座位 / 阵营 / 胜负 / 授予都在里面，
    录像重建同一场只需要它 + ``battle_seed``。
    """

    pve: PveConfig
    battle_seed: int = Field(ge=0, lt=SEED_LIMIT)
    enemy_templates: tuple[Id, ...]
    """敌方座位各自的模板 id（按敌方座位序）；"全队模板奖励累加"读它。"""


# ---------------------------------------------------------------------------
# 副本全局技能：房间引用 / 大节曲线（按列继承） / 剧本级叠加 + 授予 + 条件
# ---------------------------------------------------------------------------


def resolve_scaling(
    *,
    battle: Battle | None,
    layer: Layer,
    col: int,
    library: ScriptLibrary,
    script: Script | None = None,
    run: RunState | None = None,
) -> tuple[ResolvedScale, ...]:
    """这一场要套哪些缩放：房间级（或大节曲线）是基底，剧本级**叠加**在它之上。

    房间级（``battle.global_skills``）优先且**排他**：写了就不再叠加 ``default_scaling``
    （票 03 §3 的"继承与覆盖"，M8 语义一字不改）。大节曲线取「最后一段 ``from_col <= col``」，
    只缩放敌方。

    **叠加次序固定**（M8 票 07 / ADR-035）：基底（房间级按写法次序，否则曲线那一段）在前，
    ``Script.global_skills`` 里的 ``scale`` 引用按剧本里写的次序接在后。抽数嵌在
    :func:`compile_battle` 的两层环里：**逐条引用 → 逐座位升序 → 每座 hp / draw / slash**
    （:func:`_scaled` 把结果加进座位常驻加成）。全部都在同一条 ``script.battle:<节点>`` 流上，
    故次序不只是文档：换了次序，抽出来的数也会变。

    ``grant`` 形态的引用不在这里（它们不缩放）；见 :func:`_resolve_grants`。``run`` 只用于
    求值 ``GlobalSkill.when``（见 :func:`_when_holds`）：不给 ``run`` 时带条件的引用一律不适用
    （fail-closed），既有只解析缩放、没有 run 的调用点因此行为不变。
    """
    resolved: list[ResolvedScale] = []
    if battle is not None and battle.global_skills:
        resolved.extend(
            _scaled_references(battle.global_skills, library=library, run=run)
        )
    else:
        segment = _curve_at(layer, col)
        if segment is not None:
            resolved.append(
                ResolvedScale(
                    side=GlobalSkillSide.ENEMY,
                    scale=Scale(hp=segment.hp, draw=segment.draw, slash=segment.slash),
                )
            )
    if script is not None:
        resolved.extend(
            _scaled_references(script.global_skills, library=library, run=run)
        )
    return tuple(resolved)


def _resolve_grants(
    *,
    battle: Battle | None,
    library: ScriptLibrary,
    script: Script | None = None,
    run: RunState | None = None,
) -> tuple[_ResolvedGrant, ...]:
    """这一场要套哪些 ``grant``：房间级引用在前、剧本级引用在后（与缩放同一个次序）。

    房间级写了 ``global_skills`` **不会**挡掉剧本级的授予——排他只在"基底缩放"那一步
    （房间级取代大节曲线），授予是**叠加**的。``when`` 与缩放走同一个判据
    （:func:`_when_holds`）。
    """
    references: list[GlobalSkillRef] = []
    if battle is not None:
        references.extend(battle.global_skills)
    if script is not None:
        references.extend(script.global_skills)
    resolved: list[_ResolvedGrant] = []
    for reference in references:
        definition = lookup.global_skill_of(library, reference.skill)
        if definition.grant is None:
            continue
        if not _when_holds(definition.when, run):
            continue
        resolved.append(
            _ResolvedGrant(side=definition.side, skill=definition.grant.skill)
        )
    return tuple(resolved)


def _scaled_references(
    references: Sequence[GlobalSkillRef],
    *,
    library: ScriptLibrary,
    run: RunState | None,
) -> list[ResolvedScale]:
    """一组引用里**缩放形态且条件成立**的那些（``grant`` 形态与不满足 ``when`` 的跳过）。"""
    scales: list[ResolvedScale] = []
    for reference in references:
        definition = lookup.global_skill_of(library, reference.skill)
        if definition.grant is not None:
            continue
        if not _when_holds(definition.when, run):
            continue
        scales.append(_resolve_reference(reference, definition))
    return scales


def _when_holds(requirement: Requirement | None, run: RunState | None) -> bool:
    """``Requirement`` 在**编译期**成不成立（M8 票 07 / 票 29）。

    两个调用点：``GlobalSkill.when``（票 07 / spec §9）与 ``Event.requires``（票 29 的事件级
    前置条件）。判据逐座位求值在今天退化成**一次**求值：条件词汇（``flags`` / ``not_flags`` /
    ``coins_min`` / ``morale_min`` / ``skills_min`` / ``troop_min``）全是 **run 级**事实，
    同一技能的每个目标座位读到的是同一份 run ⇒ 结论一致。于是"不满足"必然让**整条**技能
    消失（不是按 0 应用）；若将来出现座位级条件，判据就得下沉到座位环，届时"整条消失"也
    不再自动成立。

    判据本身住 :func:`sgs.script.rewards.requirement_unmet_reason`（M8 票 14）：它与事件
    选项的灰显 / 结算校验**同一份**，四个下限因此只有一处实现。``run is None``（纯缩放解析、
    没有 run 的调用）⇒ 带条件的技能一律不成立（fail-closed）。
    """
    if requirement is None:
        return True
    if run is None:
        return False
    return rewards.requirement_unmet_reason(requirement, run) is None


def _curve_at(layer: Layer, col: int) -> Scaling | None:
    """大节曲线里 ``from_col <= col`` 的**最后一段**（严格升序由加载器保证）。"""
    found = None
    for segment in layer.default_scaling:
        if segment.from_col <= col:
            found = segment
    return found


def _resolve_reference(
    reference: GlobalSkillRef, definition: GlobalSkill
) -> ResolvedScale:
    """一条 ``GlobalSkillRef``：定义的 ``side``/区间 + 引用处逐档覆盖（只有 ``scale`` 形态）。"""
    scale = definition.scale
    assert scale is not None, "调用方只该把 scale 形态的引用送到这里"
    if reference.scale is not None:
        merged = {
            name: (
                getattr(reference.scale, name)
                if getattr(reference.scale, name) is not None
                else getattr(scale, name)
            )
            for name in Scale.model_fields
        }
        scale = Scale(**merged)
    return ResolvedScale(side=definition.side, scale=scale)


def _sides_for(side: GlobalSkillSide, identities: Sequence[Identity]) -> tuple[int, ...]:
    """``side`` 命中哪些座位（``all`` = 全部；否则按阵营）；座位号升序。"""
    if side is GlobalSkillSide.ALL:
        return tuple(range(len(identities)))
    wanted = Identity.ALLY if side is GlobalSkillSide.ALLY else Identity.ENEMY
    return tuple(
        seat for seat, identity in enumerate(identities) if identity is wanted
    )


def _scaled(seat: PveSeat, scale: Scale, stream: RandomSource) -> PveSeat:
    """对一座抽一次三档加成（区间缺省 = 这一档不缩放），加进座位常驻加成。"""
    added = {
        "hp_max_bonus": _draw(scale.hp, stream),
        "draw_bonus": _draw(scale.draw, stream),
        "slash_damage_bonus": _draw(scale.slash, stream),
    }
    scaled = {
        name: getattr(seat, name) + bonus for name, bonus in added.items()
    }
    for name, value in scaled.items():
        if value > _MAX_SEAT_BONUS:
            raise ScriptError(
                rule_id="script.compile.scale_out_of_range",
                loc=seat.name or (seat.hero or "<座位>"),
                reason=(
                    f"座位常驻加成 {name} = {value} 越过上限 {_MAX_SEAT_BONUS}："
                    "缩放区间由副本全局技能 / 大节曲线给出，数据写得太大"
                ),
            )
    return seat.model_copy(update=scaled)


def _draw(span: tuple[int, int] | None, stream: RandomSource) -> int:
    """从闭区间里抽一个整数；``None`` = 这一档不缩放（也不消耗随机数）。"""
    if span is None:
        return 0
    return stream.randint(span[0], span[1])


# ---------------------------------------------------------------------------
# 座位：主角 / 队友 / 敌人（固定或按档抽）
# ---------------------------------------------------------------------------


def hero_seat(hero_id: str) -> PveSeat:
    """主角座位 = 武将表里点名的那个武将（票 03 §3「主角恒为 0 号」）。

    体力 / 势力 / 性别全部取自**武将数据**（初始体力不写 = 满体力）：``PveSeat`` 因此是
    一张自足的合成座位，header 不必再去查武将表就能重建同一场。
    """
    hero = hero_by_id(hero_id)
    if hero is None:
        raise ScriptError(
            rule_id="script.compile.unknown_hero",
            loc=hero_id,
            reason=f"武将表里没有 {hero_id!r}：初始角色必须点名一个已登记的武将",
        )
    return PveSeat(
        hero=hero.id,
        name=hero.name,
        hp=hero.hp_max if hero.hp is None else hero.hp,
        hp_max=hero.hp_max,
        kingdom=hero.kingdom,
        gender=hero.gender,
    )


def _template_seat(template: Template) -> PveSeat:
    """敌人 / 队友模板 → 合成武将座位（``hero=None``：敌人不是武将表记录）。

    势力 / 性别 / 护甲三个模板属性原样透传（script-batch-2 票 01 §B）：缺省
    ``None / None / 0`` ⇒ 没写这三个字段的内置剧本编译出的座位与今天**逐字段相同**。
    """
    return PveSeat(
        hero=None,
        name=template.name,
        hp=template.hp,
        hp_max=template.hp_max,
        kingdom=template.kingdom,
        gender=template.gender,
        armor=template.armor,
    )


def _template_skills(
    template: Template,
    *,
    library: ScriptLibrary,
    seed: int,
    node_key: str,
    seat: int,
) -> tuple[str, ...]:
    """一个 AI 座位的技能：模板 ``initial_skills`` + 随机池里抽到的。

    个数与内容都从这一座位自己的 ``script.enemy:<节点>:<座位>`` 取：同座重放同结果，
    加一个座位也不会平移别人的抽签位置。抽法是**按条目加权无放回 + 按 id 去重**
    （票 03 D8）：

    1. 候选 = 池条目里**不属于该模板初始技能**的那些——池里的重复 id 全部保留，
       于是重复 = 更重的权重；
    2. ``count = randint(low, high)``（**位置不变**），随后在候选上按条目无放回抽；
    3. 抽出的结果按**首次出现**去重（同座不重复），再加在初始技能后面。

    池不重复、且与初始技能不重叠时，候选逐字等于 ``pool.skills`` ⇒ 抽签序列与旧实现
    逐字相同（内置剧本全部如此，故金录像 / PvE 基线不动）。结果条数可能 < ``count``
    （候选里不同 id 不够），不补抽。
    """
    stream = enemy_stream(seed, node_key, seat)
    low, high = template.random.count
    count = stream.randint(low, high)
    pool = lookup.skill_pool_of(library, template.random.pool)
    initial = tuple(template.initial_skills)
    excluded = set(initial)
    candidates = tuple(entry for entry in pool.skills if entry not in excluded)
    drawn = uniform_sample(pool=candidates, count=count, source=stream)
    skills = initial + tuple(dict.fromkeys(drawn))
    if len(skills) > MAX_SKILL_GRANTS_PER_SEAT:
        raise ScriptError(
            rule_id="script.compile.too_many_skills",
            loc=template.id,
            reason=(
                f"模板 {template.id!r} 的初始技能 + 随机技能 = {len(skills)} 条，"
                f"超过 AI 座位上限 {MAX_SKILL_GRANTS_PER_SEAT}"
                f" / 主角 {MAX_TEMPLATE_INITIAL_SKILLS}"
                "（票 09 的校验矩阵：4 条初始 + 最多 2 条随机）"
            ),
        )
    return skills


def _fixed_enemies(battle: Battle, library: ScriptLibrary) -> tuple[tuple[Seat, Template], ...]:
    """固定的敌方座位（剧情战 / Boss / 精英编排）。"""
    assert not isinstance(battle.enemies, EnemyDraw)
    return tuple(
        (seat, lookup.template_of(library, _required_template(seat))) for seat in battle.enemies
    )


def _drawn_enemies(
    battle: Battle, *, library: ScriptLibrary, seed: int, node_key: str
) -> tuple[tuple[Seat, Template], ...]:
    """按档抽：同 ``band`` 内无放回抽 ``count`` 个（个数与名单都由 ``script.draw:<节点>`` 抽）。"""
    assert isinstance(battle.enemies, EnemyDraw)
    draw = battle.enemies.draw
    stream = draw_stream(seed, node_key)
    count = stream.randint(draw.count[0], draw.count[1])
    band = tuple(
        template.id for template in library.templates if template.band == draw.band
    )
    picked = uniform_sample(pool=band, count=count, source=stream)
    return tuple(
        (
            Seat(role=SeatRole.ENEMY, template=template_id),
            lookup.template_of(library, template_id),
        )
        for template_id in picked
    )


def _required_template(seat: Seat) -> str:
    if seat.template is None:
        raise ScriptError(
            rule_id="script.compile.seat_without_template",
            loc=f"{seat.role.value}/{seat.template}",
            reason="AI 座位必须点名一个敌人模板（票 03 §1：敌人不是武将表记录）",
        )
    return seat.template


# ---------------------------------------------------------------------------
# 编译：Room → PveConfig
# ---------------------------------------------------------------------------


def compile_battle(
    *,
    room: Room,
    node: Node,
    layer: Layer,
    library: ScriptLibrary,
    run: RunState,
) -> CompiledBattle:
    """把房间编成能起的一局（并抽出这一场的种子）。

    ``run.troop`` 非空时在既有座位之后**追加一个 ally 合成座位**（名 :data:`TROOP_SEAT_NAME`，
    M8 票 05 / spec §7）：体力每场满血 = ``troop.hp_max``（座位上是 ``hp = hp_max``——兵**没有
    独立的当前体力**，所以 ``upgrade_troop`` 抬上限就同步抬了每场初始体力）、起手 / 护甲走
    ``PveSeat`` 的两个新字段、技能走 ``grants``。追加在所有座位之末，故主角恒 0 /
    ``protected_ally`` / ``boss`` 的座位号一个都不动；它也是 ally，故友方侧的缩放照样落在
    它身上。

    **副本全局技能两处挂点**（M8 票 07 / ADR-035）：房间级 ``battle.global_skills`` 是基底
    （写了就排他替换大节曲线），``Script.global_skills`` **叠加**在基底之上
    （:func:`resolve_scaling`）；``grant`` 形态按 ``side`` 给每座各一条技能
    （:func:`_resolve_grants`，追加在该座位已有技能之后）。两条路都先过 ``when``：不满足的
    技能整条不参与编译。

    :raises ScriptError: 房间没有 ``battle`` 载荷 / run 已经在某个节点里 / 引用的模板、
        技能池、全局技能不在快照里 / 模板技能超过每座位上限 / **按座去重后**技能或遗物
        仍超过每座上限 / 缩放越过加成上界。
    """
    battle = room.battle
    if battle is None:
        raise ScriptError(
            rule_id="script.compile.not_a_battle_room",
            loc=room.id,
            reason=(
                f"房间 {room.id!r} 的 kind = {room.kind.value}，没有 battle 载荷："
                "只有剧情 / 精英 / 意外战斗（以及问号房揭晓出来的它们）可编译成 PveConfig"
            ),
        )
    if run.pending is not None:
        raise ScriptError(
            rule_id="script.enter.node_in_progress",
            loc=run.pending.node_id,
            reason="当前节点尚未结算：编译只发生在**进入节点**那一步（票 04 §2 的 S_enter）",
        )

    script = lookup.script_of(library, run.script_id)
    node_key = progress_key(layer.id, node.id)
    stream = battle_stream(run.seed, node_key)
    battle_seed = stream.randbelow(SEED_LIMIT)

    seats: list[PveSeat] = [hero_seat(run.chosen_hero)]
    identities: list[Identity] = [Identity.ALLY]
    skills: list[tuple[str, ...]] = [equipped_skills(run.backpack)]
    protected_ally: int | None = None
    boss: int | None = None

    for seat in battle.allies:
        template = lookup.template_of(library, _required_template(seat))
        seat_index = len(seats)
        seats.append(_template_seat(template))
        identities.append(Identity.ALLY)
        skills.append(
            _template_skills(
                template, library=library, seed=run.seed, node_key=node_key, seat=seat_index
            )
        )
        if seat.protected:
            protected_ally = seat_index
        if seat.boss:
            boss = seat_index

    enemies = (
        _drawn_enemies(battle, library=library, seed=run.seed, node_key=node_key)
        if isinstance(battle.enemies, EnemyDraw)
        else _fixed_enemies(battle, library)
    )
    enemy_templates: list[str] = []
    for seat, template in enemies:
        seat_index = len(seats)
        seats.append(_template_seat(template))
        identities.append(Identity.ENEMY)
        skills.append(
            _template_skills(
                template, library=library, seed=run.seed, node_key=node_key, seat=seat_index
            )
        )
        enemy_templates.append(template.id)
        if seat.boss:
            boss = seat_index

    if run.troop is not None:
        # 兵 = **一个 ally 座位**（M8 票 05 / spec §7）：追加在既有座位之后，不平移任何
        # 座位号（主角恒 0 / protected_ally / boss 全部不动）。体力每场满血（hp = hp_max，
        # 没有独立的当前体力 ⇒ 升级抬上限即抬初始体力）；起手 / 护甲走 PveSeat 的两个新字段
        # （引擎侧 §8 的增量）；技能走 grants 的同一条通道。
        seats.append(
            PveSeat(
                hero=None,
                name=TROOP_SEAT_NAME,
                hp=run.troop.hp_max,
                hp_max=run.troop.hp_max,
                starting_hand_size=run.troop.start_hand,
                armor=run.troop.armor,
            )
        )
        identities.append(Identity.ALLY)
        # script-batch-2 票 02 / ADR-041：兵在开局获得**兵法槽**里的全部技能。接在兵自己的
        # 技能之后，按 id 去重（同座同 id 两次会被 header 拒）。
        bagua = bagua_skills(run.backpack, run.bagua_slots)
        troop_skills = _merge_skill_ids(run.troop.skills, bagua)
        if len(troop_skills) > MAX_SKILL_GRANTS_PER_SEAT:
            # "兵法槽技能不占兵的每座预算"是规则（ADR-041），但 header 的每座上限仍按
            # **总条数**判（``PveConfig._grants_fit_the_growth_limits``）——超出时给可读拒绝，
            # 不让裸 ``ValueError`` 从 pydantic 里冒出来（script-batch-2 票 02 §C）。
            raise ScriptError(
                rule_id="script.compile.too_many_skills",
                loc=TROOP_SEAT_NAME,
                reason=(
                    f"兵的技能 {len(troop_skills)} 条超过每座 {MAX_SKILL_GRANTS_PER_SEAT} 条："
                    f"兵自己的 {len(run.troop.skills)} 条 + 兵法槽 {len(bagua)} 条（去重后"
                    f" {len(troop_skills)} 条）。兵法槽技能接在兵技能之后，header 的每座上限"
                    "仍按总条数判——先腾出兵自己的技能，或收起那件开槽遗物"
                ),
            )
        skills.append(troop_skills)

    for resolved in resolve_scaling(
        battle=battle,
        layer=layer,
        col=node.col,
        library=library,
        script=script,
        run=run,
    ):
        for seat_index in _sides_for(resolved.side, identities):
            seats[seat_index] = _scaled(seats[seat_index], resolved.scale, stream)

    # 全局副本技能（grant 形态）：按 side 收进**逐座**的尾段，等 :func:`_grants` 把它们接在
    # 该座位已有技能之后（spec §0.2 的授予顺序 = 出战 → 遗物 → 全局）。不能像原来那样直接拼进
    # ``skills[seat]``：那会让主角的全局技能排到遗物**前**面。
    global_grants: list[list[str]] = [[] for _ in seats]
    for granted in _resolve_grants(
        battle=battle, library=library, script=script, run=run
    ):
        # `grant` = **该阵营每个座位各一条**（ADR-035）：追加在该座位已有的技能之后，
        # 与模板技能 / 兵的技能走同一条 `grants` 通道。整座去重（与出战槽 / 模板 / 兵技能
        # 撞同 id ⇒ 只留先出现的那条）与去重后的上限复核都在 :func:`_grants` 那一处。
        for seat_index in _sides_for(granted.side, identities):
            global_grants[seat_index].append(granted.skill)

    if battle.victory.kind is PveVictoryKind.SLAY_BOSS and boss is None:
        raise ScriptError(
            rule_id="script.compile.boss_seat_missing",
            loc=f"{room.id}/battle/victory",
            reason=(
                f"房间 {room.id!r} 的胜负是 slay_boss，但没有任何敌方座位标 boss: true："
                "编不出一个能判胜的 header"
            ),
        )

    return CompiledBattle(
        pve=PveConfig(
            identities=tuple(identities),
            principal=0,
            protected_ally=protected_ally,
            victory=battle.victory,
            boss=boss if battle.victory.kind is PveVictoryKind.SLAY_BOSS else None,
            grants=_grants(run=run, skills=skills, global_grants=global_grants),
            seats=tuple(seats),
        ),
        battle_seed=battle_seed,
        enemy_templates=tuple(enemy_templates),
    )


def _merge_skill_ids(*groups: Sequence[str]) -> tuple[str, ...]:
    """按次序拼接技能 id、**按 id 去重**（保留首次出现的位置）。

    兵座 = 兵自己的技能 + 兵法槽里的技能：两处可能撞同一条（升级给过、玩家又把它放进兵法槽），
    而 header 拒同座同 id 两次。这里先本位收口（超限时能给出带「兵 / 兵法槽」的专门文案）；
    跨来源（含全局授予）的整座去重与上限复核在 :func:`_grants` 的同一处。
    """
    merged: list[str] = []
    for group in groups:
        for skill_id in group:
            if skill_id not in merged:
                merged.append(skill_id)
    return tuple(merged)


def _grants(
    *,
    run: RunState,
    skills: Sequence[Sequence[str]],
    global_grants: Sequence[Sequence[str]] = (),
) -> tuple[SkillGrant, ...]:
    """授予顺序（spec §0.2）：**① 出战槽 → ② 遗物 → ③ 全局副本技能**，按座位序。

    座位 0（主角）先出战技能、再遗物、最后全局技能；其余座位先模板 / 兵技能、再全局技能
    （它们没有出战槽与遗物）。这只管**显示序与预算取舍**，不影响派发序——派发序按
    ``(载体档, skill_id, owner)`` 解析（``resolve_instances``），与这里的顺序无关。

    **按座去重（票 06b）**：键 = ``(seat, id)``、**跨 kind**（与 ``PveConfig`` 的同座重复
    判据同键），保留首次出现的位置。票 06a 起背包允许存重复技能，若不去重，header 构造期会
    抛裸 ``ValidationError``；不同座位的同一 id 仍各保留一份（``PveConfig`` 只拒同座重复）。
    去重之后逐座复核技能 / 遗物上限（:func:`_check_seat_grant_limits`），超限给可读拒绝。
    """
    grants: list[SkillGrant] = []
    seen: set[tuple[int, str]] = set()

    def add(seat: int, kind: str, skill_id: str) -> None:
        key = (seat, skill_id)
        if key in seen:
            return
        seen.add(key)
        grants.append(SkillGrant(seat=seat, kind=kind, id=skill_id))

    for skill_id in skills[0]:
        add(0, "skill", skill_id)
    for relic in run.relics:
        add(0, "relic", relic)
    for skill_id in _tail(global_grants, 0):
        add(0, "skill", skill_id)
    for seat_index in range(1, len(skills)):
        for skill_id in skills[seat_index]:
            add(seat_index, "skill", skill_id)
        for skill_id in _tail(global_grants, seat_index):
            add(seat_index, "skill", skill_id)
    _check_seat_grant_limits(grants)
    return tuple(grants)


def _check_seat_grant_limits(grants: Sequence[SkillGrant]) -> None:
    """去重之后逐座复核技能 / 遗物上限（票 06b）：超限给带 ``rule_id`` 的可读拒绝。

    判据照 ``PveConfig._grants_fit_the_growth_limits`` 的矩阵（主角技能 4 / 非主角 6；
    遗物每座 ≤6 且只授主角），但在编译这边**先报**：不让 pydantic 的长文案直接变成
    HTTP 400。``PveConfig`` 的同座重复拒绝**不撤**——手拼 header 仍由它兜底。
    """
    skill_counts: dict[int, int] = {}
    relic_counts: dict[int, int] = {}
    for grant in grants:
        if grant.kind == "relic":
            if grant.seat != 0:
                raise ScriptError(
                    rule_id="script.compile.relic_not_principal",
                    loc=f"seat={grant.seat}",
                    reason=(
                        f"遗物只能授给主角座位（0 号）：grants 里的遗物 {grant.id!r} "
                        f"落在座位 {grant.seat}"
                    ),
                )
            relic_counts[grant.seat] = relic_counts.get(grant.seat, 0) + 1
            if relic_counts[grant.seat] > MAX_RELICS:
                raise ScriptError(
                    rule_id="script.compile.too_many_relics",
                    loc=f"seat={grant.seat}",
                    reason=(
                        f"座位 {grant.seat} 的遗物授予 {relic_counts[grant.seat]} 件"
                        f"超过每座遗物栏上限 {MAX_RELICS} 件"
                    ),
                )
            continue
        skill_counts[grant.seat] = skill_counts.get(grant.seat, 0) + 1
        limit = (
            MAX_TEMPLATE_INITIAL_SKILLS
            if grant.seat == 0
            else MAX_SKILL_GRANTS_PER_SEAT
        )
        if skill_counts[grant.seat] > limit:
            raise ScriptError(
                rule_id="script.compile.too_many_skills",
                loc=f"seat={grant.seat}",
                reason=(
                    f"座位 {grant.seat} 的技能授予 {skill_counts[grant.seat]} 条"
                    f"超过上限 {limit} 条（主角 {MAX_TEMPLATE_INITIAL_SKILLS} / AI 座位 "
                    f"{MAX_SKILL_GRANTS_PER_SEAT}，去重后计数）：先腾出该座位的技能"
                ),
            )


def _tail(global_grants: Sequence[Sequence[str]], seat: int) -> Sequence[str]:
    """某一座的全局授予（``global_grants`` 只按座位下标给；短表 = 其余座位没有）。"""
    return global_grants[seat] if seat < len(global_grants) else ()


# ---------------------------------------------------------------------------
# 进入节点 = 一次抽完
# ---------------------------------------------------------------------------


def enter_node(
    *,
    run: RunState,
    library: ScriptLibrary,
    node_id: str,
    value_table: SkillValueTable,
    name_of: Callable[[str], str] | None = None,
) -> RunState:
    """进入一个节点：先查可到达集，再把这一节点的随机**一次抽完**写进 ``pending``。

    返回的 ``RunState`` 是**新的一份**（``RunState`` 不可变）：``pending`` 非空的它既是
    恢复点，也是"续档不重抽"的同义反复——节点内不再有任何抽签。抽到的事件同时追加进
    ``seen_events``（M8 票 03 的整轮去重，与 ``pending`` 同一份 run 落盘）。

    问号池**抽空**（事件与战斗都没有候选）时不产生 ``pending``：节点当场完成、铜钱到账，
    返回的 run 里 ``pending`` 仍是 ``None``（见 :func:`_complete_question_with_coins`）。

    可到达集**带上 ``run.reach``**（M8 票 04 的覆盖 / 本票补的接线）：仙人指路 / 大雾迷途
    写进存档的覆盖只在"进入下一步"这一下生效；不带它的话覆盖只是存档里的一句死话。

    **标签层在同一脚里开火**（M8 票 34 / ADR-037，见 :func:`_apply_tag_rules`）：房间解析出来
    之后、``pending`` 写之前按库里的规则顺序求值，结果落回同一份 run（``flags`` 因此可能变），
    回执写进 ``tag_events``。这一拍**不会**让整轮结束：标签把士气打到 0 时夹在 1（进入不是
    终局转换，终局只由结算层发），付不起的扣款扣光为止（不能因为没钱就进不了这一格）。

    :raises ScriptError: 已经在一个节点里 / 节点不在可到达集里（已结算 / 被标签挡住 /
        不属于本大节）/ 问号房两层都没有池（``script.enter.missing_question_pool``）。
    :raises DeadEndError: 当前节点的出边全被挡住等死路（票 16 的那个出口）。

    ``name_of``（可选）：``id → 中文显示名``，只用于**回执文案**（"获得技能 X" / "关闭节点 Y" /
    "获得遗物 Z" / "开放可达 Y"）。名字的唯一来源在接入层（武将表 + ``descriptions.json``），
    引擎不持有它；不传 ⇒ 回执里原样印 id（旧行为逐字节不变）。
    """
    if run.pending is not None:
        raise ScriptError(
            rule_id="script.enter.node_in_progress",
            loc=run.pending.node_id,
            reason=(
                "当前节点尚未结算：一个节点是一个事务（票 04 §0 纪律 2），"
                "结算之后才谈得上进入下一个"
            ),
        )
    script = lookup.script_of(library, run.script_id)
    layer = lookup.layer_of(script, run.layer_index)
    candidates = available_next(
        layer, flags=run.flags, node_status=run.node_status, reach=run.reach
    )
    node = next((node for node in candidates if node.id == node_id), None)
    if node is None:
        raise ScriptError(
            rule_id="script.enter.unreachable_node",
            loc=progress_key(layer.id, node_id),
            reason=(
                f"节点 {node_id!r} 不在当前可到达集里（可进的是 "
                f"{[candidate.id for candidate in candidates]}）："
                "已结算 / 被标签挡住 / 不属于本大节的节点都进不去"
            ),
        )
    room = lookup.room_of(library, node.room)
    # 标签求值在**房间物化之前**（M8 票 34 / ADR-037）：这一脚进来就是标签层的一拍，它给的
    # 遗物 / 技能因此不会被同一节点刚抽出来的货架 / 候选池当成"本来就有"。顺序 = 库里的
    # 规则顺序；只有 `run.flags` 里真有的标签才看。
    tagged, tag_events = _apply_tag_rules(
        run=run, library=library, layer=layer, node=node, room=room,
        value_table=value_table, name_of=name_of,
    )
    spec = materialise_spec(
        run=tagged, library=library, layer=layer, node=node, room=room,
        value_table=value_table,
    )
    if spec is None:
        return _complete_question_with_coins(
            run=tagged, script=script, layer=layer, node=node, room=room,
            tag_events=tag_events,
        )
    # 只有**问号房**揭晓出来的事件进 ``seen_events``：整轮去重是问号池事件源的规则
    # （票 03 §2 第 3 条）。事件房自己抽的事件不记——"节点内不落 pending 之外的任何状态"
    # 是票 04 的纪律，问号池去重是它唯一被允许的例外（与 pending 同一次落盘）。
    revealed = _revealed_event(spec) if room.kind is RoomKind.UNKNOWN else None
    changes: dict[str, object] = {
        "pending": Pending(node_id=progress_key(layer.id, node.id), spec=spec),
        # 每次进入把上一份回执整体换掉：它描述的是"这一脚进来时发生了什么"。
        "tag_events": tag_events,
    }
    if revealed is not None:
        changes["seen_events"] = tagged.seen_events + (revealed,)
    return tagged.model_copy(update=changes)


def _apply_tag_rules(
    *,
    run: RunState,
    library: ScriptLibrary,
    layer: Layer,
    node: Node,
    room: Room,
    value_table: SkillValueTable,
    name_of: Callable[[str], str] | None = None,
) -> tuple[RunState, tuple[TagEvent, ...]]:
    """进节点时按库里的规则顺序兑现标签奖惩（M8 票 34 / ADR-037），返回新 run + 回执。

    四条读法（票面留白处按此钉住）：

    1. **只对 ``run.flags`` 里真有的标签**：``TagRule.tag`` 是"这个 flag 是一个有规则的标签"
       的显式声明，未登记的 flag 只是普通条件标签；
    2. **每个标签每条命中触发器各算一次**（数组顺序）；``on`` 不是这一间的种类就跳过，
       ``requires`` 不成立也跳过（**不消耗**——条件不成立的那一次不该把标签用掉）；
    3. **只看"这一脚进来时"的标签**（``run.flags`` 的快照）：同一次求值里刚 ``set_flags`` /
       ``random_tag grant`` 挂上的标签**不算这一拍**——用户原话是「债券-未使用」进商店 +10、
       变成已使用之后「**下一次**进商店」才 −15，若同一拍连着算，两跳会在一次进入里抵掉。
       被前面的规则移除的标签也不再算（快照只决定"有没有资格"，实际仍要在账上才触发）；
    4. **效果走事件那同一个执行器**（``settle.apply_effects_now``）：折价 / 装包 / 满栏 /
       夹取的口径因此只有一份。``consume`` 在效果**之后**去掉标签并落一条「消耗标签 X」的
       回执——它是"这条规则用掉了"，不是一条效果。

    求值在 :func:`enter_node` 里、``pending`` 写之前发生（票面的落点）：节点 / 房间已经解析出
    来才谈得上"进的是哪种房间"，而写在 ``pending`` 之前意味着它是**这一次进入**的一部分。
    """
    if not library.tag_rules:
        return run, ()
    # 延迟导入：``settle`` 顶层已经 import 本模块（``materialise_spec``），顶层互相 import 会
    # 成环。同一手法见 ``sgs.data.scripts._semantic_errors`` 对 ``sgs.skills`` 的延迟导入。
    from .settle import apply_effects_now

    state = run
    held_at_entry = frozenset(run.flags)
    events: list[TagEvent] = []
    for rule in library.tag_rules:
        # 快照决定资格（same-entry 新挂的不算），账上仍在决定这次真的触发。
        if rule.tag not in held_at_entry or rule.tag not in state.flags:
            continue
        applied: list[str] = []
        fired = False
        for trigger in rule.triggers:
            if trigger.on is not room.kind:
                continue
            if (
                trigger.requires is not None
                and rewards.requirement_unmet_reason(trigger.requires, state) is not None
            ):
                continue
            fired = True
            state, receipts = apply_effects_now(
                run=state,
                effects=trigger.effects,
                library=library,
                layer=layer,
                node=node,
                value_table=value_table,
                name_of=name_of,
            )
            applied.extend(receipts)
            if trigger.consume and rule.tag in state.flags:
                state = state.model_copy(
                    update={
                        "flags": tuple(flag for flag in state.flags if flag != rule.tag)
                    }
                )
                applied.append(f"消耗标签 {rule.name}")
                break
        if fired:
            events.append(
                TagEvent(
                    tag=rule.tag,
                    name=rule.name,
                    text=rule.text,
                    applied=tuple(applied),
                )
            )
    return state, tuple(events)


def materialise_spec(
    *,
    run: RunState,
    library: ScriptLibrary,
    layer: Layer,
    node: Node,
    room: Room,
    value_table: SkillValueTable,
    reward_offset: int = 0,
) -> PendingSpec | None:
    """把一个房间的全部随机抽完，物化成 ``pending.spec``（五选一）。

    ``None`` 只可能来自问号房：池里的事件与战斗都抽空了 ⇒ 这一节点不进 ``pending``，
    直接走铜钱分支（:func:`_complete_question_with_coins`）。非 ``unknown`` 的房间恒有 spec。

    ``reward_offset``：这场战斗的奖励轮次在 ``script.reward:<节点>:<n>`` 里的起始下标
    （普通房间战 = 0；事件选项里"先三选一、后转战斗"时由结算侧传已经用掉的下标，ADR-044）。
    """
    if room.kind is RoomKind.UNKNOWN:
        return _revealed_spec(
            run=run, library=library, layer=layer, node=node, room=room,
            value_table=value_table,
        )
    if room.kind in (RoomKind.STORY, RoomKind.ELITE, RoomKind.BATTLE):
        return _battle_spec(
            run=run, library=library, layer=layer, node=node, room=room,
            value_table=value_table, reward_offset=reward_offset,
        )
    if room.kind is RoomKind.EVENT:
        return _event_spec(run=run, library=library, layer=layer, node=node, room=room)
    return _shop_spec(run=run, library=library, layer=layer, node=node, value_table=value_table)


def _battle_spec(
    *,
    run: RunState,
    library: ScriptLibrary,
    layer: Layer,
    node: Node,
    room: Room,
    value_table: SkillValueTable,
    reward_offset: int = 0,
) -> PendingSpec:
    """战斗节点：种子 + 编译好的 header + 各轮奖励候选（+ Boss 那件遗物）。

    ``reward_offset`` 只由"事件选项里的第二拍之后"传非零（ADR-044）：本场第 n 轮走
    ``script.reward:<节点>:<reward_offset + n>``，Boss 那件遗物排在本场最后一轮之后。
    """
    compiled = compile_battle(room=room, node=node, layer=layer, library=library, run=run)
    node_key = progress_key(layer.id, node.id)
    sizes = rewards.battle_rounds(
        room=room, enemy_templates=compiled.enemy_templates, library=library
    )
    boss_relic = (
        rewards.draw_boss_relic(
            run=run,
            value_table=value_table,
            seed=run.seed,
            node_key=node_key,
            index=len(sizes) + reward_offset,
        )
        if room.is_boss
        else None
    )
    return BattleSpec(
        kind="battle",
        battle_seed=compiled.battle_seed,
        pve=compiled.pve,
        rewards=rewards.draw_candidates(
            sizes=sizes,
            pool=rewards.clean_pool(run, value_table),
            value_table=value_table,
            seed=run.seed,
            node_key=node_key,
            index_offset=reward_offset,
        ),
        enemy_templates=compiled.enemy_templates,
        boss_relic=boss_relic,
        reward_offset=reward_offset,
    )


def _event_spec(
    *,
    run: RunState,
    library: ScriptLibrary,
    layer: Layer,
    node: Node,
    room: Room,
) -> PendingSpec:
    """事件节点：单个事件直接物化那一条；否则从事件池抽一条（后果里的随机同在这一步）。

    两形态（M8 票 19）：``Room.event`` 是**固定剧情事件**——不抽签、不建
    ``script.event:<节点>`` 子流（作者写的确定性内容不该去动随机账）；``Room.event_pool``
    维持池抽。
    """
    if room.event is not None:
        event = lookup.event_of(library, room.event)
        return EventSpec(kind="event", event_id=event.id, outcome_rolls={})
    pool_id = room.event_pool
    if pool_id is None:
        raise ScriptError(
            rule_id="script.enter.missing_event_pool",
            loc=room.id,
            reason=f"事件房 {room.id!r} 既没有 event 也没有 event_pool：物化不出事件",
        )
    pool = lookup.event_pool_of(library, pool_id)
    if not pool.events:
        raise ScriptError(
            rule_id="script.enter.empty_event_pool",
            loc=pool.id,
            reason=f"事件池 {pool.id!r} 是空的：抽不出事件",
        )
    stream = event_stream(run.seed, progress_key(layer.id, node.id))
    event_id = pool.events[stream.randbelow(len(pool.events))]
    event = lookup.event_of(library, event_id)
    return EventSpec(
        kind="event", event_id=event_id, outcome_rolls=_outcome_rolls(event, stream)
    )


def _outcome_rolls(event: Event, stream: RandomSource) -> dict[int, object]:
    """事件后果里的随机（票 03 §5 的 ``script.event:<节点>``）：v1 **恒空**。

    数据模型的四种 ``EventEffect``（铜钱 / 标签 / 技能 / 遗物）**全是定值**，没有可抽的
    分量；这一格仍随节点进入而物化（形状照票 04 §1 不动），将来出现"随机金额 / 随机选项"
    时只改这里，不动 ``EventSpec``。
    """
    del event, stream
    return {}


def _shop_spec(
    *,
    run: RunState,
    library: ScriptLibrary,
    layer: Layer,
    node: Node,
    value_table: SkillValueTable,
) -> PendingSpec:
    """商店节点：6 技能 + 2 遗物，一次抽完、进档、售完不补货（票 03 §1）。"""
    skills, relics = rewards.shop_stock(
        run=run,
        value_table=value_table,
        seed=run.seed,
        node_key=progress_key(layer.id, node.id),
    )
    return ShopSpec(kind="shop", stock=ShopStock(skills=skills, relics=relics))


def _revealed_spec(
    *,
    run: RunState,
    library: ScriptLibrary,
    layer: Layer,
    node: Node,
    room: Room,
    value_table: SkillValueTable,
) -> PendingSpec | None:
    """问号房揭晓（M8 票 03）：先按 ``weight`` 抽**源**，再在该源内抽。

    四条读法（票面没写死的口径都钉在这里，见票 03 的 ``## Answer``）：

    1. **池来源**：``room.pool``（房间级覆盖）→ 否则 ``layer.question_pool``（大节级默认，
       id 从 ``library.question_pools`` 里取）→ 两层都没有 ⇒
       ``script.enter.missing_question_pool``。
    2. **第一列由引擎过滤**（M8 票 25；用户 2026-12-01 推翻 spec §2 原口径）：节点
       ``col == 0`` 时，抽源之前把池滤成"结果一定是事件"的条目（:func:`_event_yielding_entries`），
       权重按剩下的重归一。过滤后为空 ⇒ 退回 ``layer.question_pool`` 再滤一次；仍为空 ⇒
       返回 ``None``（铜钱分支，不报错）。作者不必把第一列的池写成 100% 事件。
    3. **源**：``event_pool``（引用事件池）/ ``battle_pool``（内联房间 id 列表）/ ``room``
       （直接一个房间，v1 的旧形状）。抽源与源内抽签按序共用这一节点的
       ``script.unknown:<节点>`` 子流 ⇒ 同 seed 同结果；过滤本身不取随机。
    4. **抽空了**：事件源按 ``Event.columns`` 与 ``run.seen_events`` 过滤后为空 ⇒ 退化到
       **战斗源**；战斗源也没有房间 ⇒ 返回 ``None``（铜钱分支）。商店源不参与退化：它有
       自己的权重，事件抽空不会把它的份额转给战斗（"事件 70 / 战斗 20 / 商店 10"是**源**的
       权重，不是"事件没了就只剩战斗"）。

    **事件源没有内层房间**：它引用的是事件池，抽中的是一条事件 ⇒ 这一支直接返回
    :class:`EventSpec`，不套 ``UnknownSpec``（没有房间可记，硬填一个会把"这个节点是哪个
    房间"说成假话）。房间源 / 战斗源才有内层房间，照旧套 ``UnknownSpec``。
    """
    entries = _question_pool_entries(library=library, layer=layer, room=room)
    if node.col == 0:
        entries = _event_yielding_entries(entries, library=library)
        if not entries:
            entries = _event_yielding_entries(
                _layer_default_entries(library=library, layer=layer), library=library
            )
        if not entries:
            return None
    stream = unknown_stream(run.seed, progress_key(layer.id, node.id))
    entry = _draw_source(entries, room=room, stream=stream)

    if entry.source is QuestionSource.EVENT_POOL:  # 事件源：抽一条事件；抽不到 ⇒ 退化到战斗源
        event_id = _draw_event(
            entry,
            run=run,
            library=library,
            col=node.col,
            cols=layer.grid.cols,
            stream=stream,
        )
        if event_id is not None:
            event = lookup.event_of(library, event_id)
            return EventSpec(
                kind="event", event_id=event_id, outcome_rolls=_outcome_rolls(event, stream)
            )
        inner = _draw_inner_room(_battle_rooms(entries), library=library, stream=stream)
    elif entry.source is QuestionSource.BATTLE_POOL:  # 战斗源：它自己的房间列表里均匀抽
        inner = _draw_inner_room(
            entry.battle_rooms or _battle_rooms(entries), library=library, stream=stream
        )
    elif entry.source is QuestionSource.ROOM:  # 房间源（v1 的旧形状）：直接揭晓它点名的房间
        if entry.room is None:
            raise ScriptError(
                rule_id="script.enter.empty_question_pool",
                loc=room.id,
                reason=(
                    f"问号房 {room.id!r} 的池里有一条 source = room 却没写 room："
                    "加载器本该拦住这种写法（script_library.question_entry_source_missing）"
                ),
            )
        inner = lookup.room_of(library, entry.room)
    else:  # pragma: no cover - QuestionSource 是封闭枚举，手拼绕不过 pydantic 校验
        raise ScriptError(
            rule_id="script.enter.empty_question_pool",
            loc=room.id,
            reason=f"问号房 {room.id!r} 的池里有一条未知的 source：{entry.source!r}",
        )

    if inner is None:
        return None
    if inner.kind is RoomKind.UNKNOWN:
        raise ScriptError(
            rule_id="script.enter.recursive_question_room",
            loc=inner.id,
            reason=(
                f"问号房 {room.id!r} 的池里又抽到问号房 {inner.id!r}："
                "问号池禁止递归（票 03 §2）"
            ),
        )
    spec = materialise_spec(
        run=run, library=library, layer=layer, node=node, room=inner, value_table=value_table
    )
    assert spec is not None, "非 unknown 的内层房间恒有 spec：铜钱分支只属于问号池"
    return UnknownSpec(kind="unknown", revealed=RevealedSpec(room=inner.id, spec=spec))


def _question_pool_entries(
    *, library: ScriptLibrary, layer: Layer, room: Room
) -> tuple[QuestionEntry, ...]:
    """问号池的来源三层（M8 票 03）：房间覆盖 → 大节默认 → 判红。

    ``Room.pool`` 只要写了就**取代**大节默认池（不是并集）。第一列的"只抽事件"不靠作者
    把池写成纯事件（票 25 起由 :func:`_event_yielding_entries` 在抽源前过滤，见
    :func:`_revealed_spec`）。空的 ``Room.pool``（``()``）
    与 ``None`` 同等看待——加载器对空池判 ``script_library.pool_empty``，手拼出来的空元组
    不该悄悄变成"这一间什么都抽不到"。大节默认池的 id 在快照里找不到也算"没有池"
    （``script.enter.missing_question_pool``）——那是快照自相矛盾，与"作者一个池都没写"
    给同一个红，免得两处文案各说各的。
    """
    if room.pool:
        return room.pool
    if layer.question_pool is None:
        raise ScriptError(
            rule_id="script.enter.missing_question_pool",
            loc=room.id,
            reason=(
                f"问号房 {room.id!r} 既没有自己的 pool，所在大节 {layer.id!r} 也没有 "
                "question_pool：问号池至少要有一个来源（事件 / 战斗 / 房间）"
            ),
        )
    pool = next(
        (item for item in library.question_pools if item.id == layer.question_pool), None
    )
    if pool is None:
        raise ScriptError(
            rule_id="script.enter.missing_question_pool",
            loc=f"{layer.id}/question_pool",
            reason=(
                f"大节 {layer.id!r} 的默认问号池 {layer.question_pool!r} 不在快照里："
                "池子指丢了，与「一个池都没有」同一条红"
            ),
        )
    return pool.entries


def _layer_default_entries(
    *, library: ScriptLibrary, layer: Layer
) -> tuple[QuestionEntry, ...]:
    """大节默认池的条目；没写默认池 / id 在快照里找不到 ⇒ ``()``。

    只服务第一列过滤后的**兜底**（:func:`_revealed_spec`）：那时房间自己的池是有效的，
    默认池指丢不该把一次可完成的揭晓变成红 —— 兜底为空就走铜钱分支。
    """
    if layer.question_pool is None:
        return ()
    pool = next(
        (item for item in library.question_pools if item.id == layer.question_pool), None
    )
    return () if pool is None else pool.entries


def _event_yielding_entries(
    entries: Sequence[QuestionEntry], *, library: ScriptLibrary
) -> tuple[QuestionEntry, ...]:
    """第一列（``col == 0``）问号池的**引擎过滤**（M8 票 25）：只留结果一定是事件的条目。

    判据只读条目的**类别**，不看它"今天抽不抽得出来"（那要读 ``seen_events`` / 列范围，
    属于 :func:`_draw_event` 的事）：

    - ``event_pool`` 源保留（它引用事件池；池空 / 全被过滤时由抽取那一支退化）；
    - ``room`` 源只在它点名的房间 ``kind == event`` 时保留（v1 的"事件房"条目照常可用）；
      房间在快照里找不到也丢——那本来该由加载器判红；
    - ``battle_pool`` 源与其它非事件房间一律丢掉。

    权重的重新归一不需要额外汇总：:func:`_draw_source` 本来就在**剩下的条目**上按各自
    ``weight`` 抽，过滤不取随机，故同 seed 同结果。
    """
    kept: list[QuestionEntry] = []
    for entry in entries:
        if entry.source is QuestionSource.EVENT_POOL:
            kept.append(entry)
        elif entry.source is QuestionSource.ROOM and entry.room is not None:
            room = next(
                (item for item in library.rooms if item.id == entry.room), None
            )
            if room is not None and room.kind is RoomKind.EVENT:
                kept.append(entry)
    return tuple(kept)


def _draw_source(
    entries: Sequence[QuestionEntry], *, room: Room, stream: RandomSource
) -> QuestionEntry:
    """按 ``weight`` 抽一个**源**（条目序即候选序；权重就是条目自己的 ``weight``）。

    抽的是条目下标而不是源的名字：同一个源可以在池里出现两次以上（不同事件池 / 不同战斗
    房列表），按下标抽才让"两条事件源各有各的权重"说得清。加载器已保证权重 ≥ 1，故这里的
    空池 / 全 0 两条只是兜底。
    """
    if not entries:
        raise ScriptError(
            rule_id="script.enter.empty_question_pool",
            loc=room.id,
            reason=f"问号房 {room.id!r} 的池是空的：抽不出任何来源",
        )
    indices = tuple(str(index) for index in range(len(entries)))
    weights = {str(index): entry.weight for index, entry in enumerate(entries)}
    picked = weighted_sample(pool=indices, weights=weights, count=1, source=stream)
    if not picked:
        raise ScriptError(
            rule_id="script.enter.empty_question_pool",
            loc=room.id,
            reason=f"问号房 {room.id!r} 的权重全为 0：抽不出来源",
        )
    return entries[int(picked[0])]


def _draw_event(
    entry: QuestionEntry,
    *,
    run: RunState,
    library: ScriptLibrary,
    col: int,
    cols: int,
    stream: RandomSource,
) -> Id | None:
    """事件源这一支：抽一条**没揭晓过**、当前列可出、且前置条件成立的事件。

    过滤四件（spec §2 / Q40 / M8 票 29 / script-batch-2 票 02 §E）：``run.seen_events``
    （整轮不重复）、``Event.columns``（按**当前节点列**，如"大雾迷途不出现在倒数两列"）、
    ``Event.requires``（整份 ``RunState`` 条件，如"神秘商人要背包里至少 3 条技能"）与
    "最后两列不出改路事件"（含 ``open_reach`` 的事件在 ``col >= cols - 2`` 时过滤掉）。
    四者取**交集**；过滤后为空 ⇒ 调用方退化到战斗源。条件判据复用 :func:`_when_holds`
    ——它读的是 :func:`sgs.script.rewards.requirement_unmet_reason`，与事件选项灰显 /
    结算校验**同一份**，抽取侧不再写第二套阈值判断。
    """
    pool_id = entry.event_pool
    assert pool_id is not None, "加载器保证 event_pool 源写了 event_pool"
    pool = lookup.event_pool_of(library, pool_id)
    candidates = tuple(
        event.id
        for event in (lookup.event_of(library, event_id) for event_id in pool.events)
        if _event_is_drawable(event, run=run, col=col, cols=cols)
    )
    picked = uniform_sample(pool=candidates, count=1, source=stream)
    return picked[0] if picked else None


def _event_is_drawable(event: Event, *, run: RunState, col: int, cols: int) -> bool:
    """四个判据的**交集**：没揭晓过、当前列可出、前置条件成立、最后两列不改路（M8 票 29 +
    script-batch-2 票 02 §E）。

    前置条件的判据复用 :func:`_when_holds`（⇒ ``requirement_unmet_reason``），与事件选项
    灰显 / 结算校验同一份；它只读 ``event.requires``，不碰 ``Event.columns`` 的列范围。
    最后两列的判据是**效果推断**（Q18：不开 ``Event.columns`` 的第三通道）：事件的任一选项
    里带 ``open_reach`` ⇒ 倒数两列（``col >= cols - 2``）不给它。"第一列问号房只出事件"在
    :func:`_revealed_spec` 的抽源过滤里（`_event_yielding_entries`）。
    """
    return (
        event.id not in run.seen_events
        and _in_columns(event, col)
        and _when_holds(event.requires, run)
        and not (_opens_reach(event) and col >= cols - 2)
    )


def _opens_reach(event: Event) -> bool:
    """事件是否**改路**：任一选项的效果里有 ``open_reach``（最小实现，只看选项效果）。"""
    return any(
        isinstance(effect, OpenReachEffect)
        for option in event.options
        for effect in option.effects
    )


def _in_columns(event: Event, col: int) -> bool:
    """事件自身的列范围（``None`` = 不限列）：闭区间 ``[min, max]``，含两端。"""
    span = event.columns
    return span is None or span.min <= col <= span.max


def _battle_rooms(entries: Sequence[QuestionEntry]) -> tuple[str, ...]:
    """池里**所有**战斗源的内联房间（按条目序）：事件抽完时的退化目标。"""
    return tuple(
        room_id
        for entry in entries
        if entry.source is QuestionSource.BATTLE_POOL
        for room_id in entry.battle_rooms
    )


def _draw_inner_room(
    candidates: Sequence[str], *, library: ScriptLibrary, stream: RandomSource
) -> Room | None:
    """战斗源：房间 id 列表里**均匀**抽一个（战斗不去重）；空 ⇒ ``None``（铜钱分支）。"""
    picked = uniform_sample(pool=candidates, count=1, source=stream)
    return None if not picked else lookup.room_of(library, picked[0])


def _revealed_event(spec: PendingSpec) -> Id | None:
    """这次**问号房**揭晓了哪个事件（``None`` = 战斗 / 商店 / 铜钱分支）。

    两种揭晓都读得出来：事件源直接给的 ``EventSpec``，与 v1 "房间源 → 事件房"套在
    ``UnknownSpec`` 里的内层 ``EventSpec``。事件房自己的事件不走这里（见 ``enter_node``：
    ``seen_events`` 只服务问号池的整轮去重）。
    """
    if isinstance(spec, EventSpec):
        return spec.event_id
    if isinstance(spec, UnknownSpec) and isinstance(spec.revealed.spec, EventSpec):
        return spec.revealed.spec.event_id
    return None


def _complete_question_with_coins(
    *,
    run: RunState,
    script: Script,
    layer: Layer,
    node: Node,
    room: Room,
    tag_events: tuple[TagEvent, ...] = (),
) -> RunState:
    """问号池抽空了：直接发 ``EMPTY_POOL_COINS`` 并把这一节点**就地标完成**。

    "抽空" = 事件源按 ``Event.columns`` / ``seen_events`` 过滤后为空，且池里没有可抽的战斗
    房。这时节点不再进去：没有 ``pending.spec``（没有可结算的东西），铜钱当场到账，
    ``node_status`` 标 ``COMPLETED``、房间 ``on_clear`` 的标签照设——与
    ``settle._finish`` 落的那两步同形，只是少了"结算"这一步。

    铜钱的数复用 :data:`sgs.script.rewards.EMPTY_POOL_COINS`（结算层"池空折 3 铜钱"的同一
    个口径），免得两处各写一个价。

    **已知边界**：``RunState`` 表达不了"整轮通关"（那由 ``settle`` 的 ``run=None`` 承载），
    故 ``next_layer_index`` 说"最后一节也打通了"时这里保留原 ``layer_index``：棋盘下一步会以
    :class:`sgs.script.LayerCleared` 报出"本大节已打通"。正常的打通路径仍然是结算，
    这条只服务于"池抽空"的兜底。

    **位置钉**：节点直接标完成 ⇒ 与 :func:`sgs.script.settle._finish` 同一个收尾口径，
    也要把"这一步从哪儿出发"钉进 ``reach``（``nodes=()`` ⇒ 不取代边）。否则之前的
    ``close_node`` 关掉一个**更远列**的节点之后，``board.current_node`` 的"最靠后已结算
    节点"会指向那个从没人站过的节点（票 04 的同一条纪律）。大节推进时旧钉属于上一节，清掉。
    """
    key = progress_key(layer.id, node.id)
    status = dict(run.node_status)
    status[key] = NodeStatus.COMPLETED
    flags = run.flags + tuple(
        flag for flag in room_clear_flags(room) if flag not in run.flags
    )
    following = next_layer_index(script, layer_index=run.layer_index, node_status=status)
    advanced = following is not None and following != run.layer_index
    return run.model_copy(
        update={
            "node_status": status,
            "flags": flags,
            "coins": run.coins + rewards.EMPTY_POOL_COINS,
            "reach": None if advanced else position_override(layer=layer, node=node),
            "layer_index": run.layer_index if following is None else following,
            # 标签在房间物化之前已经兑现：这一条（铜钱分支）同样要带上那一拍的回执。
            "tag_events": tag_events,
        }
    )

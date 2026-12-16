"""规则配置对象（票 09）：本局在**规则层**做出的显式选择。

只有两类内容：**模式级参数**与**存疑点开关**（M2 仍为空清单）。
内容包、牌堆档位、种子、schema 版本都**不属于**它——它们各答一问。
被排除的机制在配置里**根本不存在**（不给恒假的布尔开关），任何超出 M1 的字段或取值
都在构造期 fail-closed；失败与数据校验同类型 :class:`~sgs.data.DataLoadError`。

M7 票 07 把**模式账**落进这里：``mode`` 由派生属性变成字段（缺省仍按座位数派生，既有
调用点与 60 条录像不用写它），并新增 ``pve`` 一节——PvE 的阵营 / 主角 / 胜负条件必须进
header，否则录像重建不出同一场（票 01 §2）。字段表**一次到位**，后续票只往
``grants`` / ``seats`` 里填语义与校验，不再改表（改表就是第二次 header 变动）。
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .errors import DataLoadError, LoadError
from .identities import IDENTITY_ROSTERS, NO_IDENTITY_LAYOUTS, Identity, Mode
from .models import Gender, Kingdom

__all__ = [
    "PveConfig",
    "PveSeat",
    "PveVictory",
    "PveVictoryKind",
    "RuleConfig",
    "SkillGrant",
    "validate_rule_config",
]

_MODE_LABELS: Mapping[Mode, str] = {
    Mode.NO_IDENTITY: "无身份局",
    Mode.IDENTITY: "身份局",
    Mode.PVE: "PvE",
}
"""错误消息里的模式中文名（判定照旧比枚举成员，这张表只喂报错与日志）。"""


class PveVictoryKind(str, Enum):
    """PvE 的**逐场**胜利条件（票 01 §4 的表；败因见 :func:`sgs.engine.victory.solve_pve_outcome`）。"""

    ROUT = "rout"
    """全歼敌人。"""

    SURVIVE_ROUNDS = "survive_rounds"
    """存活到第 N 轮之后（``rounds`` = N）。"""

    ROUT_WITHIN_ROUNDS = "rout_within_rounds"
    """N 轮之内全歼敌人（``rounds`` = N），超时即败。"""

    SLAY_BOSS = "slay_boss"
    """击败指定 Boss 座位（``PveConfig.boss``）。"""


_ROUND_BASED: frozenset[PveVictoryKind] = frozenset(
    {PveVictoryKind.SURVIVE_ROUNDS, PveVictoryKind.ROUT_WITHIN_ROUNDS}
)
"""带轮次上限的两类条件：``rounds`` 必填且 > 0，其余两类必须为空。"""

_PVE_SIDES: frozenset[Identity] = frozenset({Identity.ALLY, Identity.ENEMY})
"""PvE 的阵营**值域**：身份局的四值在这里没有位置（票 01 §1「只许 ALLY / ENEMY」）。"""

_MAX_RELIC_GRANTS_PER_SEAT: Final = 6
"""每座位的**遗物**上限（M7 票 09 / 票 02 §10.5）：6 件遗物栏。

技能的上限另有一对常量（按座位角色分岔，票 03 D7）：它们只住 ``sgs.data.scripts``，
见 :func:`_max_skill_grants_per_seat`。遗物与技能都是**逐座位**算，不是全场总量。
"""

_MAX_SEAT_HP = 99
"""座位体力 / 上限的宽上界（M7 票 10）：远大于任何武将（≤8）或 Boss 模板的体力。

引擎对 ``hp`` 本身没有上界，故这里给一个"显然不是笔误"的宽区间，只拒负数 / 零 / 荒谬值
（``hp_max`` 必须是正的，否则开局即死）；它**不是**一条玩法规则。
"""

_MAX_SEAT_BONUS = 9
"""三档常驻加成的上界（M7 票 10）：内容期没有任何档位接近它。

加成只许非负（"造成伤害 +N" 是增益通道，减益留给技能），上界存在的唯一理由是让
header 里出现荒谬值时在构造期就拒，而不是打出一局看不出问题的怪局。
"""


def _catalog_skill_ids() -> frozenset[str]:
    """``CATALOG`` 的 id 集合（授予的 ``id`` 必须在这里）。

    **延迟 import**：``sgs.skills`` 反向依赖 ``sgs.data``（技能表读武将 / 规则数据），
    模块级 import 会成环。同一姿态见 ``sgs.data.values`` 里那两处 ``from sgs.skills import
    CATALOG``。只有真带 ``grants`` 的配置才会付这次 import。
    """
    from sgs.skills import CATALOG

    return frozenset(CATALOG)


def _max_skill_grants_per_seat(*, seat: int, principal: int) -> int:
    """一个座位能拿几条**技能**授予：主角 4（出战槽）、非主角 6（票 03 D7）。

    **延迟 import** 同理：``sgs.data.scripts`` 反向依赖本模块（``PveVictory`` / 座位角色
    门），模块级 import 会成环；两张常量仍只住 ``scripts.py`` 一处，库校验与
    ``script.compile`` 也 import 它们。
    """
    from .scripts import MAX_TEMPLATE_INITIAL_SKILLS, MAX_TEMPLATE_SKILLS

    return MAX_TEMPLATE_INITIAL_SKILLS if seat == principal else MAX_TEMPLATE_SKILLS


class PveVictory(BaseModel):
    """逐场胜负条件：条件本身 + 它的参数（``rounds``）。

    ``N`` 与条件**放在一起**而不是另起一个 ``PveConfig.rounds`` 字段：``SLAY_BOSS`` /
    ``ROUT`` 没有轮次参数，独立字段会带着一个"此刻无意义"的值进 header（票 07 的字段表
    只有 ``victory`` 这一格）。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: PveVictoryKind
    rounds: int | None = None
    """轮次上限 N；只在 :data:`_ROUND_BASED` 的两类条件上允许出现。"""


class SkillGrant(BaseModel):
    """战斗开局授予的一项技能 / 遗物 / 模式规则技能（位置由票 01 §9 钉在 header 里）。

    字段形状照票 03 §3 / 票 09：``{seat, kind, id}``。**校验矩阵已落地**（M7 票 09，
    见 :meth:`PveConfig._grants_fit_the_growth_limits`）：主角技能 ≤4 / 非主角技能 ≤6、
    遗物每座 ≤6、``id`` 在 ``CATALOG`` 里、无重复、遗物只授主角、座位在表内。
    doudizhu 票 06 起第三档 **``global``** = 模式规则技能（写 ``Player.global_skills``，
    来源 ``GLOBAL``）：不占技能预算，遗物 / NPC 两条座位门也不作用于它。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    seat: int
    """获得授予的座位。"""

    kind: Literal["skill", "relic", "global"]
    """``skill`` = 出战技能（写进技能的授予来源），``relic`` = 遗物（独立遗物栏），
    ``global`` = **模式规则技能**（写 ``Player.global_skills``，来源 ``GLOBAL``：
    不是武将牌上的技能，也不占成长预算——doudizhu 票 06 / spec §2.5）。"""

    id: str
    """技能 / 遗物的 catalog id。"""


class PveSeat(BaseModel):
    """PvE 的**逐座位合成武将**与属性加成（票 03 §3 / 票 10：那里叫 ``SeatSpec``）。

    敌人不是武将表里的武将而是「模板 + 抽到的技能 + 属性加成」，故这些事实必须逐座
    进 header（否则录像重建不出同一场）。**校验矩阵见下面的几个校验器**（M7 票 10）：
    合成武将必须有名字、数值区间合法、初始体力不得越过有效上限；长度与
    ``identities`` 的对位由 :meth:`PveConfig._seats_line_up_with_the_identities` 管。

    三档加成是**座位常驻修饰**（票 03 §10.2）：开局写定、查询期现算、**不落 delta**，
    与遗物共用同一条修正链（读口见 ``sgs.skills.seat_persistent_bonus``）。

    M8 票 05 再加两格**逐座位开局数值**：``starting_hand_size``（``None`` = 回落全桌值）与
    ``armor``（开局写进 ``Player.armor``）——兵座因此能用一份 ``PveSeat`` 表达"1 体力 /
    2 张起手 / N 点护甲"，不必给引擎加第二种座位形状。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    hero: str | None = None
    """武将 id；``None`` ⇒ 合成武将（此时 ``name`` 承载模板名）。"""

    name: str = ""
    """模板名 / 显示名；有武将时可留空（显示取自武将表）。"""

    hp: int = Field(ge=1, le=_MAX_SEAT_HP)
    """**初始体力值**：与 ``hp_max`` 分开传，模板可以给"3/4"这种不满体力开局。"""

    hp_max: int = Field(ge=1, le=_MAX_SEAT_HP)
    """模板的**体力上限**；有效上限 = 它 + ``hp_max_bonus``。"""

    hp_max_bonus: int = Field(default=0, ge=0, le=_MAX_SEAT_BONUS)
    """常驻**体力上限 +N**（开局写定、局内不变：不发 ``hp_max_change``）。"""

    starting_hand_size: int | None = Field(default=None, ge=1)
    """本座位的**起始手牌数**（M8 票 05 / spec §8）：``None`` = 回落全桌
    :attr:`RuleConfig.starting_hand_size`。

    逐座位而非全桌一个值，是因为兵座要按 ``troop.start_hand`` 起手（默认 2 张）；缺省
    ``None`` 让老 PvE 座位表与"只是一个合成武将"的用例不用写它。
    """

    armor: int = Field(default=0, ge=0)
    """开局**护甲**（M8 票 05 / spec §8）：进 header、开局写进 ``Player.armor``。

    值域上界是引擎的 :data:`~sgs.state.ARMOR_CAP`（5），由
    :meth:`_the_starting_armor_fits_the_engine_cap` 判（``sgs.data`` 不能模块级 import
    ``sgs.state``：后者反向依赖前者，故延迟 import 那一个常量）。
    """

    draw_bonus: int = Field(default=0, ge=0, le=_MAX_SEAT_BONUS)
    """常驻**摸牌阶段 +N**（``DRAW_COUNT`` 挂点上的座位项）。"""

    slash_damage_bonus: int = Field(default=0, ge=0, le=_MAX_SEAT_BONUS)
    """常驻**造成伤害 +N**（``DAMAGE_DEAL_AMOUNT`` 挂点上的座位项；【杀】等牌的伤害同样吃）。"""

    kingdom: Kingdom | None = None
    gender: Gender | None = None

    @model_validator(mode="after")
    def _a_composite_seat_carries_its_template_name(self) -> "PveSeat":
        """``hero`` 为空 = 合成武将：``name`` 是它**唯一**的身份事实（模板名）。

        有武将的座位可以留空名字（显示取自武将表），故这一条只在没有武将时成立。
        """
        if self.hero is None and not self.name.strip():
            raise ValueError(
                "合成武将必须有 name（hero 为空时它就是模板名）："
                "敌人不是武将表记录，名字没有别处可取"
            )
        return self

    @model_validator(mode="after")
    def _the_initial_hp_fits_under_the_effective_maximum(self) -> "PveSeat":
        """``hp`` 可以低于但**不得高于**有效上限（``hp_max + hp_max_bonus``）。"""
        ceiling = self.hp_max + self.hp_max_bonus
        if self.hp > ceiling:
            raise ValueError(
                f"hp = {self.hp} 越过了有效体力上限 {ceiling}"
                f"（hp_max {self.hp_max} + hp_max_bonus {self.hp_max_bonus}）："
                "初始体力可以不满，但不能超过上限"
            )
        return self

    @model_validator(mode="after")
    def _the_starting_armor_fits_the_engine_cap(self) -> "PveSeat":
        """``armor`` 的上界 = 引擎的 :data:`~sgs.state.ARMOR_CAP`（M8 票 05 / spec §8）。

        **延迟 import**：``sgs.state`` 反向依赖 ``sgs.data``（座位模型在 header 里），
        模块级 import 会成环；护甲上限的唯一真源仍是 ``sgs.state.models.ARMOR_CAP``，
        这里不另写一个 5。开局写入走 ``sgs.effects.apply_armor``，它自己也会对越界抛错——
        这一关让"读档 / 手写 header"在**构造期**就红，而不是开局写到一半。
        """
        from sgs.state import ARMOR_CAP

        if self.armor > ARMOR_CAP:
            raise ValueError(
                f"armor = {self.armor} 越过引擎护甲上限 {ARMOR_CAP}："
                "开局护甲走 apply_armor（它只接受 [0, ARMOR_CAP]）"
            )
        return self


class PveConfig(BaseModel):
    """PvE 的一场战斗：阵营、主角、逐场胜负条件、Boss、开局授予与逐座位合成武将。

    全部**进 header**（票 01 §2 的裁定）：阵营与胜负条件不进记录流的话，录像重建不出
    同一场。``identities`` 只收 :attr:`~sgs.data.Identity.ALLY` /
    :attr:`~sgs.data.Identity.ENEMY`——身份局的四值在这里没有位置（那四条规则在 PvE
    全部不生效）。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    variant: Literal["doudizhu"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    """本场 PvE 的**变体**（doudizhu 票 04 / spec §2.1）：``None`` = 普通 PvE，
    ``"doudizhu"`` = 3 人斗地主（农民 = ``ALLY``、地主 = ``ENEMY``）。

    ``exclude_if`` 让 ``None`` **不进序列化**：既有 6 条 PVE 金录像的首行因此逐字节不变
    （旧 header 里没有 ``variant`` 这个键），标准局的 ``pve: null`` 也不动。变体只由接入层
    的斗地主建局分支写，剧本编译器 / 剧本编辑器不产生它（保持 ``None``）。
    """

    identities: tuple[Identity, ...]
    """逐座位的阵营（长度 = ``player_count``，由 :class:`RuleConfig` 交叉校验）。"""

    principal: int
    """主角座位：它阵亡即本场失败（网页层把人类座位映射进来）。"""

    protected_ally: int | None = None
    """受保护队友：它阵亡同样判败；必须是一个 ``ALLY`` 座位且不是主角。"""

    victory: PveVictory
    """逐场胜负条件（四类之一，见 :class:`PveVictoryKind`）。"""

    boss: int | None = None
    """Boss 座位：只属于 ``SLAY_BOSS``，且必须是 ``ENEMY``。"""

    grants: tuple[SkillGrant, ...] = ()
    """战斗开局的技能 / 遗物授予（M7 票 09 落地：校验矩阵见
    :meth:`_grants_fit_the_growth_limits`，开局写入见 ``engine.game._apply_opening_grants``）。"""

    seats: tuple[PveSeat, ...] = ()
    """逐座位合成武将与属性加成（M7 票 10；语义与校验见 :meth:`_seats_line_up_with_the_identities`）。"""

    def seats_of(self, side: Identity) -> tuple[int, ...]:
        """属于 ``side`` 的座位（座位升序，**含已阵亡者**）。

        胜负的 ``winners`` 要列出全侧座位（与身份局同口径），故这里不筛存活。
        """
        return tuple(seat for seat, identity in enumerate(self.identities) if identity is side)

    @model_validator(mode="after")
    def _the_doudizhu_variant_has_its_own_shape(self) -> "PveConfig":
        """``variant == "doudizhu"`` 的**整张校验矩阵**（doudizhu 票 04 / spec §2.1 / Q17）。

        斗地主是 PvE 的变体而不是新 ``Mode``：身份仍是友 / 敌（农民 = 友、地主 = 敌），
        但两侧的配比、胜负与「谁阵亡判负」都和普通 PvE 不同，故变体一置就逐条 fail-closed：

        1. 恰好 3 座（``player_count == 3`` 那一格由 :class:`RuleConfig` 经
           ``len(identities)`` 对位兑现；这里先钉住身份表的长度）；
        2. ``identities`` **恰为** 2 个 ``ALLY``（农民）+ 1 个 ``ENEMY``（地主）——
           普通 PvE 的"至少 1 友 1 敌"在这里不够：3 人斗地主没有第三个阵营；
        3. ``principal ∈ ALLY``（占位：斗地主的求解器不读它，"最低座号的友"是接入层的
           建局约定，不是配置形状的校验条件）；
        4. ``protected_ally is None``（没有受保护队友，"谁阵亡判负"对该变体不适用）；
        5. ``victory.kind is ROUT``、``rounds is None``、``boss is None``（斗地主只全歼，
           没有轮次上限、没有 Boss）。

        普通 PvE（``variant is None``）一条都不进：老配置与 `PveVictoryKind` 的四类条件
        照旧。本校验器排在其它 PvE 校验器**之前**，故变体形状的错先由这里点名报出。
        """
        if self.variant is None:
            return self
        if len(self.identities) != 3:
            raise ValueError(
                f'variant = "doudizhu" 必须恰好 3 座（2 农民 + 1 地主）：'
                f"identities 实得 {len(self.identities)} 座"
            )
        allies = self.seats_of(Identity.ALLY)
        enemies = self.seats_of(Identity.ENEMY)
        if len(allies) != 2 or len(enemies) != 1:
            raise ValueError(
                f'variant = "doudizhu" 的 identities 必须恰为 2 个 ally（农民）'
                f"+ 1 个 enemy（地主）：实得 ally {len(allies)} / enemy {len(enemies)}"
            )
        if self.principal not in allies:
            raise ValueError(
                f'variant = "doudizhu" 的 principal 必须是一个 ally（农民）座位：'
                f"实得 principal = {self.principal}，ally 座位是 {allies}"
            )
        if self.protected_ally is not None:
            raise ValueError(
                'variant = "doudizhu" 不接受 protected_ally（没有受保护队友；'
                "普通 PvE 的「受保护队友阵亡 ⇒ 敌方胜」不适用于该变体）"
            )
        if self.victory.kind is not PveVictoryKind.ROUT:
            raise ValueError(
                f'variant = "doudizhu" 只接受 victory.kind = rout（全歼）：'
                f"实得 {self.victory.kind.value}"
            )
        if self.victory.rounds is not None:
            raise ValueError(
                'variant = "doudizhu" 不接受 rounds（斗地主只全歼，没有轮次上限）'
            )
        if self.boss is not None:
            raise ValueError(
                'variant = "doudizhu" 不接受 boss（不是 slay_boss，地主由 identities 自证）'
            )
        return self

    @model_validator(mode="after")
    def _seats_line_up_with_the_identities(self) -> "PveConfig":
        """座位表要么**整份缺席**，要么**逐座位齐全**（M7 票 10）。

        - 空 = 老 PvE 局的形态（票 07/08/09），不强制升级；
        - 非空 ⇒ 长度必须等于 ``identities`` 的长度：两张表是**同一批座位**的两面
          （谁友谁敌 / 每座是谁），错位一格就会把敌人的属性装到友军身上。

        与 ``player_count`` 的对位由 :meth:`RuleConfig._pve_section_matches_the_mode`
        经 ``identities`` 那一关兑现——**座位数的唯一真源仍是 ``player_count``**。
        """
        if self.seats and len(self.seats) != len(self.identities):
            raise ValueError(
                f"seats 的长度必须等于 identities 的长度："
                f"实得 {len(self.seats)} vs {len(self.identities)}"
                "（座位表与阵营表是同一批座位的两面）"
            )
        return self

    @model_validator(mode="after")
    def _only_the_two_campaign_sides(self) -> "PveConfig":
        """``identities`` 只收友 / 敌：主公之类落到两侧之外会被胜负判定静默漏掉（fail-open）。"""
        for seat, identity in enumerate(self.identities):
            if identity not in _PVE_SIDES:
                raise ValueError(
                    f"identities[{seat}] 必须是 ally / enemy（实得 {identity.value}）："
                    "身份局的四值只在身份局里成立"
                )
        return self

    @model_validator(mode="after")
    def _both_sides_exist(self) -> "PveConfig":
        if not self.seats_of(Identity.ALLY) or not self.seats_of(Identity.ENEMY):
            raise ValueError("PvE 阵营至少要有 1 名友方（ally）与 1 名敌方（enemy）")
        return self

    @model_validator(mode="after")
    def _principal_leads_the_ally_side(self) -> "PveConfig":
        if not 0 <= self.principal < len(self.identities):
            raise ValueError("principal 必须落在 [0, len(identities)) 内")
        if self.identities[self.principal] is not Identity.ALLY:
            raise ValueError("principal 必须是 ally 座位（主角阵亡 = 本场失败）")
        return self

    @model_validator(mode="after")
    def _protected_ally_is_a_second_ally(self) -> "PveConfig":
        if self.protected_ally is None:
            return self
        if not 0 <= self.protected_ally < len(self.identities):
            raise ValueError("protected_ally 必须落在 [0, len(identities)) 内")
        if self.protected_ally == self.principal:
            raise ValueError("protected_ally 不能是 principal 自己")
        if self.identities[self.protected_ally] is not Identity.ALLY:
            raise ValueError("protected_ally 必须是 ally 座位")
        return self

    @model_validator(mode="after")
    def _boss_belongs_to_the_victory_condition(self) -> "PveConfig":
        if self.victory.kind is not PveVictoryKind.SLAY_BOSS:
            if self.boss is not None:
                raise ValueError("boss 只属于 slay_boss 这类胜利条件")
            return self
        if self.boss is None:
            raise ValueError("slay_boss 必须带上 boss 座位")
        if not 0 <= self.boss < len(self.identities):
            raise ValueError("boss 必须落在 [0, len(identities)) 内")
        if self.identities[self.boss] is not Identity.ENEMY:
            raise ValueError("boss 必须是 enemy 座位")
        return self

    @model_validator(mode="after")
    def _round_limit_belongs_to_the_victory_condition(self) -> "PveConfig":
        rounds = self.victory.rounds
        if self.victory.kind in _ROUND_BASED:
            if rounds is None:
                raise ValueError(f"{self.victory.kind.value} 必须带上 rounds（轮次上限 N）")
            if rounds < 1:
                raise ValueError("rounds 必须是正整数轮次")
        elif rounds is not None:
            raise ValueError(f"{self.victory.kind.value} 不接受 rounds")
        return self

    @model_validator(mode="after")
    def _grants_fit_the_growth_limits(self) -> "PveConfig":
        """开局授予的**整张校验矩阵**（M7 票 09；票 02 §10.5 / 票 03 §3）。

        位置不变（票 01 已钉：``grants`` 必须在 header 里，否则录像重建不出同一局），
        本校验器只往下填语义。逐条 fail-closed：

        1. ``seat`` 落在 ``[0, len(identities))``——越界座位会在 ``build_initial`` 变成越界写；
        2. ``id`` 在 ``CATALOG`` 里（**三档来源同一条判据**：``kind`` 只说这条 id 走哪根
           载体，不改变"它必须是已登记的技能 / 遗物"这个要求）；
        3. 每座位的**技能**：主角 ≤ 4、非主角（AI 队友 / 敌人）≤ 6，**只数 ``kind="skill"``**；
           **遗物**每座 ≤ 6，只数 ``kind="relic"``（都是逐座位，不是全场总量；技能上限按
           **座位角色**分岔，票 03 D7）。``kind="global"``（模式规则技能）**不占任何预算**
           ——它既不出战也不进遗物栏（doudizhu 票 06 / spec §2.5）；
        4. 同一座位的同一 ``id`` 只许出现一次（跨 ``kind`` 也算重复：同一条效果不能既算
           出战技能又算遗物，也不能再走 ``global`` 抄一份）；
        5. 遗物**只授给主角座位**——遗物栏属于玩家本人，AI 队友 / 敌人不拿遗物。判据是
           ``kind == "relic"`` ⇒ ``kind="global"`` 不受这条门；
        6. **NPC 技能只授敌方座位**（M7 票 27；票 02 §7）——载体为 ``NPC`` 的 id（四条
           ``npc.*``）落在 ``ALLY`` 座位上 ⇒ 拒。判据是**载体**而不是 ``kind``：把一条
           NPC id 塞进遗物位送给主角同样拒（座位 0 是主角，"遗物只授主角"那条会放行，
           拦住它的是这一条）。**唯一的例外是 ``kind="global"``**：全局规则技能不落成长 /
           模板面（写 ``Player.global_skills``、来源 ``GLOBAL``），故这条座位角色门不作用
           于它（doudizhu 票 06 的票面口径）。

        ``kind="global"`` 走的就是上面 1 / 2 / 4 三条（+ "不是遗物 / NPC 座位门"），
        没有自己的新上限：今天只有地主的两条模式规则技能走这一档，条目归票 07。
        """
        if not self.grants:
            return self
        from sgs.skills import npc_skill_ids

        seats = len(self.identities)
        catalog_ids = _catalog_skill_ids()
        npc_ids = npc_skill_ids()
        for index, grant in enumerate(self.grants):
            if not 0 <= grant.seat < seats:
                raise ValueError(
                    f"grants[{index}].seat = {grant.seat} 越界：必须落在 "
                    f"[0, {seats}) 内（identities 的长度就是座位数）"
                )
            if grant.id not in catalog_ids:
                raise ValueError(
                    f"grants[{index}].id = {grant.id!r} 不在 CATALOG 里："
                    f"{grant.kind} 授予必须点名一个已登记的技能 / 遗物"
                )
        counts: dict[tuple[int, str], int] = {}
        for grant in self.grants:
            if grant.kind == "global":
                # 模式规则技能不占预算（doudizhu 票 06）：它既不出战也不进遗物栏，
                # 故不计数、不设上限——预算只数 `"skill"`（主角 4 / 非主角 6）与 `"relic"`。
                continue
            key = (grant.seat, grant.kind)
            counts[key] = counts.get(key, 0) + 1
            if grant.kind == "relic":
                limit = _MAX_RELIC_GRANTS_PER_SEAT
                label, unit = "遗物", "件"
                scope = f"每座遗物栏 {_MAX_RELIC_GRANTS_PER_SEAT} 件"
            else:
                limit = _max_skill_grants_per_seat(
                    seat=grant.seat, principal=self.principal
                )
                label, unit = "技能", "条"
                scope = "主角 4 / AI 座位 6（4 条初始 + 最多 2 条随机）"
            if counts[key] > limit:
                raise ValueError(
                    f"座位 {grant.seat} 的{label}授予最多 {limit} {unit}"
                    f"（实得 {counts[key]}）：{scope}，逐座位上限，不是全场总量"
                )
        seen: set[tuple[int, str]] = set()
        for grant in self.grants:
            key = (grant.seat, grant.id)
            if key in seen:
                raise ValueError(
                    f"座位 {grant.seat} 重复授予了 {grant.id!r}："
                    "同一座位的同一个 id 只许出现一次"
                )
            seen.add(key)
        for grant in self.grants:
            if grant.kind == "relic" and grant.seat != self.principal:
                raise ValueError(
                    f"遗物只能授给主角座位（principal = {self.principal}）："
                    f"grants 里的遗物落在座位 {grant.seat}"
                )
        for grant in self.grants:
            if (
                grant.kind != "global"
                and grant.id in npc_ids
                and self.identities[grant.seat] is not Identity.ENEMY
            ):
                raise ValueError(
                    f"NPC 技能只能授给敌方座位（enemy）：座位 {grant.seat} 是 "
                    f"{self.identities[grant.seat].value}，却拿到 {grant.id!r}"
                    "（票 02 §7：npc.* 只进敌人模板 / 敌方座位的 grants）"
                )
        return self


class RuleConfig(BaseModel):
    """M1 的规则配置：模式级参数 + 模式账 + PvE 那一节，值域即冻结面。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    player_count: Literal[2, 3, 4, 5, 6, 7, 8] = 2
    """模式第一参数；值域 = 2~8。

    人数**不是**模式判据（用户 2026-11-19 裁定）：能不能用这个人数，取决于本模式
    的构成表里有没有这一档布局（见 :meth:`_mode_layout_exists`）。
    """

    starting_hand_size: int = Field(default=4, ge=1)
    """起始手牌张数（票 13 §2：模式级配置项，不写死在引擎里）。"""

    first_seat: int = Field(default=0, ge=0)
    """先手座位（票 13 §2：座位序、可配置、**不随机**）。

    身份局里语义被主公座位取代（票 13 §1）：先手 = 主公座位，故此处必须保持默认 ``0``。
    """

    mode: Mode = Mode.NO_IDENTITY
    """本局的模式（票 07 起是**字段**，进 header）。

    缺省不写时由 :meth:`_derive_mode_from_the_seat_count` 按座位数派生——2 = 无身份局、
    其余 = 身份局——既有调用点与 60 条录像因此不用改一行。PvE 必须显式声明：
    3 人局既可能是身份局也可能是 PvE，人数推不出模式。
    """

    pve: PveConfig | None = None
    """PvE 的逐场配置；标准局恒 ``None``（header 里就是 ``pve: null``）。"""

    @model_validator(mode="before")
    @classmethod
    def _derive_mode_from_the_seat_count(cls, data: Any) -> Any:
        """缺省模式 = 座位数的函数（票 13 §1 的旧口径，票 07 保留为**缺省值**）。

        v2 录像与既有调用点都不写 ``mode``；这里把缺省补成派生值，于是"读旧 header"
        与"写新 header"走的是同一条推导，不需要另建一个 v1 式读取器。
        """
        if isinstance(data, Mapping) and "mode" not in data:
            count = data.get("player_count", 2)
            derived = Mode.NO_IDENTITY if count == 2 else Mode.IDENTITY
            return {**data, "mode": derived}
        return data

    @model_validator(mode="after")
    def _first_seat_within_seats(self) -> "RuleConfig":
        if not 0 <= self.first_seat < self.player_count:
            raise ValueError("first_seat 必须落在 [0, player_count) 内")
        return self

    @model_validator(mode="after")
    def _first_seat_follows_the_mode(self) -> "RuleConfig":
        if self.mode is Mode.IDENTITY and self.first_seat != 0:
            raise ValueError("身份局的先手是主公座位，first_seat 不得预设（票 13 §1）")
        return self

    @model_validator(mode="after")
    def _mode_layout_exists(self) -> "RuleConfig":
        """fail-closed：**本 mode 的构成表里有没有这个人数的布局**（票 07 的校验矩阵）。

        无身份局的构成表是 :data:`~sgs.data.NO_IDENTITY_LAYOUTS`（只有 2 人档）、身份局是
        :data:`~sgs.data.IDENTITY_ROSTERS`（4~8）；PvE 的布局由 ``pve.identities`` 自证，
        故它只看长度对不对得上（下一条）。判据不写"2 / 4~8"这类人数区间：人数不是模式判据。
        """
        if self.mode is Mode.PVE:
            return self
        layouts = NO_IDENTITY_LAYOUTS if self.mode is Mode.NO_IDENTITY else IDENTITY_ROSTERS
        if self.player_count in layouts:
            return self
        raise ValueError(
            f"{_MODE_LABELS[self.mode]}没有 {self.player_count} 人布局"
            f"（构成表只有 {sorted(layouts)} 人档）；"
            "人数不是模式判据——要这个人数请显式声明能容纳它的 mode（如 pve）"
        )

    @model_validator(mode="after")
    def _pve_section_matches_the_mode(self) -> "RuleConfig":
        """PvE 这一节与模式**互为条件**：缺一即拒，且布局长度必须自证（票 07）。"""
        if self.pve is not None and self.mode is not Mode.PVE:
            raise ValueError(f"pve 配置只属于 PvE 模式（本局 mode = {self.mode.value}）")
        if self.mode is Mode.PVE:
            if self.pve is None:
                raise ValueError("PvE 模式必须带 pve（阵营 / 主角 / 胜负条件要进 header 自证）")
            if self.pve.variant == "doudizhu" and self.player_count != 3:
                raise ValueError(
                    f'variant = "doudizhu" 必须恰好 3 座：player_count 实得 {self.player_count}'
                    "（两名农民 + 一名地主）"
                )
            if len(self.pve.identities) != self.player_count:
                raise ValueError(
                    f"pve.identities 的长度必须等于 player_count："
                    f"实得 {len(self.pve.identities)} vs {self.player_count}"
                )
        return self


def validate_rule_config(raw: Mapping[str, Any]) -> RuleConfig:
    """从进料边界构造规则配置；不合法即抛聚合的 :class:`DataLoadError`。

    与内容包加载同姿态：错误带位置与期望/实得，一次报完，绝不半接受。
    """
    try:
        return RuleConfig.model_validate(dict(raw))
    except ValidationError as exc:
        errors = []
        for detail in exc.errors():
            path = "/" + "/".join(str(part) for part in detail["loc"]) if detail["loc"] else "/"
            errors.append(
                LoadError(
                    file="<rule_config>",
                    loc=path,
                    expected="符合报错说明的取值（见 rule_config 约束）",
                    got=detail.get("msg", "非法取值"),
                    rule_id=f"rule_config.{detail['type']}",
                )
            )
        raise DataLoadError(errors) from exc

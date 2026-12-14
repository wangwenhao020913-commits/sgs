"""山包·左慈：【化身】/【新生】（shan-baozuoci 票 04）。

牌面（用户 `技能.txt`，OL 现行，逐字）::

    化身 ①游戏开始时，你随机获得两张武将牌作为“化身”牌，然后你选择其中一张“化身”牌的一个技能
         （仅限无标签技能、锁定技）并亮出之，然后你视为拥有此技能，且性别和势力视为与“化身”牌相同。
         ②回合开始或结束时，你可以重新进行一次“化身”。
    新生 当你受到1点伤害后，若你有技能“化身”，你可以随机获得一张新的“化身”牌。

结算按《三國殺官方規則集 2018.3-16》左慈条 + 用户 2026-11-13 的五条裁定：

- **技能范围** = 无标签技能 + 锁定技（数据侧 `skill_type == NORMAL`；限定 / 觉醒 / 主公除外）；
- **② 只重选**：不重抽，只有【新生】往库里加牌；
- **性别 / 势力** 随当前化身牌；失去【化身】回男 / 群（非死亡收尾今天不可达，见
  `.scratch/shan-baozuoci/issues/03-c1-skill-lifecycle-callback.md`）；
- **化身牌只有自己可见**（票 05 的外观组件负责显示）；
- **换化身 = 失去旧技能 + 获得新技能**：走 `Engine.revoke_skill`（可逆，不写 `lost_skills`）+
  `grant_skill`；死亡时手里化身牌回堆（`Engine.clear_avatar_cards`，票 02）。

形状（`shapes.md` §2 第 79 行）：L0 强制段 + 手写选择循环（样板 = 自制包·无名【天成】）；
② 用帧外时机钩子（`TURN_START` / `TURN_END`），新生用逐点钩子（`per_point`）。

界左慈（jie-shan-batch 票 04）住在同一个模块里 —— 两条都走 §3.4 复用快速通道：

- **化身 = B 档小改**：① 开局抽 **3 张**（标版 2 张）；② 先问「选择一项」再分两支 ——
  选项 1 = 标版 ② 的整段（AVATAR 组件重选技能），选项 2 = **移去至多两张不为亮出的
  “化身”牌，然后获得等量的新“化身”牌**（`Engine.remove_avatar_cards` → `draw_hero_cards`
  → `gain_avatar_cards`；不换技能、不改性别 / 势力）。
- **新生 = C 档同文对**：牌面逐字同文、同一零步流水线；只有「若你有技能“化身”」那条前提
  按**本版** 化身 id 现建（`_xinsheng_condition_for`）。
"""

from __future__ import annotations

from typing import Any

from sgs.data import (
    SkillType,
    hero_by_id,
    hero_card_skill_id,
    hero_skill_id,
    hero_skill_name,
)
from sgs.timing import Timing

from .catalog import MATCH_OWNER_KEY, AppearanceKind, CarrierKind, Hook, SkillDef
from .catalog import resolve_instances
from .flow import PickOption, SkillFlow

__all__ = [
    "HUASHEN",
    "HUASHEN_REQUIREMENT",
    "JIE_HUASHEN",
    "JIE_HUASHEN_OPTIONS",
    "JIE_HUASHEN_OPTION_TEXTS",
    "JIE_HUASHEN_REQUIREMENT",
    "JIE_HUASHEN_STEP_REQUIREMENTS",
    "JIE_XINSHENG",
    "JIE_ZUOCI",
    "XINSHENG",
    "XINSHENG_REQUIREMENT",
    "avatar_skill_rows",
    "current_avatar_skill",
    "eligible_skill_ids",
    "jie_zuoci_skill_definitions",
    "revealed_avatar_card",
    "skill_name_on",
    "zuoci_skill_definitions",
]

ZUOCI = "zuoci"

HUASHEN = hero_skill_id(ZUOCI, "huashen")
XINSHENG = hero_skill_id(ZUOCI, "xinsheng")

HUASHEN_REQUIREMENT = (
    "游戏开始时，你随机获得两张武将牌作为“化身”牌，然后你选择其中一张“化身”牌的一个技能"
    "（仅限无标签技能、锁定技）并亮出之，然后你视为拥有此技能，且性别和势力视为与“化身”牌相同；"
    "回合开始或结束时，你可以重新进行一次“化身”"
)
XINSHENG_REQUIREMENT = (
    "当你受到1点伤害后，若你有技能“化身”，你可以随机获得一张新的“化身”牌"
)

_HUASHEN_START = f"{HUASHEN}:start"
_HUASHEN_AGAIN = f"{HUASHEN}:again"
_HUASHEN_DRAWN = "huashen:drawn"
_HUASHEN_ASKED = "huashen:asked"

# ---------------------------------------------------------------------------
# 界左慈（jie-shan-batch 票 04；B 档小改 + C 档同文对）
# ---------------------------------------------------------------------------

JIE_ZUOCI = "jie_zuoci"

JIE_HUASHEN = hero_skill_id(JIE_ZUOCI, "huashen")
JIE_XINSHENG = hero_skill_id(JIE_ZUOCI, "xinsheng")

JIE_HUASHEN_REQUIREMENT = (
    "游戏开始时，你随机获得三张武将牌作为“化身”牌，然后你选择其中一张“化身”牌的一个技能并亮出之，"
    "然后你视为拥有此技能，且性别和势力视为与“化身”牌相同；"
    "回合开始或结束时，你可以选择一项：1.重新进行一次“化身”；"
    "2.移去至多两张不为亮出的“化身”牌，然后获得等量的新“化身”牌"
)
"""界版【化身】的牌面整句（素材盘逐字；与标版 `HUASHEN_REQUIREMENT` 显式区分 —— A4）。"""

JIE_HUASHEN_OPTION_AGAIN = "huashen_again"
JIE_HUASHEN_OPTION_SWAP = "huashen_swap"
JIE_HUASHEN_OPTIONS: tuple[str, ...] = (
    JIE_HUASHEN_OPTION_AGAIN,
    JIE_HUASHEN_OPTION_SWAP,
)
"""界版【化身】② 的两个选项 id（闭集；与 `options.js:OPTION_LABELS` 的键一一对应）。"""

JIE_HUASHEN_OPTION_TEXTS: dict[str, str] = {
    JIE_HUASHEN_OPTION_AGAIN: "重新进行一次“化身”",
    JIE_HUASHEN_OPTION_SWAP: "移去至多两张不为亮出的“化身”牌，然后获得等量的新“化身”牌",
}
"""选项按钮上的显示文本（逐字按牌面；前端 `OPTION_LABELS` 必须逐字同文）。"""

JIE_HUASHEN_STEP_REQUIREMENTS: dict[str, str] = {
    "choice": "选择一项：1.重新进行一次“化身”；2.移去至多两张不为亮出的“化身”牌，然后获得等量的新“化身”牌",
    "avatar": "移去至多两张不为亮出的“化身”牌",
}
"""界版【化身】逐步文案（键 = 询问 id 冒号后那段；`choice` = 选择一项、`avatar` = 多选面）。"""

_JIE_HUASHEN_START = f"{JIE_HUASHEN}:start"
_JIE_HUASHEN_SKILL = f"{JIE_HUASHEN}:skill"
_JIE_HUASHEN_AVATAR = f"{JIE_HUASHEN}:avatar"
_JIE_HUASHEN_CHOICE = "jie_huashen:choice"
_JIE_HUASHEN_DRAWN = "jie_huashen:drawn"
_JIE_HUASHEN_ASKED = "jie_huashen:asked"
_JIE_HUASHEN_DONE = "jie_huashen:done"
_JIE_HUASHEN_SWAPPED = "jie_huashen:swapped"
"""帧私有键（带 `jie_` 前缀：标 / 界两条同短 id 技能各记各的）。

**`_JIE_HUASHEN_CHOICE`（「选择一项」那一问）故意用「解析不到化身 `SkillDef`」的
`skill_id`**：`step_option_key` 取短 id ⇒ 流水线步骤的询问 id 会是 `huashen:<key>`，而
`projection._definition_of` 按短 id 扫目录会命中标版 `hero.zuoci.huashen`（它声明了
`appearance=AVATAR`）⇒ **任何** `SELECT_OPTION` 询问都会被挂上外观组件载荷（组件在、
选项却不是技能行 ⇒ 死路）。这个 id 的 head 既不是全限定 id 也不是目录里任何短 id
⇒ `_appearance_kind_of_query` 返回 `None`（既不挂组件、也不抹载荷 —— 它本来就只有两个
公开选项）。`_skill_of_query` 仍靠引擎问时定格的 `ask_skill` 认界版 化身，
`step_requirements` 按冒号后那段查得到。

**`_JIE_HUASHEN_AVATAR`（「移去哪些化身牌」的多选面）反过来必须解析到界版 化身**：
那是 `SELECT_OPTIONS`（`projection` 只给单选面挂 `appearance`），而 `_appearance_kind_of_query`
认它 ⇒ 非持有者的载荷被整份抹掉（选项就是化身牌名 —— 参见 `_mask_private_ask`）。
"""


# ---------------------------------------------------------------------------
# 候选面：手里的化身牌 × 每张牌的合格技能
# ---------------------------------------------------------------------------


def avatar_skill_rows(
    hero_id: str, *, pack_id: str
) -> tuple[tuple[str, bool], ...]:
    """一张化身牌上**列出来**的技能与它是否**合格**：``((skill_id, eligible), ...)``。

    两条判据分开，因为它们是两件事（用户 2026-11-13 的 Q4）：

    - **列出** = 非 ☆ 条目（``granted_by is None``）。☆ 技能觉醒前根本不在武将牌上，
      化身也拿不到它，故连"置灰"都不该出现；
    - **合格** = ``skill_type is SkillType.NORMAL``——**限定技 / 觉醒技 / 主公技除外**，
      锁定技照收（锁定是另一条轴，数据侧仍是 ``NORMAL``）。不合格的**列出来但置灰**
      （带完整描述、点不动），玩家才看得出"这张牌为什么不能用"。

    投影的外观组件（`sgs_web.projection` 的 ``AVATAR`` 构造器）与引擎自己的候选面
    （:func:`eligible_skill_ids`）读**同一份**判据，前端不抄第二份。
    """
    hero = hero_by_id(hero_id, pack_id=pack_id)
    if hero is None:
        return ()
    return tuple(
        # 票 07：候选 id 走数据层唯一派生口——条目可能带显式 skill_id（引用别的武将名下
        # 已登记的技能），按短 id 重拼会给出一个不在 CATALOG 里的幽灵 id，化身牌就选不到。
        (hero_card_skill_id(hero, skill), skill.skill_type is SkillType.NORMAL)
        for skill in hero.skills
        if skill.granted_by is None
    )


def eligible_skill_ids(hero_id: str, *, pack_id: str) -> tuple[str, ...]:
    """一张化身牌上**合格**的技能（数据文件序）——化身①/② 的候选闭集。"""
    return tuple(
        skill_id for skill_id, eligible in avatar_skill_rows(hero_id, pack_id=pack_id) if eligible
    )


def _pairs(state: Any, owner: int) -> tuple[tuple[str, str], ...]:
    """（化身牌 id, 合格技能 id）的全部组合，按手里化身牌的顺序。"""
    out: list[tuple[str, str]] = []
    for hero_id in tuple(state.player(owner).avatar_cards):
        for skill_id in eligible_skill_ids(hero_id, pack_id=state.pack_id):
            out.append((hero_id, skill_id))
    return tuple(out)


def skill_name_on(hero: Any, skill_id: str) -> str:
    """技能 id → 它在这张**武将牌**上的中文名（查不到 ⇒ 短 id）。

    实现只经 :func:`sgs.data.hero_skill_name`（数据层唯一读取口）：询问的选项文本
    （``武将名·技能名``）与外观组件的第二行都读它。**不按末段撞** ``HeroSkill.id``——
    显式 ``skill_id`` 条目的行键与目标技能末段可以不同（diy-heroes 票 08 A：``my_wusheng``
    → ``hero.jie_guanyu.wusheng``，名字必须是「武圣」而不是行键）。
    """
    return hero_skill_name(hero, skill_id)


def _option_texts(state: Any, pairs: tuple[tuple[str, str], ...]) -> dict[str, str]:
    """选项显示文本：``武将名·技能名``（引擎给，前端不抄第二份）。"""
    texts: dict[str, str] = {}
    for hero_id, skill_id in pairs:
        hero = hero_by_id(hero_id, pack_id=state.pack_id)
        if hero is None:
            continue
        texts[skill_id] = f"{hero.name}·{skill_name_on(hero, skill_id)}"
    return texts


def current_avatar_skill(state: Any, owner: int) -> str | None:
    """当前“视为拥有”的那条化身技能：授予表里、且属于手里某张化身牌的合格技能。

    不另存一份字段（票 02 的口径）：它可由 `avatar_cards` + `granted_skills` 派生；
    左慈今天没有别的“获得技能”来源，派生判据不会误命中。
    """
    held = {skill_id for _hero_id, skill_id in _pairs(state, owner)}
    for skill_id in state.player(owner).granted_skills:
        if skill_id in held:
            return skill_id
    return None


def _has_huashen(state: Any, owner: int, skill_id: str = HUASHEN) -> bool:
    """座位此刻是否**在解析中**拥有【化身】（失效 / 失去都不算）。

    ``skill_id`` 参数化（jie-shan-batch 票 04）：界左慈【新生】的「若你有技能“化身”」要认
    **本版**那条化身（`hero.jie_zuoci.huashen`），不是标版 id。缺省 = 标版（既有调用零变化）。
    """
    return any(
        instance.owner == owner and instance.skill_id == skill_id
        for instance in resolve_instances(state)
    )


def revealed_avatar_card(state: Any, owner: int) -> str | None:
    """**亮出的**化身牌：当前视为拥有其（合格）技能的**来源牌**（界左慈【化身】② 用）。

    派生（不新增状态字段）：`current_avatar_skill` 命中的那条技能属于手里哪张化身牌，那张
    就是「亮出的」；还没有亮出的技能（① 没选到 / 已失去）⇒ ``None``（此时**全部**化身牌都算
    未亮出）。全池「两条可用化身牌共享同一合格技能 id」今天 0 例（数据断言钉住）⇒ 来源唯一。
    """
    skill_id = current_avatar_skill(state, owner)
    if skill_id is None:
        return None
    for hero_id in tuple(state.player(owner).avatar_cards):
        for candidate, eligible in avatar_skill_rows(hero_id, pack_id=state.pack_id):
            if eligible and candidate == skill_id:
                return hero_id
    return None


def _apply(host: Any, frame: Any, owner: int, skill_id: str) -> None:
    """换化身：失去旧技能（可逆）+ 获得新技能 + 写性别 / 势力。选同一条 ⇒ 零动作。"""
    current = current_avatar_skill(host.state, owner)
    if current == skill_id:
        return
    if current is not None:
        host.revoke_skill(owner, current, frame=frame)
    hero_id = next(
        hero_id
        for hero_id, candidate in _pairs(host.state, owner)
        if candidate == skill_id
    )
    host.grant_skill(owner, skill_id, frame=frame)
    hero = hero_by_id(hero_id, pack_id=host.state.pack_id)
    if hero is not None:
        host.set_gender(owner, hero.gender)
        host.set_kingdom(owner, hero.kingdom)


def _ask_choice(
    host: Any, frame: Any, owner: int, *, skill_id: str, timing: Timing, optional: bool
) -> Any:
    """发一次“选化身牌的一个技能”的选项询问；返回答案 / ``"stay"`` / ``None``（无候选）。"""
    pairs = _pairs(host.state, owner)
    options = tuple(dict.fromkeys(skill for _hero, skill in pairs))
    if not options and not optional:
        # 强制段（化身①）没有合法答案 ⇒ 整条不出现（死路不算兜底）。
        return None
    answer = host.ask_option(
        frame,
        owner,
        timing,
        skill_id=skill_id,
        options=options,
        optional=optional,
        option_texts=_option_texts(host.state, pairs),
    )
    if host.suspended(answer):
        return "stay"
    choice = getattr(answer, "choice", None)
    return None if choice is None else str(choice)


# ---------------------------------------------------------------------------
# 化身①：游戏开始时（强制段：抽 N 张 + 选一个技能；标版 2 张、界版 3 张）
# ---------------------------------------------------------------------------


def _huashen_start_impl(
    host: Any, frame: Any, *, count: int, skill_id: str, drawn_key: str, asked_key: str
) -> Any:
    """化身① 的整段（标 / 界共用；帧私有游标按版隔离 —— 标 / 界同场各记各的）。"""
    owner = int(frame.data["skill_owner"])
    if frame.data.get(asked_key):
        return None
    if drawn_key not in frame.data:
        # 抽牌不幂等：一次性抽 ``count`` 张写进帧私有，重入不重抽（【天成】同款）。
        drawn = host.draw_hero_cards(count)
        host.gain_avatar_cards(owner, tuple(drawn))
        frame.data[drawn_key] = tuple(drawn)
    choice = _ask_choice(
        host, frame, owner, skill_id=skill_id, timing=Timing.GAME_START, optional=False
    )
    if choice == "stay":
        return "stay"
    if choice is None:
        frame.data[asked_key] = True
        return None
    _apply(host, frame, owner, choice)
    frame.data[asked_key] = True
    return None


def _huashen_start(host: Any, frame: Any) -> Any:
    """标版【化身】①：开局抽 **2** 张（shan-baozuoci 票 04）。"""
    return _huashen_start_impl(
        host,
        frame,
        count=2,
        skill_id=_HUASHEN_START,
        drawn_key=_HUASHEN_DRAWN,
        asked_key=_HUASHEN_ASKED,
    )


def _jie_huashen_start(host: Any, frame: Any) -> Any:
    """界版【化身】①：开局抽 **3** 张（jie-shan-batch 票 04；B 档差异第 1 条）。"""
    return _huashen_start_impl(
        host,
        frame,
        count=3,
        skill_id=_JIE_HUASHEN_START,
        drawn_key=_JIE_HUASHEN_DRAWN,
        asked_key=_JIE_HUASHEN_ASKED,
    )


# ---------------------------------------------------------------------------
# 化身②：自己的回合开始 / 结束（可以重新进行一次；只有库空才不问）
# ---------------------------------------------------------------------------


def _again_condition(host: Any, frame: Any) -> bool:
    """“关于我”自校：**自己的**回合开始 / 结束（`source` = 当前回合角色）。"""
    del host
    owner = frame.data.get(MATCH_OWNER_KEY)
    return owner is not None and frame.data.get("source") == owner


def _again_options(state: Any, frame: Any, owner: int, answers: Any) -> tuple[str, ...]:
    """候选 = 手里全部化身牌的全部合格技能（含当前那条）；库空 ⇒ 空 ⇒ 整条不出现。"""
    del frame, answers
    return tuple(dict.fromkeys(skill for _hero, skill in _pairs(state, owner)))


def _again_effect(host: Any, frame: Any, answers: Any) -> None:
    """提交点：选中哪条就换哪条；没有答案（这一步取消）⇒ 零动作。"""
    choice = answers.get("skill")
    if choice is None:
        return None
    _apply(host, frame, int(frame.data["skill_owner"]), str(choice))
    return None


HUASHEN_AGAIN_FLOW = SkillFlow(
    name="huashen",
    steps=(PickOption(options=_again_options, key="skill", optional=True),),
    effect=_again_effect,
)


# ---------------------------------------------------------------------------
# 界左慈【化身】②（jie-shan-batch 票 04）：选择一项 → 重选技能 / 移去换牌
#
# 三问全部手写在 effect 里（零步流水线 = 手写主体，与钟会【权计】/【排异】同姿态）：
#   1. 选择一项（`jie_huashen:choice`；**不能**用流水线步骤 —— 见 `_JIE_HUASHEN_CHOICE`
#      的注释：流水线步骤的询问 id 是短 id `huashen:<key>`，会被投影挂上标版化身的外观组件）；
#   2. 选项 1 ⇒ 选技能（`hero.jie_zuoci.huashen:skill`；AVATAR 组件，与标版同一问）；
#   3. 选项 2 ⇒ 多选勾选面（`jie_huashen:avatar`；未亮出的化身牌显示名 = 选项 id，
#      `min_selected=1, max_selected=2`）→ 移去（回堆 / 解除禁用）→ 抽等量新牌进库。
# ---------------------------------------------------------------------------


def _avatar_card_name(state: Any, hero_id: str) -> str:
    """化身牌的显示名（多选面的选项 id 就是它；查不到 ⇒ 回落 hero_id）。"""
    hero = hero_by_id(hero_id, pack_id=state.pack_id)
    return hero.name if hero is not None else hero_id


def _jie_huashen_choice_state(
    state: Any, owner: int
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """② 的两项此刻能不能执行 + 选项 2 能移去的牌：``(未亮出的化身牌, 置灰项)``。

    - 选项 1（重新进行一次“化身”）能执行 ⇔ 手里至少有一张化身牌带合格技能；
    - 选项 2（移去换牌）能执行 ⇔ 至少有一张**未亮出**的化身牌（亮出的那张不进候选）。
    """
    held = tuple(state.player(owner).avatar_cards)
    revealed = revealed_avatar_card(state, owner)
    swap_pool = tuple(hero_id for hero_id in held if hero_id != revealed)
    can_again = bool(_pairs(state, owner))
    disabled = tuple(
        option
        for option, ok in (
            (JIE_HUASHEN_OPTION_AGAIN, can_again),
            (JIE_HUASHEN_OPTION_SWAP, bool(swap_pool)),
        )
        if not ok
    )
    return swap_pool, disabled


def _jie_huashen_swap(
    host: Any, frame: Any, owner: int, timing: Timing, swap_pool: tuple[str, ...]
) -> Any:
    """选项 2 的整段：多选 1~2 张未亮出的化身牌 → 移去 → 抽等量新牌进库。

    帧私有 ``_JIE_HUASHEN_SWAPPED``：这一次已经移过 / 抽过 —— ``draw_hero_cards`` 不幂等，
    多选询问挂起后重入不重抽（与① 的 `_JIE_HUASHEN_DRAWN` 同一条纪律）。
    **不换技能、不改性别 / 势力**（亮出的那两张都没动）。
    """
    if frame.data.get(_JIE_HUASHEN_SWAPPED):
        return None
    if not swap_pool:
        return None
    options = tuple(_avatar_card_name(host.state, hero_id) for hero_id in swap_pool)
    by_name = dict(zip(options, swap_pool))
    answer = host.ask_options(
        frame,
        owner,
        timing,
        skill_id=_JIE_HUASHEN_AVATAR,
        options=options,
        min_selected=1,
        max_selected=2,
    )
    if host.suspended(answer):
        return "stay"
    if host.cancelled(answer):
        return None
    chosen = tuple(getattr(answer, "choices", ()) or ())
    picked = tuple(by_name[name] for name in chosen if name in by_name)
    if not picked:
        return None
    removed = host.remove_avatar_cards(owner, picked)
    drawn = host.draw_hero_cards(len(removed))
    host.gain_avatar_cards(owner, tuple(drawn))
    frame.data[_JIE_HUASHEN_SWAPPED] = (tuple(removed), tuple(drawn))
    return None


def _jie_huashen_again(host: Any, frame: Any, timing: Timing) -> Any:
    """界版【化身】② 的整段（段机住这里；``timing`` = 这一趟的时机，由两条流水线各烘一份）。"""
    owner = int(frame.data["skill_owner"])
    if frame.data.get(_JIE_HUASHEN_DONE):
        return None
    if not tuple(host.state.player(owner).avatar_cards):
        # 库里没有化身牌 ⇒ 整条不问（标版口径：只有库空才不问）。
        return None
    swap_pool, disabled = _jie_huashen_choice_state(host.state, owner)
    if len(disabled) == len(JIE_HUASHEN_OPTIONS):
        # 两项都执行不了 ⇒ 不发没有可选项的询问（与外观组件「没有合格技能不建选择面」同一条）。
        return None
    answer = host.ask_option(
        frame,
        owner,
        timing,
        skill_id=_JIE_HUASHEN_CHOICE,
        options=JIE_HUASHEN_OPTIONS,
        disabled=disabled,
        optional=True,
        option_texts=JIE_HUASHEN_OPTION_TEXTS,
    )
    if host.suspended(answer):
        return "stay"
    choice = None if host.cancelled(answer) else getattr(answer, "choice", None)
    if choice is None:
        # 「可以」的放弃出口 = 不发动（零动作）。
        frame.data[_JIE_HUASHEN_DONE] = True
        return None
    if str(choice) == JIE_HUASHEN_OPTION_AGAIN:
        picked = _ask_choice(
            host, frame, owner, skill_id=_JIE_HUASHEN_SKILL, timing=timing, optional=True
        )
        if picked == "stay":
            return "stay"
        if picked is not None:
            _apply(host, frame, owner, picked)
        frame.data[_JIE_HUASHEN_DONE] = True
        return None
    swapped = _jie_huashen_swap(host, frame, owner, timing, swap_pool)
    if swapped == "stay":
        return "stay"
    frame.data[_JIE_HUASHEN_DONE] = True
    return None


def _jie_huashen_again_effect_for(timing: Timing) -> Any:
    """把 ``timing`` 烘进 effect 闭包（同一条技能在两个时机各挂一份零步流水线）。"""

    def effect(host: Any, frame: Any, answers: Any) -> Any:
        del answers
        return _jie_huashen_again(host, frame, timing)

    return effect


JIE_HUASHEN_START_FLOW = SkillFlow(
    name="jie_huashen_start",
    steps=(),
    effect=_jie_huashen_again_effect_for(Timing.TURN_START),
)
JIE_HUASHEN_END_FLOW = SkillFlow(
    name="jie_huashen_end",
    steps=(),
    effect=_jie_huashen_again_effect_for(Timing.TURN_END),
)
"""界版【化身】② 的两条零步流水线（自己回合开始 / 结束各一条；名字按时机分开，唯一）。"""


# ---------------------------------------------------------------------------
# 新生：受到 1 点伤害后（逐点；有【化身】才能发动）
# ---------------------------------------------------------------------------


_HUASHEN_OF_XINSHENG: dict[str, str] = {
    XINSHENG: HUASHEN,
    JIE_XINSHENG: JIE_HUASHEN,
}
"""新生 → 它要认的那条【化身】（「若你有技能“化身”」按**本版** id 判）。"""


def _xinsheng_condition_for(skill_id: str) -> Any:
    """新生条件闭包：“关于我”自校（**受伤的是持有者**）+ 牌面前提“若你有技能‘化身’”。

    与【遗计】/【奸雄】同一条 ``_hurt_owner`` 判据（读条件期写好的 ``MATCH_OWNER_KEY``
    与帧的 ``target``）；“有没有化身”读**存活实例**（被失效 / 已失去都不算），技能 id 取
    **本版**那条（界左慈 = `hero.jie_zuoci.huashen`）。``skill_id`` 必须烘进闭包：条件在
    **候选收集期**求值，那时派发环还没写 `running_skill`（界孙策票 02 / 界姜维票 03 同一条复盘）。
    """
    huashen_id = _HUASHEN_OF_XINSHENG.get(skill_id, HUASHEN)

    def condition(host: Any, frame: Any) -> bool:
        owner = frame.data.get(MATCH_OWNER_KEY)
        if owner is None or frame.data.get("target") != owner:
            return False
        return _has_huashen(host.state, int(owner), huashen_id)

    return condition


_xinsheng_condition = _xinsheng_condition_for(XINSHENG)
"""标版【新生】的条件（既有测试直接调它；界版用 `_xinsheng_condition_for(JIE_XINSHENG)`）。"""


def _xinsheng_effect(host: Any, frame: Any, answers: Any) -> None:
    """零步流水线的提交点：抽一张武将牌进化身库（抽到的真名当场进屏蔽集合）。"""
    del answers
    owner = int(frame.data["skill_owner"])
    drawn = tuple(host.draw_hero_cards(1))
    host.gain_avatar_cards(owner, drawn)
    return None


XINSHENG_FLOW = SkillFlow(name="xinsheng", steps=(), effect=_xinsheng_effect)


# ---------------------------------------------------------------------------
# 定义
# ---------------------------------------------------------------------------


def zuoci_skill_definitions() -> tuple[SkillDef, ...]:
    """左慈两条技能的定义（山包；票 04）。

    两条都是**非锁定技**（牌面写“可以” / “选择”），但有三条钩子是**强制段**
    （`forced=True`：不问"是否发动"，由回调自己发选择询问）——牌面没有“可以”：
    化身① 的抽牌 + 选择、化身② 的“重新进行”入口。新生是真正的可选段（牌面“可以”），
    条件 = 有【化身】。
    """
    huashen = SkillDef(
        skill_id=HUASHEN,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(
            Hook(Timing.GAME_START, handler=_huashen_start, forced=True),
            Hook(
                Timing.TURN_START,
                flow=HUASHEN_AGAIN_FLOW,
                condition=_again_condition,
                forced=True,
            ),
            Hook(
                Timing.TURN_END,
                flow=HUASHEN_AGAIN_FLOW,
                condition=_again_condition,
                forced=True,
            ),
        ),
        requirement=HUASHEN_REQUIREMENT,
        # 化身牌只有自己可见（用户 2026-11-13）⇒ 显示面由「技能外观组件」负责（票 05）：
        # 中键 / 「只查看」开只读弹窗，发动询问复用同一个组件（第一行化身牌、第二行技能）。
        appearance=AppearanceKind.AVATAR,
    )
    xinsheng = SkillDef(
        skill_id=XINSHENG,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(
            Hook(
                Timing.DAMAGE_AFTER_TAKE,
                flow=XINSHENG_FLOW,
                condition=_xinsheng_condition,
                per_point=True,
            ),
        ),
        requirement=XINSHENG_REQUIREMENT,
    )
    return (huashen, xinsheng)


def jie_zuoci_skill_definitions() -> tuple[SkillDef, ...]:
    """界左慈两条技能的定义（界限突破-山包；jie-shan-batch 票 04）。

    化身 = **B 档小改**（① 抽 3 张；② 选择一项 → 重选技能 / 移去至多两张未亮出的化身牌
    并换等量新牌）；新生 = **C 档同文对**（与标版逐字同文、同一零步流水线，只有“有技能
    “化身””那条前提按**本版** 化身 id 现建）。

    结构说明：两条都是**非锁定技**，但化身的三条钩子是**强制段**（`forced=True`：牌面
    没有“可以”的那两段 —— ① 的抽牌 + 选择、② 的入口；「可以」的放弃出口在询问里）。
    ② 的两条流水线是**零步**（段机全住 effect 手写）。
    """
    huashen = SkillDef(
        skill_id=JIE_HUASHEN,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(
            Hook(Timing.GAME_START, handler=_jie_huashen_start, forced=True),
            Hook(
                Timing.TURN_START,
                flow=JIE_HUASHEN_START_FLOW,
                condition=_again_condition,
                forced=True,
            ),
            Hook(
                Timing.TURN_END,
                flow=JIE_HUASHEN_END_FLOW,
                condition=_again_condition,
                forced=True,
            ),
        ),
        requirement=JIE_HUASHEN_REQUIREMENT,
        step_requirements=JIE_HUASHEN_STEP_REQUIREMENTS,
        appearance=AppearanceKind.AVATAR,
    )
    xinsheng = SkillDef(
        skill_id=JIE_XINSHENG,
        locked=False,
        carrier=CarrierKind.HERO,
        hooks=(
            Hook(
                Timing.DAMAGE_AFTER_TAKE,
                flow=XINSHENG_FLOW,
                condition=_xinsheng_condition_for(JIE_XINSHENG),
                per_point=True,
            ),
        ),
        requirement=XINSHENG_REQUIREMENT,
    )
    return (huashen, xinsheng)

"""魔·魔曹植（魔势力；mo-caozhi 票 01 / §3）。

牌面（`D:\\SGS_HEROS\\魔曹植\\技能.txt` L12–21，逐字见票面 §1）+ 用户裁定（交接票 §0 A/B/C）：

    维清　①当一名角色翻面后或者首次使用非转化、非虚拟的普通锦囊牌后，你摸一张牌。
          ②出牌阶段限一次，你可以从游戏内获得一名角色本局首张使用的非转化、非虚拟的
            普通锦囊牌，然后你可以翻面令你本回合使用♣牌无距离次数限制。
    式微　锁定技，当你累积获得七张♣牌后，你进入“幽思境”状态直至你翻面。
    黍离　出牌阶段限一次，你可以弃置一张牌，然后你选择一项执行：
          【1】获得两张花色相同的牌；【2】获得一张与弃置牌花色相同的【愁醴】。

三条技能的共同骨架是**引擎侧事实**（不是技能私有状态）：

- 首张记录 :attr:`GameState.weiqing_records`（引擎在 ``RESOLVE_AFTER_END`` 之前写，
  见 :meth:`~sgs.engine.Engine.note_use_completed`）——技能失效 / 失去 / 尚未拥有时照常记。
- 幽思境 :attr:`Player.realm_id`（**引擎魔境槽**，mo-realm 票 02；真实翻面时退境，见
  ``Engine.set_flipped`` / ``Engine.leave_realm``）。它的效果定义住本模块的
  :func:`_yousijing_def`（``carrier=REALM``），回合末收益是它的强制 ``TURN_END`` 钩子。
- 本回合♣豁免 :attr:`Player.club_use_exempt`（回合末清，失去技能不撤销）。

故本模块只做"读事实 + 发询问 + 搬牌"，四种标签 / 状态条由接入层投影。
"""

from __future__ import annotations

from typing import Any

from sgs.data import Category, SkillType, card_category, hero_skill_id
from sgs.effects import (
    CarrierKind,
    Modifier,
    ModifierPoint,
    behavior_for,
    locate,
)
from sgs.resolution import Frame
from sgs.state import (
    FIRST_TRICK_RECORD_KEY,
    GameState,
    MoveReason,
    NamedCardRequest,
    Pass,
    Zone,
    ZoneRef,
)
from sgs.timing import Timing

from .active import (
    _USED,
    _can_offer,
    _mark_phase,
    _skill_key,
    register_activation,
)
from .catalog import MATCH_OWNER_KEY, BadgeKind, Hook, SkillDef, RealmDecl
from .flow import PickCards, SkillFlow, run_flow
from .move_after import gained_cards, move_event

__all__ = [
    "MO_CAOZHI",
    "MO_CHOULI_VOICE_ID",
    "MO_YOUSIJING",
    "MO_YOUSIJING_VOICE_ID",
    "MO_CAOZHI_SKILL_DEFS",
    "MO_SHIWEI",
    "MO_SHULI",
    "MO_WEIQING",
    "SHIWEI_CLUBS_KEY",
    "in_yousijing",
    "mo_caozhi_skill_definitions",
    "mo_shiwei_progress",
    "yousijing_first_batch",
]

MO_CAOZHI = "mo_caozhi"
"""武将 id（数据面 = ``heroes.mo.json`` 的唯一条目；引擎的注入判据是同一个字符串）。"""

MO_WEIQING = hero_skill_id(MO_CAOZHI, "weiqing")
"""【维清】的全限定技能 id。"""

MO_SHIWEI = hero_skill_id(MO_CAOZHI, "shiwei")
"""【式微】的全限定技能 id。"""

MO_SHULI = hero_skill_id(MO_CAOZHI, "shuli")
"""【黍离】的全限定技能 id。"""


# ---------------------------------------------------------------------------
# 【维清】
#
#   ①当一名角色翻面后或者首次使用非转化、非虚拟的普通锦囊牌后，你摸一张牌。
#   ②出牌阶段限一次，你可以从游戏内获得一名角色本局首张使用的非转化、非虚拟的普通锦囊牌，
#     然后你可以翻面令你本回合使用♣牌无距离次数限制。
#
# ① 的两半各挂一条时机：``STATE_FLIPPED``（任一角色的**真实**翻面，含回合开始前的规则
# 翻回——账本 L1511 已裁"算一次事件"）与 ``RESOLVE_AFTER_END``（整次使用结算完成）。两半
# **互相独立**、各自摸一张（用户裁定 A1）。强制结算：牌面没有"可以"，故 ``forced=True``。
# ---------------------------------------------------------------------------

_WEIQING_REQUIREMENT = (
    "①当一名角色翻面后或其本局首张符合条件的普通锦囊牌结算结束后，你摸一张牌；"
    "②出牌阶段限一次，你可以获得一张以此法记录且未置于武将牌上的牌，然后你可以翻面，"
    "令你本回合使用♣牌无距离和次数限制。"
)
"""【维清】的牌面（§1「建议写入详情的文案」；展示槽位 = ``SkillDef.requirement``）。"""

_WEIQING_RECORD_KEY = "weiqing_record"
"""帧私有：这一次发动选中的记录（``(uid, card_id)``；重入不重问）。"""

_WEIQING_MOVED_KEY = "weiqing_moved"
"""帧私有：这张记录牌已经结算过"获得"那一段（重入不重复搬）。"""

_WEIQING_ASK_RECORD = "weiqing:record"
"""【维清】② 选记录的**询问位置**（帧内缓存按 `(位置)` 分桶）。"""

_WEIQING_ASK_FLIP = "weiqing:flip"
"""【维清】② 的"是否翻面"确认位置。"""

_WEIQING_FLIP = "weiqing:flip"
_WEIQING_SKIP = "weiqing:skip"
"""确认态的两个选项 id（文案在 ``options.js:OPTION_LABELS``）。"""

_WEIQING_FLIP_ANSWER_KEY = "weiqing_flip_answer"
"""帧私有：翻面那一问的**答案**（选「是」/「否」）。

⚠️ 不能在提问**之前**落"问过了"的位：挂起续跑时效果体会原地重入，早落的位会把已答的答案
吞掉（用户 2026-12-13 窗口报障："选了翻面但 ♣ 豁免完全没生效"——旧写法在 `ask_option`
之前写 `weiqing_flip_asked = True`，续跑时直接跳过整段）。答案落在这里，重入只读它。
"""

_WEIQING_FLIPPED_KEY = "weiqing_flipped"
"""帧私有：翻面 + 豁免那一段已经结算过（重入不重复 toggle）。"""

MO_YOUSIJING = hero_skill_id(MO_CAOZHI, "yousijing")
"""「幽思境」的**魔境效果** id（mo-realm 票 02：`carrier=CarrierKind.REALM` 的引擎效果定义）。

它同时是**魔境 id**（`Player.realm_id` 那一格的值）：魔境 id 与效果 id 沿用同一条
（用户 2026-12-15 裁定 Q16）。今天它是魔境状态的唯一载体 ⇒ 魔境在不在 = 这个 id 在这条
座位的 `Player.realm_id` 上（不再是 `in_realm` 布尔、也不再是标记）。
"""

MO_YOUSIJING_VOICE_ID = MO_YOUSIJING
"""「幽思境」的**纯语音**通道 id（与魔境效果同一条 id）。

入境与回合末收益的公告走 ``note_skill_activation(..., ink=False)``（只出声、不出墨字）：
接入层把它映射成中文名「幽思境」（``projection._VOICE_ONLY_SKILL_NAMES``），前端按中文名
查 ``voice/幽思境/``。今天这条 id 同时是 `CATALOG` 里的一条 REALM 效果定义（mo-realm
票 02），两处共用一个字符串是刻意的——**魔境、它的效果、它的台词是同一条事实**。
"""

MO_CHOULI_VOICE_ID = "hero.mo_caozhi.chouli"
"""【愁醴】的**纯语音**通道 id（mo-caozhi 票 01 / §3.4）：魔曹植本人使用它时的专属台词。

它不是武将技能（牌是实体基本牌），素材住在 ``voice/愁醴/``；与「幽思境」同一条姿态：
引擎只发"某人的某条（伪）技能跑了 + 不出墨字"这条公共事实。两个 id 都**住技能侧**——
`engine/` 明令不许出现 ``hero.`` 字面量（``tests/test_source_discipline.py`` §5），
故引擎从 ``sgs.skills`` 的包入口取它们（回合末收益 / 使用【愁醴】那两处公告）。
"""

"""「幽思境」的**纯语音**通道 id（mo-caozhi 票 01 / §4.3）。

幽思境不是武将技能（它是角色独立状态），但它的台词素材住在
``voice/幽思境/`` ⇒ 用一条只出声、不出墨字的发动事实触发它：引擎不认识素材目录，只给
"某人的某条技能跑了"这条公共事实；接入层把 id 映射成中文名「幽思境」（
``projection._skill_display_name`` 的别名表）、前端按中文名查 ``voice/幽思境/``。
"""


def in_yousijing(state: GameState, seat: int) -> bool:
    """这个座位此刻在不在「幽思境」里（**引擎魔境槽**的唯一读口；mo-realm 票 02）。

    判据 = :attr:`Player.realm_id` 是幽思境。旧 `Player.in_realm` 布尔已删（只留一套事实）。
    """
    return state.player(int(seat)).realm_id == MO_YOUSIJING


def _realm_variant(state: GameState, seat: int) -> str | None:
    """台词分组（mo-caozhi 票 01 §4.4 的"取样时点"）：在「幽思境」里 ⇒ ``境内``。

    素材把同一技能的台词按状态分两层：``voice/<技能>/`` = 入境前，``voice/<技能>/境内/``
    = 入境时及境内（用户裁定 §0 G）。**在发动那一刻取**，不按客户端当前座位状态重读。
    """
    return "境内" if in_yousijing(state, int(seat)) else None


def _announce(
    host: Any,
    seat: int,
    skill_id: str,
    *,
    variant: str | None = None,
    ink: bool = True,
) -> None:
    """播一次**真的发生**的技能表现（语音 + 可选墨字）；测试替身没有入口时静默跳过。

    与 ``hook.announce=True`` 的差别只有一条：后者由**派发环**在"这条钩子跑了"时公告，
    哪怕 handler 一个效果都没做（用户 2026-12-13 报障：【维清】① 每张牌结算都演出一次）。
    本函数只在 handler **确实做了可见的事**之后才调（摸了一张 / 计数涨了 / 入境了）。
    """
    if ink:
        announce = getattr(host, "announce_skill", None)
        if announce is not None:
            announce(seat, skill_id, variant=variant)
        return
    note = getattr(host, "note_skill_activation", None)
    if note is not None:
        note(seat=seat, skill_id=skill_id, ink=False, variant=variant)

_SUIT_TEXT: dict[str, str] = {
    "spade": "黑桃",
    "heart": "红桃",
    "club": "梅花",
    "diamond": "方块",
}
"""选项文本里的花色（**只服务**【维清】② 的选项行，不是展示层的第二张花色表）。"""


def _mark_once_per_phase(host: Any, frame: Any) -> None:
    """落「出牌阶段限一次」的 `_USED` 阶段位（手写发动回调没有执行器帮忙落位）。

    与 :func:`sgs.skills.active._activation_handler` 的 ``on_commit`` 是**同一条事实**
    （``skill_state[(owner, skill_id)]`` 的 `_USED` 位），差别只在提交点由谁定：声明式
    流水线由执行器在 ``effect`` **之前**落位，而这两条技能的"真的用掉了"发生在 effect
    **内部**（【维清】= 选定记录之后、【黍离】= 付出成本之后）。套 ``_activation_handler``
    会把提交点固定成"effect 之前"⇒ 在第一个询问上按「放弃」也会白扣一次（T05 的反面）。

    ``_mark_phase`` 幂等 ⇒ 挂起重入再落一次也不多算。
    """
    _mark_phase(
        host.state, int(frame.data["source"]), str(frame.data["skill_id"]), _USED
    )


def _weiqing_flip_draw(host: Any, frame: Frame) -> Any:
    """①的上半：任一角色**实际翻面**后摸一张（强制、与首张记录无关）。

    演出**只在真的摸到牌时**播（`announce` 不挂在钩子声明上：钩子每次派发都会被公告，
    而"某张牌结算完成"几乎每一步都会发生）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return None
    seat = int(owner)
    before = len(host.state.player(seat).hand)
    host.draw_for_hand(frame, seat, 1)
    if len(host.state.player(seat).hand) > before:
        _announce(host, seat, MO_WEIQING, variant=_realm_variant(host.state, seat))
    return None


def _weiqing_first_trick(host: Any, frame: Frame) -> Any:
    """①的下半：这一次使用**刚登记了一条首张记录** ⇒ 摸一张。

    判据读引擎写的帧私有事件事实（:data:`~sgs.state.FIRST_TRICK_RECORD_KEY`），不是
    "这条钩子跑过了"——多个拥有者读的是同一条事实（用户裁定：不让第一个钩子独占）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None or frame.data.get(FIRST_TRICK_RECORD_KEY) is None:
        return None
    seat = int(owner)
    before = len(host.state.player(seat).hand)
    host.draw_for_hand(frame, seat, 1)
    if len(host.state.player(seat).hand) > before:
        _announce(host, seat, MO_WEIQING, variant=_realm_variant(host.state, seat))
    return None


def _weiqing_recorded(state: GameState, card_id: int) -> str | None:
    """这条记录指向的牌此刻在哪个区域（区域名，供"除武将牌上之外都可取"判据）。"""
    zone = locate(state, int(card_id))
    if zone.zone is Zone.HERO:
        return "hero"
    return zone.zone.value


def _weiqing_seat_label(state: GameState, seat: int) -> str:
    """选项行里的"角色"：座位号（``3号位``）。

    用座位而不是武将名：同一真名可能同时有多个版本在场，座位是**这一局**唯一的指代；
    选项文本只要能把两条同名 / 同牌的记录区分开即可（用户裁定 T02）。
    """
    del state
    return f"{int(seat) + 1}号位"


def _weiqing_entries(state: GameState, owner: int) -> tuple[tuple[str, int, int], ...]:
    """可选的记录：``(选项文本, 记录者座位, 实体牌 id)``，按登记序。

    "可获得"= 记录指向的实体牌**此刻不在武将牌上**（A3 / T04）；已在自己手里仍然可选
    （跳过搬牌与获得事件，仍可继续选择翻面）。记录者阵亡不影响（A4）。
    """
    del owner
    entries: list[tuple[str, int, int]] = []
    for uid, card_id in state.weiqing_records:
        seat = state.seat_of(int(uid))
        if seat is None:
            continue
        if _weiqing_recorded(state, int(card_id)) == "hero":
            continue
        card = state.card(int(card_id))
        suit = _SUIT_TEXT.get(card.suit or "", "")
        text = f"{_weiqing_seat_label(state, seat)} · {suit}{card.rank}【{card.name}】"
        entries.append((text, int(seat), int(card_id)))
    return tuple(entries)


def _weiqing_offers(state: GameState, ctx: Any, current: Any) -> Any:
    """②的候选闸门：出牌阶段 + 本人 + 本阶段未用过 + 至少一条可获得的记录。"""
    if not _can_offer(state, ctx):
        return current
    if not _weiqing_entries(state, ctx.subject):
        return current
    from sgs.state import ActivateSkill

    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _weiqing_effect(host: Any, frame: Any, answers: Any) -> Any:
    """②的提交点：选记录 → 获得（跳过搬牌那几档）→ 单独问"是否翻面"。

    两段各自幂等：选中哪一条写在帧私有里（重入不重问），"获得"那一段读
    :func:`sgs.effects.locate` 现判——牌已经在自己手里 ⇒ 跳过搬牌与获得事件（A3），
    因此重入不会重复搬。翻面**只**在用户明确选择后发生（A5：放弃只结束后段）。
    """
    del answers
    state = host.state
    owner = int(frame.data["source"])
    chosen = frame.data.get(_WEIQING_RECORD_KEY)
    if chosen is None:
        entries = _weiqing_entries(state, owner)
        if not entries:
            return None
        texts = tuple(text for text, _seat, _card_id in entries)
        revealed = tuple(state.card(card_id) for _text, _seat, card_id in entries)
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_WEIQING_ASK_RECORD,
            options=texts,
            optional=True,
            revealed=revealed,
            # 每个选项**就是一张牌**（选项 id 仍是那行文本 = 记录的唯一键，牌面由
            # `option_cards` 绑到选项上）。前端把牌画成**可点卡面**放进这个选择型弹窗：
            # 点哪张牌 = 提交那一项，不铺文字选项（用户 2026-12-13 口径；本轮报障重申
            # "像七星那样直接点卡牌"，只有 1 张记录时也要显示那张牌）。牌面由同一问的
            # `revealed` 陪同下发（展示事实，不进记录流）。
            option_cards={text: card_id for text, _seat, card_id in entries},
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 ⇒ 停本段：选记录这一问没有发生 ⇒ 不落位、不搬牌。
            return None
        if isinstance(answer, Pass):
            return None
        by_text = {text: (seat, card_id) for text, seat, card_id in entries}
        picked = by_text.get(str(answer.choice))
        if picked is None:
            return None
        frame.data[_WEIQING_RECORD_KEY] = picked
        # 选定记录 = 这次发动**真的用掉了**（T05 的"放弃只结束后段"：在选记录那一步按
        # 放弃 ⇒ 上面已经 return，位不落）。**先落位再搬牌**：搬牌会内联派发「获得牌后」
        # 钩子，那时"本阶段已用"必须已经生效。
        _mark_once_per_phase(host, frame)
        chosen = picked
    seat, card_id = int(chosen[0]), int(chosen[1])
    del seat
    if not frame.data.get(_WEIQING_MOVED_KEY):
        zone = locate(state, card_id)
        if zone != ZoneRef(Zone.HAND, owner):
            host.move_in_frame(
                frame,
                (state.card(card_id),),
                to_zone=ZoneRef(Zone.HAND, owner),
                reason=MoveReason.PUT,
                owner=owner,
                actor=owner,
            )
        frame.data[_WEIQING_MOVED_KEY] = True
    if _WEIQING_FLIP_ANSWER_KEY not in frame.data:
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_WEIQING_ASK_FLIP,
            options=(_WEIQING_FLIP, _WEIQING_SKIP),
            optional=False,
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 ⇒ 停本段：不翻面、不落"问过了"。
            return None
        # **答完再落位**（见 `_WEIQING_FLIP_ANSWER_KEY` 的红字）：挂起续跑会原地重入，
        # 早落的"问过了"会把答案吞掉。
        frame.data[_WEIQING_FLIP_ANSWER_KEY] = str(answer.choice)
    if frame.data[_WEIQING_FLIP_ANSWER_KEY] != _WEIQING_FLIP:
        # 选「否」：只结束后段（牌已到手、本阶段次数已扣，A5）。
        return None
    if frame.data.get(_WEIQING_FLIPPED_KEY):
        return None
    frame.data[_WEIQING_FLIPPED_KEY] = True
    # 台词分组在**翻面之前**取：翻面会退境（FW05），翻出境的这一次属于"境内"那一组。
    variant = _realm_variant(state, owner)
    host.set_flipped(frame, owner, not state.player(owner).flipped)
    # A5：翻面后获得**本回合**持续标签。失效 / 失去技能不撤销 ⇒ 记在座位上。
    state.player(owner).club_use_exempt = True
    _announce(host, owner, MO_WEIQING, variant=variant)
    return None


WEIQING_FLOW = SkillFlow(
    name="weiqing",
    steps=(),
    effect=_weiqing_effect,
)
"""【维清】② 的零步流水线：两问都在效果体里手写（记录选项要带牌面，且第一问的答案
决定第二问的可用性——这与"步骤只有闭集选项"的声明面不同构）。"""


def weiqing_activate(host: Any, frame: Any) -> Any:
    """【维清】② 的发动回调（``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""
    return run_flow(host, frame, WEIQING_FLOW)


# ---------------------------------------------------------------------------
# 【式微】
#
#   锁定技，当你累积获得七张♣牌后，你进入“幽思境”状态直至你翻面。
#
# **累计口径**（用户裁定 B1/B2/B6/B7）：实际**获得入手**的♣牌逐张计（摸牌 / 效果获得 /
# 从手牌使用的【愁醴】回手都算），单纯置入装备区不算，初始手牌不算；入境后不累计；
# 一批跨过阈值只进一次并清零。计数住在**技能实例**的 ``skill_state``（失去技能即清），
# 无效期不累计但保留进度。
# ---------------------------------------------------------------------------

SHIWEI_CLUBS_KEY = "shiwei_clubs"
"""``skill_state`` 的位段名（位布局 = 本模块的 ``_SHIWEI_*``，登记在
``tests/test_hero_skill_state_bits.py``）。"""

_SHIWEI_MASK = 0b111 << 205
"""进度位段：**205–207 三位**（0–204 已被既有技能占满；7 = 达到阈值，立即清零并入境）。

只有这一个名字参与位段登记（``tests/test_hero_skill_state_bits.py``）；读写处直接用同一个
位移量 205——再声明一个 ``_SHIWEI_SHIFT`` 会让审计把同一段数成两行、判重叠。
"""

_SHIWEI_THRESHOLD = 7
"""累积到七张♣牌即入境（B1）。"""

_SHIWEI_REQUIREMENT = (
    "锁定技，当你累计获得七张♣牌后，清空计数并进入“幽思境”，直至你下次翻面。"
    "处于“幽思境”期间不累计。"
)
"""【式微】的牌面（§1）。"""


def _shiwei_progress(state: GameState, owner: int) -> int:
    """这个拥有者当前的累积进度（实例不在 ⇒ 0；失去技能 ⇒ 自动归零）。"""
    key = _skill_key(state, owner, MO_SHIWEI)
    if key is None:
        return 0
    return (int(state.skill_state.get(key, 0)) & _SHIWEI_MASK) >> 205


def _shiwei_set_progress(state: GameState, owner: int, value: int) -> None:
    """写回累积进度（只动本技能自己的三位，不碰别的技能的位）。"""
    key = _skill_key(state, owner, MO_SHIWEI)
    if key is None:
        return
    current = int(state.skill_state.get(key, 0)) & ~_SHIWEI_MASK
    state.skill_state[key] = current | ((int(value) & 0b111) << 205)


def mo_shiwei_progress(state: GameState, owner: int) -> int:
    """【式微】的累积进度（0–6；失去技能 / 实例不在 ⇒ 0）——**接入层的唯一读口**。

    座位标签「式微：X/7」由 ``sgs_web.projection._mo_shiwei_badge`` 画，接入层只许 import
    ``sgs.skills`` 这个公开子包入口（M4 第一纪律），故本函数在那里转出。位段布局
    （``_SHIWEI_MASK`` 的 205–207 三位）**不**在接入层复制一份：多一份就在失去技能 / 换
    位段时多一处漂移面。
    """
    return _shiwei_progress(state, owner)


def _shiwei_clubs_gained(event: Any, owner: int) -> int:
    """这一次移动里**真的进了** ``owner`` 手牌的♣牌张数（B6：按张计）。"""
    return sum(
        1 for card in gained_cards(event, owner) if card.suit == "club"
    )


def _shiwei_condition(host: Any, frame: Frame) -> bool:
    """有获得事件、持有者本人、且此刻不在幽思境里（B2：境内一律不累计）。"""
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    event = move_event(frame)
    if event is None or not _shiwei_clubs_gained(event, int(owner)):
        # "当我……获得"：这一批里**这个持有者**真拿到♣牌才算（同一条判据也是"不许为
        # 别人的获得记账"的自校——机械审计 `test_every_conditional_hook_goes_false_when_
        # the_owner_is_someone_else` 正是这么探的）。
        return False
    return not in_yousijing(host.state, int(owner))


def _shiwei_gain(host: Any, frame: Frame) -> Any:
    """锁定技的强制段：累计这一批获得入手♣牌，满七入境并清零。

    一批跨过阈值**只进一次**、多余张数舍去（B3：6 + 3 ⇒ 入境、计数 0）；入境是可见效果，
    故调一次 ``announce_skill``（墨字与语音由前端按事件播）。
    """
    owner = int(frame.data[MATCH_OWNER_KEY])
    event = move_event(frame)
    if event is None:
        return None
    gained = _shiwei_clubs_gained(event, owner)
    if not gained:
        return None
    state = host.state
    total = _shiwei_progress(state, owner) + gained
    if total >= _SHIWEI_THRESHOLD:
        _shiwei_set_progress(state, owner, 0)
        # 入境走**引擎唯一入境口**（mo-realm 票 02；Q3）：落魔境槽 + 取入境序号，并跑那条
        # 魔境声明的进境副作用（幽思境没有副作用 ⇒ 只是落槽）。同 id 幂等 ⇒ 已在境内
        # （`_shiwei_condition` 的"境内不累计"挡在前面）不会重复走到这里。
        host.enter_realm(frame, owner, MO_YOUSIJING)
        # 入境那一刻：式微台词走**境内**分组（03–04），另播一句「幽思境」（01，**不出墨字**）。
        # 一次入境只出一句幽思境（`realm_id` 复位前不会重复走到这里）。
        _announce(host, owner, MO_SHIWEI, variant=_realm_variant(state, owner))
        _announce(host, owner, MO_YOUSIJING_VOICE_ID, ink=False)
        return None
    _shiwei_set_progress(state, owner, total)
    # 计数**真的涨了**就演一次（用户 2026-12-13 报障：原先只有入境那一下有声）。
    _announce(host, owner, MO_SHIWEI, variant=_realm_variant(state, owner))
    return None


# ---------------------------------------------------------------------------
# 「幽思境」的**回合末收益**（魔境效果 `hero.mo_caozhi.yousijing`；mo-realm 票 02）
#
# 它原先是 `Engine._realm_turn_end` 在 `TURN_END` 钩子**之前**的一次直接调用（`_realm_turn_end`
# 票 01 的写法）。用户 2026-12-15 裁定 Q4 把它搬进**同时机队列**：现在它是一条 ``REALM`` 效果
# 的强制 ``TURN_END`` 钩子，与同座位的武将技能落同一张面、按座位环逐个成候选（Q12：一个候选
# 内跑完 E1–E8）。判据（E1–E8）一字不改，见下表：
#
#   - **首段**（E1/E3/E4）：此刻仍在弃牌堆里、本回合**最后一次**入弃原因不是"使用"的
#     **普通锦囊**（延时锦囊无论何时入弃都排除，E4）；
#   - **奖励**（E5–E7）：首段**实际得到**的牌里有♣ ⇒ 额外一张**任意**锦囊（普通 + 延时），
#     先牌堆、没有才查弃牌堆；看的是实际到手的那批；
#   - **多人**（E8）：按座位序逐个处理，每人**开始时重查**局面——前人已取走的不给后人
#     （座位环 + 逐座位一条 REALM 实例，天然如此）。
#
# 空批**静默**（F4 的前半）：没有可取的牌 ⇒ 条件不成立 ⇒ 连候选都不产出（不落记录、不发
# 提示）。`voice/幽思境` 只在**真的取回牌**时响一次（奖励那张不另响）。
# ---------------------------------------------------------------------------

_YOUSIJING_REQUIREMENT = (
    "魔境（魔·曹植【式微】入境；拥有者自己的回合末）：每名角色回合结束时，处于境中的角色"
    "取回本回合非因使用进入弃牌堆的普通锦囊；若取回的牌里有♣，再获得一张任意锦囊。"
)
"""「幽思境」的牌面（魔境效果的展示文案 = `descriptions.json:skills` 那条的同义句）。"""


def yousijing_first_batch(state: GameState) -> list[int]:
    """首段候选（E1 / E3 / E4）：弃牌堆里**本回合非因使用入弃**的普通锦囊（按弃牌堆序）。

    唯一读点是本回合的引擎事实（:attr:`GameState.turn_discard_log` +
    :meth:`GameState.last_discard_cause` + 当前区域），不是技能私有状态。
    """
    batch: list[int] = []
    for card_id in state.discard:
        if state.last_discard_cause(card_id) in (None, "use"):
            continue
        card = state.card(card_id)
        if card_category(state.pack_id, card.type) is not Category.TRICK:
            continue
        if behavior_for(card).is_delayed:
            continue
        batch.append(int(card_id))
    return batch


def _yousijing_turn_end_condition(host: Any, frame: Frame) -> bool:
    """回合末收益的**候选条件**：拥有者在境内 ∧ 活着 ∧ 此刻真有牌可取（空批静默，F4）。

    自校持有者（``MATCH_OWNER_KEY``）：每名角色各持一种魔境 ⇒ 一个座位一条 REALM 实例，
    条件只看**这名拥有者**此刻能不能取到牌（`realm_id` 那条自校也挡住"别的座位"）。
    """
    owner = frame.data.get(MATCH_OWNER_KEY)
    if owner is None:
        return False
    owner = int(owner)
    state = host.state
    if not in_yousijing(state, owner) or not state.player(owner).alive:
        return False
    return bool(yousijing_first_batch(state))


def _yousijing_bonus_names(state: GameState) -> tuple[str, ...]:
    """奖励那一张的候选牌名：**任意**锦囊（普通 + 延时）的全部牌名。"""
    return tuple(
        dict.fromkeys(
            card.name
            for card in state.cards
            if card_category(state.pack_id, card.type) is Category.TRICK
        )
    )


def _yousijing_turn_end(host: Any, frame: Frame) -> Any:
    """「幽思境」的回合末收益（E1–E8）：这条 REALM 效果在 ``TURN_END`` 上的强制段。

    取牌走 :meth:`Engine.move_in_frame`（``PUT``）：整批搬完才继续。**幂等位按 owner /
    候选记在帧私有**（`<id>:<owner>:stage`）——挂起续跑（搬牌触发的钩子提问）原地重入时
    不重搬、不重播、不重发奖励。
    """
    owner = int(frame.data[MATCH_OWNER_KEY])
    state = host.state
    prefix = f"{MO_YOUSIJING}:{owner}"
    stage = frame.data.get(f"{prefix}:stage")
    if stage == "done":
        return None
    if stage is None:
        batch = yousijing_first_batch(state)
        if not batch:
            frame.data[f"{prefix}:stage"] = "done"
            return None
        frame.data[f"{prefix}:stage"] = "moving"
        frame.data[f"{prefix}:batch"] = tuple(batch)
        # 搬牌走**帧外**形态（`frame=None`，与旧 `Engine._realm_turn_end` 逐字相同）：
        # 收益是"回合末的引擎效果"、不是某张牌的结算 —— 挂起的续跑由引擎的
        # `_move_pending` 接管，返回值只用于"这一步能不能安全推进"。
        control = host.move_in_frame(
            None,
            state.refs(tuple(batch)),
            to_zone=ZoneRef(Zone.HAND, owner),
            reason=MoveReason.PUT,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        stage = "moving"
    if stage == "moving":
        frame.data[f"{prefix}:stage"] = "done"
        batch = tuple(frame.data.get(f"{prefix}:batch", ()))
        if not batch:
            return None
        # 「幽思境」的收益真的发生 ⇒ 播一句随机台词（用户 2026-12-13：与入境同一组素材
        # `voice/幽思境/`，纯语音、不出墨字）。空批已在上面早退 ⇒ 这一句只在**真捞回牌**时
        # 响一次（奖励那张不另响）。
        _announce(host, owner, MO_YOUSIJING_VOICE_ID, ink=False)
        if any(state.card(card_id).suit == "club" for card_id in batch):
            names = _yousijing_bonus_names(state)
            if names:
                host.request_named_cards(
                    None,
                    NamedCardRequest(names=names, to_seat=owner),
                )
    return None


def _yousijing_def() -> SkillDef:
    """「幽思境」的**魔境效果定义**（`carrier=REALM`；mo-realm 票 02）。

    - 进 / 退境**没有副作用**（幽思境的退境点是拥有者实际翻面，由引擎魔境生命周期处理）：
      ``RealmDecl(exits_on_owner_flip=True)``；
    - 临时段 = ``TURN_END`` 的**强制**钩子（Q4：进同时机队列、与武将技能同档同面）。
    """
    return SkillDef(
        skill_id=MO_YOUSIJING,
        locked=False,
        carrier=CarrierKind.REALM,
        skill_type=SkillType.NORMAL,
        hooks=(
            Hook(
                Timing.TURN_END,
                handler=_yousijing_turn_end,
                condition=_yousijing_turn_end_condition,
                forced=True,
            ),
        ),
        realm=RealmDecl(exits_on_owner_flip=True),
        requirement=_YOUSIJING_REQUIREMENT,
        timed_requirements={Timing.TURN_END: "幽思境：取回弃牌堆里符合条件的普通锦囊"},
        # 座位常驻标签：魔境统一标签（`projection._realm_badge`，BADGE_PROVIDERS 按本魔境
        # 效果 id 登记、`SELF` 实例闸 = 引擎魔境槽上是它）。
        badge=BadgeKind.WINDOW,
    )


# ---------------------------------------------------------------------------
# 【黍离】
#
#   出牌阶段限一次，你可以弃置一张牌，然后你选择一项执行：
#   【1】获得两张花色相同的牌；【2】获得一张与弃置牌花色相同的【愁醴】。
#
# **支付在前、选项在后**（用户裁定 C1）：先弃一张手牌或装备区牌，等弃置及其触发全部完成，
# 再按**弃置牌的花色**列出两项。候选在支付后**现算**（弃置触发可能改变两堆），故不能把
# "选一项"做成流水线的第二步——那一步会在弃牌之前被问。实现 = 单步流水线（选成本牌）
# + 效果体里手写"弃 → 算 → 问 → 结算"。
# ---------------------------------------------------------------------------

_SHULI_REQUIREMENT = (
    "出牌阶段限一次，你可以弃置一张牌，然后选择一项执行。"
    "①获得两张与弃置牌花色相同的牌。②获得一张与弃置牌花色相同的【愁醴】。"
)
"""【黍离】的牌面（§1）。"""

_SHULI_GAIN_TWO = "shuli:two"
_SHULI_GAIN_CHOULI = "shuli:chouli"
"""两项的选项 id（文案在 ``options.js:OPTION_LABELS``）。"""

_SHULI_STEP_REQUIREMENTS = {
    "cost": "请选择一张牌弃置",
    "choice": "请选择一项执行",
}
"""逐步文案（§4 询问剧本；``cost`` 走 ``PickCards``，``choice`` 走手写 ``ask_option``）。"""

_CHOULI_NAME = "愁醴"
"""【愁醴】的**牌名**（数据面 `standard.json` 的 card_type.name；选项文本与检索共用）。"""

_SHULI_PAID_KEY = "shuli_paid"
"""帧私有：成本已经弃置（重入不重弃）。"""

_SHULI_CHOICE_KEY = "shuli_choice"
"""帧私有：这一项已经选过（重入不重问）。"""

_SHULI_DONE_KEY = "shuli_done"
"""帧私有：整条结算已经完成（重入不重取）。"""

_SHULI_ASK = "shuli:choice"


def _shuli_suit(state: GameState, card_id: int) -> str | None:
    """弃置牌的花色（唯一决定两项的候选面；C2）——也是本技能"花色"的唯一来源。"""
    return state.card(int(card_id)).suit


def _shuli_pool(state: GameState, suit: str | None) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """两区的同花色候选：``(牌堆, 弃牌堆)``，各按本区顺序。

    「同花色」按**实体牌**判（含【愁醴】）；两区分别随机、无放回，禁止混在一起抽
    （用户裁定 C1 末段）。
    """
    if suit is None:
        return (), ()
    deck = tuple(
        card_id
        for card_id in state.deck
        if state.card(card_id).suit == suit
    )
    discard = tuple(
        card_id
        for card_id in state.discard
        if state.card(card_id).suit == suit
    )
    return deck, discard


def _shuli_chouli_pool(state: GameState, suit: str | None) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """**符合条件的【愁醴】**：两区里同花色的那几张（C3 / C4 的候选来源）。"""
    deck, discard = _shuli_pool(state, suit)
    return (
        tuple(card_id for card_id in deck if state.card(card_id).type == "chouli"),
        tuple(card_id for card_id in discard if state.card(card_id).type == "chouli"),
    )


def _shuli_options(state: GameState, suit: str | None) -> tuple[str, ...]:
    """两项的**列出**（含此刻不可选的那些；C4：②无相符【愁醴】时仍列出并置灰）。"""
    del suit
    return (_SHULI_GAIN_TWO, _SHULI_GAIN_CHOULI)


def _shuli_disabled(state: GameState, paid_suit: str | None) -> tuple[str, ...]:
    """此刻不可选的那几项：①两区同花色都没有 ⇒ 灰；②没有同花色【愁醴】 ⇒ 灰。

    判据读**支付之后**的现局面（C1：弃置及其触发全部完成再算）。
    """
    deck, discard = _shuli_pool(state, paid_suit)
    deck_chouli, discard_chouli = _shuli_chouli_pool(state, paid_suit)
    blocked: list[str] = []
    if not deck and not discard:
        blocked.append(_SHULI_GAIN_TWO)
    if not deck_chouli and not discard_chouli:
        blocked.append(_SHULI_GAIN_CHOULI)
    return tuple(blocked)


def _shuli_offers(state: GameState, ctx: Any, current: Any) -> Any:
    """候选闸门：出牌阶段 + 本人 + 本阶段未用过 + 手牌 / 装备区有牌可弃。"""
    if not _can_offer(state, ctx):
        return current
    player = state.player(ctx.subject)
    if not player.hand and not player.equip:
        return current
    from sgs.state import ActivateSkill

    return (*current, ActivateSkill(skill_id=ctx.skill_id, answers_seq=ctx.answers_seq))


def _shuli_effect(host: Any, frame: Any, answers: Any) -> Any:
    """提交点：弃成本 → 现算两项 → 问一项（置灰）→ 结算。

    各段带帧内游标：成本只弃一次、选项只问一次、整段只结算一次。两项都空时**不弹窗**、
    保留弃牌与已用次数（F2：跳过选择、提示一次——提示由 FW02 的私有反馈给，本段先不弹空窗）。
    """
    state = host.state
    owner = int(frame.data["source"])
    if not frame.data.get(_SHULI_PAID_KEY):
        cost = tuple(int(card_id) for card_id in answers.get("cost", ()))
        if not cost:
            return None
        control = host.move_in_frame(
            frame,
            state.refs(cost),
            to_zone=ZoneRef(Zone.DISCARD),
            reason=MoveReason.DISCARD,
            owner=owner,
            actor=owner,
        )
        if control == "stay":
            return "stay"
        frame.data[_SHULI_PAID_KEY] = True
        frame.data["shuli_suit"] = _shuli_suit(state, cost[0])
        # 成本已弃置 = 这次发动**真的用掉了**（在"选成本"那一步取消 ⇒ 上面已 return，
        # 位不落；两项都不可选也不退次数——F2 的"不返还"同一条口径）。
        _mark_once_per_phase(host, frame)
    suit = frame.data.get("shuli_suit")
    choice = frame.data.get(_SHULI_CHOICE_KEY)
    if choice is None:
        blocked = _shuli_disabled(state, suit)
        options = _shuli_options(state, suit)
        if len(blocked) == len(options):
            # 两项都不成立：不弹空窗、不返还、不重开（F2）。次数与弃牌都已留下。
            # 「提示一次」走 FW02 的同一条**私有**反馈（F1 文案「区域中指定牌不足，获取失败」
            # ——两项都不可选正是"两堆里都没有符合花色的牌"）：只给本人看一次，不进记录流。
            frame.data[_SHULI_CHOICE_KEY] = ""
            note = getattr(host, "note_card_shortfall", None)
            if note is not None:
                note(
                    seat=owner,
                    wanted=1,
                    taken=0,
                    zones=[Zone.DECK.value, Zone.DISCARD.value],
                )
            return None
        answer = host.ask_option(
            frame,
            owner,
            Timing.PHASE_PLAY_IDLE,
            skill_id=_SHULI_ASK,
            options=options,
            optional=False,
            disabled=blocked,
            option_texts={
                _SHULI_GAIN_TWO: "获得两张与弃置牌花色相同的牌",
                _SHULI_GAIN_CHOULI: f"获得一张与弃置牌花色相同的【{_CHOULI_NAME}】",
            },
        )
        if host.suspended(answer):
            return "stay"
        if host.cancelled(answer):
            # 取消 ⇒ 停本段：成本已弃置且次数不返还（F2 同一条口径），但不选、不结算。
            return None
        choice = str(answer.choice)
        frame.data[_SHULI_CHOICE_KEY] = choice
    if frame.data.get(_SHULI_DONE_KEY) or not choice:
        return None
    frame.data[_SHULI_DONE_KEY] = True
    if choice == _SHULI_GAIN_CHOULI:
        _shuli_take_chouli(host, frame, owner, suit)
        return None
    _shuli_take_two(host, frame, owner, suit)
    return None


def _shuli_take_two(host: Any, frame: Any, owner: int, suit: str | None) -> None:
    """①：牌堆同花色随机取至多两张，缺额再从弃牌堆同花色随机补（两区分别随机、无放回）。

    走 FW02 的统一请求（``zones=(DECK, DISCARD)`` + ``count=2``）：牌堆优先、缺额才由弃牌堆
    补，**两区同一条花色闸门**（旧实现靠"先按牌名收窄弃牌堆"绕开花色形参，同一牌名有两种
    花色时会整名不收，故会少拿本该拿得到的牌——FW02 起由请求对象直接判花色）。
    一张都没拿到时引擎发一条私有反馈（F1，只给本人看）。
    """
    host.request_named_cards(
        frame,
        NamedCardRequest(
            names=_all_card_names(host.state),
            suits=(suit,) if suit is not None else (),
            zones=(Zone.DECK, Zone.DISCARD),
            count=2,
            to_seat=owner,
        ),
    )


def _shuli_take_chouli(host: Any, frame: Any, owner: int, suit: str | None) -> None:
    """②：先从牌堆随机获得一张同花色【愁醴】，牌堆没有才从弃牌堆随机获得（C3）。

    同 :func:`_shuli_take_two`：一次请求、两区同一条花色闸门。旧实现的弃牌堆那一路**没有
    花色判据**（原语没有这个形参，且当时用的是"牌名收窄"的绕法而【愁醴】四个花色同名会
    整名不收）⇒ 取到异花色的【愁醴】是确定的实现错误，FW02 起由请求对象判花色。
    """
    host.request_named_cards(
        frame,
        NamedCardRequest(
            names=(_CHOULI_NAME,),
            suits=(suit,) if suit is not None else (),
            zones=(Zone.DECK, Zone.DISCARD),
            count=1,
            to_seat=owner,
        ),
    )


def _all_card_names(state: GameState) -> tuple[str, ...]:
    """牌堆检索用的**全部牌名**（"只按花色收窄"的入口现状；同【锦帆】的写法）。"""
    return tuple(dict.fromkeys(card.name for card in state.cards))


SHULI_FLOW = SkillFlow(
    name="shuli",
    steps=(PickCards(zones=(Zone.HAND, Zone.EQUIP), lo=1, hi=1, key="cost"),),
    effect=_shuli_effect,
)
"""【黍离】的单步流水线：选成本牌 → （效果体里）弃置 → 现算两项 → 问一项 → 结算。"""


def shuli_activate(host: Any, frame: Any) -> Any:
    """【黍离】的发动回调（``catalog.py`` 末尾登记进 ``ACTIVATIONS``）。"""
    return run_flow(host, frame, SHULI_FLOW)


# ---------------------------------------------------------------------------
# 声明
# ---------------------------------------------------------------------------

_WEIQING_DEF = SkillDef(
    skill_id=MO_WEIQING,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _weiqing_offers),),
    hooks=(
        # ①的两个半（强制：牌面没有"可以"）。
        # **不声明 `announce`**（默认静默）：派发环的公告是"这条钩子跑了"，而这两个钩子
        # 每张牌结算 / 每次翻面都会被派发——公告必须由 handler 在**真的摸到牌**那一刻自己发
        # （用户 2026-12-13 报障：原先每张牌结算都出一次维清演出）。
        Hook(
            Timing.STATE_FLIPPED,
            handler=_weiqing_flip_draw,
            forced=True,
        ),
        Hook(
            Timing.RESOLVE_AFTER_END,
            handler=_weiqing_first_trick,
            forced=True,
        ),
    ),
    flow=WEIQING_FLOW,
    requirement=_WEIQING_REQUIREMENT,
    # 座位常驻标签（mo-caozhi 票 01 / FW04）：维清：N（记录张数 + 多牌预览）
    # 与「维清：♣无限」（本回合♣豁免）。登记在 `sgs_web.projection.BADGE_PROVIDERS`。
    badge=BadgeKind.WINDOW,
)

_SHIWEI_DEF = SkillDef(
    skill_id=MO_SHIWEI,
    locked=True,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    hooks=(
        Hook(
            Timing.MOVE_AFTER,
            handler=_shiwei_gain,
            forced=True,
            condition=_shiwei_condition,
        ),
    ),
    requirement=_SHIWEI_REQUIREMENT,
    # 座位常驻标签：式微：X/7（三段进度位）。「幽思境」的标签**不挂在这条技能上**了——
    # mo-realm 票 02 起它挂在**魔境效果** `hero.mo_caozhi.yousijing` 上（`BADGE_PROVIDERS`
    # 按魔境效果 id 登记，`SELF` 实例闸 = 引擎魔境槽在不在）。
    badge=BadgeKind.WINDOW,
)

_SHULI_DEF = SkillDef(
    skill_id=MO_SHULI,
    locked=False,
    carrier=CarrierKind.HERO,
    skill_type=SkillType.NORMAL,
    modifiers=(Modifier(ModifierPoint.CANDIDATES, _shuli_offers),),
    flow=SHULI_FLOW,
    requirement=_SHULI_REQUIREMENT,
    step_requirements=_SHULI_STEP_REQUIREMENTS,
)

MO_CAOZHI_SKILL_DEFS: tuple[SkillDef, ...] = (
    _WEIQING_DEF,
    _SHIWEI_DEF,
    _SHULI_DEF,
    _yousijing_def(),
)
"""魔曹植的三条技能 + 「幽思境」的魔境效果（mo-realm 票 02）。

【愁醴】仍是引擎侧事实（实体基本牌，不是技能定义）；「幽思境」自 mo-realm 票 02 起是
``CarrierKind.REALM`` 的**魔境效果定义**（挂在本条目的技能清单里，进 `CATALOG`，但**不进
武将面**——`hero.skills` 数据表里没有它，`hero_card_skill_ids` 因此不会产出实例）。
"""


def mo_caozhi_skill_definitions() -> tuple[SkillDef, ...]:
    """魔曹植的技能定义（由 :data:`sgs.skills.CATALOG` 末尾并入）。"""
    return MO_CAOZHI_SKILL_DEFS


register_activation(MO_WEIQING, weiqing_activate)
register_activation(MO_SHULI, shuli_activate)

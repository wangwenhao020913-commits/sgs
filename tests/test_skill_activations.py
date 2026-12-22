""" skills-voice 票 01：发动身份（``activation_id``）与出声/亮字两轴的**单元面**。

端到端由各技能自己的用例核（例：``tests/test_hero_shiji_zhi.py`` 的勤政一次发动三条公告
**同号**）；这里只钉三件容易静默坏掉的事：

1. 亮字名单里的每个 id 都真实存在（拼错 = 静默失效，最难查）；
2. 发号键把两段式询问的第二问（``"<key>:manifest"``）当成**同一次发动**，而轮次 / 技能 /
   嵌套层不同就是不同的发动；
3. 载荷的缺省（老读者没这两个字段时行为不变）。
"""

from __future__ import annotations

from sgs.data import load_content_pack
from sgs.engine.game import Engine, SkillActivation
from sgs.resolution import Frame
from sgs.skills import CATALOG
from sgs.skills.ink_announce import INK_FORCED, forced_ink
from sgs.state import Phase
from sgs.state.models import FrameKind
from sgs.timing import Timing

from support import (
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    ran_timing,
    run_queries,
)


def test_every_ink_forced_id_exists_in_catalog():
    """名单里的每个 id 必须都在 ``CATALOG`` 里（拼错就是一条永远不响的强制段）。"""
    missing = sorted(INK_FORCED - set(CATALOG))
    assert missing == [], f"亮字名单里有查不到的技能 id：{missing}"


def test_forced_ink_is_an_exact_match_not_a_prefix():
    """``forced_ink`` 只认整串 id：本体与奖励段是两个技能（先例改用厚俸那一对）。

    skills-voice 票 02 把``hero.huangfusong.zhengjun_mark``从亮字名单里摘掉（整军改由
    **判定段**产事件、带变体），故"本体 / 奖励段"这一对拿仍有奖励段的【厚俸】来钉；
    整军那一对现在两边都不亮字，同样钉住"前缀不会把本体借回来"。
    """
    assert forced_ink("hero.zhujun.houfeng_mark") is True
    assert forced_ink("hero.zhujun.houfeng") is False
    assert forced_ink("hero.huangfusong.zhengjun") is False
    assert forced_ink("hero.huangfusong.zhengjun_mark") is False
    assert forced_ink("") is False
    assert forced_ink("hero.unknown.skill") is False


def _frame(frame_id: int = 7) -> Frame:
    return Frame(kind=FrameKind.DAMAGE, frame_id=frame_id)


def test_activation_key_treats_the_manifest_query_as_the_same_activation():
    """界【遗计】的两问只差派发键的 ``:manifest`` 后缀 ⇒ 必须发到同一个号。"""
    frame = _frame()
    first = Engine.activation_key(
        frame,
        Timing.DAMAGE_AFTER_TAKE,
        "DAMAGE_AFTER_TAKE",
        depth=0,
        seat=1,
        round=2,
        skill_id="hero.jie_guojia.yiji",
    )
    second = Engine.activation_key(
        frame,
        Timing.DAMAGE_AFTER_TAKE,
        "DAMAGE_AFTER_TAKE:manifest",
        depth=0,
        seat=1,
        round=2,
        skill_id="hero.jie_guojia.yiji",
    )
    assert first == second


def test_activation_key_separates_rounds_skills_and_nesting():
    """轮次 / 技能 / 嵌套层号任一不同 ⇒ 不同的发动（逐点伤害、同键嵌套都不许并成一条）。"""
    frame = _frame()

    def key(**over):
        """同名同帧同轮的发号键；``over`` 只改一个维度。"""
        args: dict[str, object] = {
            "depth": 0,
            "seat": 0,
            "round": 0,
            "skill_id": "hero.weiyan.kuanggu",
        }
        args.update(over)
        return Engine.activation_key(
            frame, Timing.DAMAGE_AFTER_TAKE, "DAMAGE_AFTER_TAKE", **args  # type: ignore[arg-type]
        )

    assert key() == key()
    assert key(round=1) != key()
    assert key(skill_id="hero.jushou.shibei") != key()
    assert key(depth=1) != key()
    assert key(seat=2) != key()
    assert Engine.activation_key(
        _frame(frame_id=8), Timing.DAMAGE_AFTER_TAKE, "DAMAGE_AFTER_TAKE",
        depth=0, seat=0, round=0, skill_id="hero.weiyan.kuanggu",
    ) != key()


def test_activation_payload_defaults_keep_old_behaviour():
    """缺省（老读者 / 手工构造）⇒ 无号、亮字、无变体；与改造前的载荷等价。"""
    event = SkillActivation(seq=3, seat=0, skill_id="hero.jie_zhouyu.yingzi")
    assert event.activation_id == 0
    assert event.ink is True
    # skills-voice 票 02 的加法：变体目录缺省 = None（不分变体），老读者看到的载荷不变。
    assert event.variant is None


# ---------------------------------------------------------------------------
# 表演**两条通道只能选一条**（2026-12-08 retro 票 04）
# ---------------------------------------------------------------------------
"""接入层的 ``skill_events`` 由两路合成：① 记录流里已接受的 ``ActivateSkill``；
② 引擎的 ``skill_activations`` 缓冲（锁定技 / 觉醒技 / ``Hook.forced`` 段 / 转化技 +
handler 自己调的 ``announce_skill``）。

于是"同一个技能一次发动演两遍"有两副面孔，都是**声明面**可查的：

- ``Hook(announce=True)`` 的 handler **又**调 ``announce_skill`` ⇒ 派发环记一条 + handler 记一条；
- **要经过"是否发动"应答**的钩子（既没有 ``forced=True``、也不是锁定 / 觉醒技）的 handler 调
  ``announce_skill`` ⇒ 记录流那条已接受的 ``ActivateSkill`` 已经派生过一次。

用户 2026-12-07 报障就是前者（鹰视 / 锋藏各飘两遍，探针：同一次鹰视② 两条事件
``seq 14`` 与 ``seq 20``）。这里用 AST 把规则钉在声明面上：口径写错就红，不必等到实机。
"""

import ast
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[1] / "src" / "sgs" / "skills"

_ANNOUNCING_HANDLERS: dict[str, tuple[str, ...]] = {}


def _announcing_functions(tree: ast.Module) -> dict[str, ast.AST]:
    """模块里**自己调 ``announce_skill``** 的函数（按名字索引）。"""
    funcs: dict[str, ast.AST] = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for inner in ast.walk(node):
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == "announce_skill"
            ):
                funcs[node.name] = node
                break
    return funcs


def _hook_calls(tree: ast.Module) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Hook"
    ]


def _keyword(call: ast.Call, name: str) -> ast.AST | None:
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _is_true(call: ast.Call, name: str) -> bool:
    value = _keyword(call, name)
    return isinstance(value, ast.Constant) and value.value is True


def _forced_by_skill(tree: ast.Module) -> set[tuple[str, int]]:
    """``hooks=(...)`` 里、所属技能**本来就是强制段**的那些 Hook（按 ``(文件, 行号)``）。

    判据 = 声明面的事实：``locked=True``、``skill_type=SkillType.AWAKENING`` 或hook 自己
    ``forced=True``（``catalog._dispatch`` 的 ``forced = locked or AWAKENING``）。
    """
    forced: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        hooks = _keyword(node, "hooks")
        if hooks is None:
            continue
        skill_locked = _is_true(node, "locked")
        skill_type = _keyword(node, "skill_type")
        awakening = (
            isinstance(skill_type, ast.Attribute) and skill_type.attr == "AWAKENING"
        )
        for hook in ast.walk(hooks):
            if not (isinstance(hook, ast.Call) and isinstance(hook.func, ast.Name) and hook.func.id == "Hook"):
                continue
            if skill_locked or awakening or _is_true(hook, "forced"):
                forced.add(hook.lineno)
    return forced


def test_no_hook_double_announces_the_same_activation() -> None:
    """声明面审计：``Hook(announce=True)`` 的 handler 不许再自己 ``announce_skill``。"""
    offenders: list[str] = []
    for path in sorted(SKILLS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        announcing = _announcing_functions(tree)
        for hook in _hook_calls(tree):
            if not _is_true(hook, "announce"):
                continue
            handler = _keyword(hook, "handler")
            if not isinstance(handler, ast.Name) or handler.id not in announcing:
                continue
            offenders.append(f"{path.name}:{hook.lineno} handler={handler.id}")
    assert not offenders, (
        "这些钩子在声明面写了 `announce=True`，handler 里又调了 `announce_skill` ⇒ "
        "同一次发动会飘两遍墨字 / 两条语音。强制段只留 handler 那一条（删 `announce=True`）："
        f"{offenders}"
    )


def test_an_optional_hook_handler_never_announces_by_itself() -> None:
    """可选段（要问"是否发动"）的演出由**已接受的 ``ActivateSkill``** 派生，handler 不许再公告。"""
    offenders: list[str] = []
    for path in sorted(SKILLS_DIR.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        announcing = _announcing_functions(tree)
        forced = _forced_by_skill(tree)
        for hook in _hook_calls(tree):
            handler = _keyword(hook, "handler")
            if not isinstance(handler, ast.Name) or handler.id not in announcing:
                continue
            if hook.lineno in forced:
                continue
            offenders.append(f"{path.name}:{hook.lineno} handler={handler.id}")
    assert not offenders, (
        "这些钩子会经过『是否发动』应答，而 handler 又调了 `announce_skill` ⇒ "
        "与记录流派生的那一次重复。可选段应删掉 handler 里的公告（强制段才由 handler 公告）："
        f"{offenders}"
    )


# ---------------------------------------------------------------------------
# 觉醒技不许静音（script-batch-2 票 05）
# ---------------------------------------------------------------------------
"""觉醒技是**强制段**：派发环不问「是否发动」，``Hook.announce`` 缺省 ``False`` ⇒ 默认静默。
12 条觉醒技里有 6 条因此台词素材再全也不出声（用户 2026-12-09 裁定补上）。

它出声只有两条路，本节的断言两条都认：

1. 进 :data:`~sgs.skills.ink_announce.INK_FORCED` 名单——派发环跑完记一条发动事实；
2. 自己的 handler / 流水线 effect 里手调 ``announce_skill``（今天 5 条这么写：心汉 /
   自立×2 / 志继·姜维 / 覆朝 / 迂难）。

判据按**数据侧**枚举（``heroes.*.json`` 里的 ``AWAKENING``），下一批新武将漏接会当场红。
"""

import inspect
import json
from functools import lru_cache

_DATA_FILES = Path(__file__).resolve().parents[1] / "src" / "sgs" / "data" / "files"


def _awakening_skills() -> list[tuple[str, str]]:
    """数据侧的全部觉醒技 ``(全限定技能 id, 中文名)``（排除 ☆ 授予技能：它不是觉醒本体）。"""
    found: list[tuple[str, str]] = []
    for path in sorted(_DATA_FILES.glob("heroes.*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        for hero in document.get("heroes") or []:
            for skill in hero.get("skills") or []:
                if skill.get("skill_type") != "AWAKENING" or skill.get("granted_by"):
                    continue
                found.append((f"hero.{hero['id']}.{skill['id']}", str(skill["name"])))
    return found


@lru_cache(maxsize=None)
def _parsed_module(path: str) -> tuple[ast.Module, dict[str, ast.AST]]:
    """一个技能的**定义模块**：整棵 AST + 顶层函数表（按名字；追 helper 调用用）。"""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    return tree, functions


def _node_announces(
    node: ast.AST | None, functions: dict[str, ast.AST], seen: set[str] | None = None
) -> bool:
    """这一段（含它调用的**同模块顶层 helper**）里出现过 ``announce_skill`` 吗。

    追一层 helper 是必须的：迂难在 ``_yunan_effect`` 里调 ``_announce_yunan``，公告藏在
    后者的 ``getattr(host, "announce_skill", None)`` 里——只看 effect 自己会把它判成静音。
    """
    if node is None:
        return False
    seen = set() if seen is None else seen
    for inner in ast.walk(node):
        # 两种现役写法：直接 ``host.announce_skill(...)``，或 ``getattr(host, "announce_skill")``
        # （测试替身没有这条入口时要静默跳过，故属性名被写成了字符串常量）。
        if isinstance(inner, ast.Attribute) and inner.attr == "announce_skill":
            return True
        if isinstance(inner, ast.Constant) and inner.value == "announce_skill":
            return True
    for inner in ast.walk(node):
        if not (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name)):
            continue
        name = inner.func.id
        callee = functions.get(name)
        if callee is None or name in seen:
            continue
        seen.add(name)
        if _node_announces(callee, functions, seen):
            return True
    return False


def _function_announces(function: object) -> bool:
    """这个回调（handler / 流水线 effect）自己会公告吗。"""
    try:
        path = inspect.getsourcefile(function)  # type: ignore[arg-type]
    except TypeError:
        return False
    if not path:
        return False
    try:
        tree, functions = _parsed_module(path)
    except (OSError, SyntaxError):
        return False
    # 先按**行号**定位函数节点（嵌套闭包 = 流水线的 effect 也能命中），再按限定名首段兜底。
    first = getattr(getattr(function, "__code__", None), "co_firstlineno", None)
    node = next(
        (
            candidate
            for candidate in ast.walk(tree)
            if isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef))
            and candidate.lineno == first
        ),
        None,
    )
    if node is None:
        root = str(getattr(function, "__qualname__", "")).split(".", 1)[0]
        node = functions.get(root)
    return _node_announces(node, functions)


def _speaks(skill_id: str) -> bool:
    """这条觉醒技会响吗：亮字名单 ∪ （它自己的 handler / 流水线 effect 公告）。"""
    if forced_ink(skill_id):
        return True
    definition = CATALOG.get(skill_id)
    if definition is None:
        return False
    for hook in definition.hooks:
        flow = getattr(hook, "flow", None)
        candidates = [getattr(hook, "handler", None)]
        if flow is not None:
            candidates.append(getattr(flow, "effect", None))
        if any(function is not None and _function_announces(function) for function in candidates):
            return True
    return False


def test_no_awakening_skill_is_silent() -> None:
    """12 条觉醒技**全部**会响（票 05 DoD；素材全静音 = 实机上听不出来）。

    失败信息逐条列出"名单没有、effect 也不公告"的技能 id。补名单之前先想清楚：那条觉醒技
    的 effect 是不是已经自己公告过了——两头都写会让同一次觉醒飘两遍（见上一节两条审计）。
    """
    skills = _awakening_skills()
    assert len(skills) >= 12, f"数据侧只枚举到 {len(skills)} 条觉醒技 ⇒ 枚举本身坏了"
    silent = [f"{skill_id}（{name}）" for skill_id, name in skills if not _speaks(skill_id)]
    assert silent == [], f"这些觉醒技一条事件都不产（亮字名单与 effect 公告都没有）：{silent}"


# ---------------------------------------------------------------------------
# bug-batch-2026q6 票 15：【狂骨】的距离快照不是一次发动
# ---------------------------------------------------------------------------
"""标准【狂骨】有两条时机钩子：``DAMAGE_TAKE`` 的距离快照（只写帧私有键）与
``DAMAGE_AFTER_DEAL`` 的逐点回复。快照漏了 ``bookkeeping=True`` 时，锁定技 + 亮字名单
会让它和真正的回复各记一条 ``skill_activations`` ⇒ 一次伤害播报两遍。

这里的基线钉**引擎发动缓冲**（表现层唯一入口）的条数：一次 1 点伤害恰好一条、2 点伤害
逐点各一条；快照不得再补一条。既有行为断言（回复、距离取值时点）仍在
``test_hero_feng.py`` / ``test_hero_jie_feng.py``。
"""

_KUANGGU = "hero.weiyan.kuanggu"


def _kuanggu_damage_engine(*, two_points: bool = False):
    """标准魏延对 1 号位造成 1 / 2 点伤害；目标无防御牌，跑到这张牌的使用链结束。"""
    if two_points:
        pack = load_content_pack(deck_profile="standard_ex_160")
        scimitar = cards_of_type(pack, "ancient_scimitar")[0]
        slash = cards_of_type(pack, "slash")[0]
        seats = [
            SeatSpec(hero="weiyan", hp=2, equip=(scimitar,), hand=(slash,)),
            SeatSpec(hp=4),
        ]
        used = (slash, scimitar)
    else:
        pack = load_content_pack()
        slash = cards_of_type(pack, "slash")[0]
        seats = [SeatSpec(hero="weiyan", hp=3, hand=(slash,)), SeatSpec(hp=4)]
        used = (slash,)
    state = build_state(
        pack=pack,
        seats=seats,
        deck=deck_excluding(pack, *used),
        turn_seat=0,
        phase=Phase.PLAY,
    )
    engine = Engine.from_state(state, seed=17)
    engine.start_use(state.card(slash), source=0, targets=(1,))
    run_queries(
        engine,
        [PassPlayer(), PassPlayer()],
        lambda current: not current.stack and ran_timing(current, Timing.DAMAGE_END),
    )
    return engine, state


def test_kuanggu_one_damage_point_records_exactly_one_activation():
    """1 点伤害 ⇒ 只有真正回复的那一条发动；距离快照不再多记一条。"""
    engine, state = _kuanggu_damage_engine()

    assert state.player(0).hp == 4, "前提：狂骨确实回复了 1 点体力"
    assert [(event.skill_id, bool(event.ink)) for event in engine.skill_activations] == [
        (_KUANGGU, True)
    ], f"一次伤害只该有一条【狂骨】发动（墨字）：{engine.skill_activations}"


def test_kuanggu_two_damage_points_record_one_activation_per_point():
    """2 点伤害 ⇒ 逐点各一条，共两条；快照不按点各多出一条。"""
    engine, state = _kuanggu_damage_engine(two_points=True)

    assert state.player(1).hp == 2, "前提：古锭刀对空手目标造 2 点伤害"
    assert [(event.skill_id, bool(event.ink)) for event in engine.skill_activations] == [
        (_KUANGGU, True),
        (_KUANGGU, True),
    ], f"两点伤害该各有且仅有一条【狂骨】回复发动：{engine.skill_activations}"

""" skills-voice 票 01：发动身份（``activation_id``）与出声/亮字两轴的**单元面**。

端到端由各技能自己的用例核（例：``tests/test_hero_shiji_zhi.py`` 的勤政一次发动三条公告
**同号**）；这里只钉三件容易静默坏掉的事：

1. 亮字名单里的每个 id 都真实存在（拼错 = 静默失效，最难查）；
2. 发号键把两段式询问的第二问（``"<key>:manifest"``）当成**同一次发动**，而轮次 / 技能 /
   嵌套层不同就是不同的发动；
3. 载荷的缺省（老读者没这两个字段时行为不变）。
"""

from __future__ import annotations

from sgs.engine.game import Engine, SkillActivation
from sgs.resolution import Frame
from sgs.skills import CATALOG
from sgs.skills.ink_announce import INK_FORCED, forced_ink
from sgs.state.models import FrameKind
from sgs.timing import Timing


def test_every_ink_forced_id_exists_in_catalog():
    """名单里的 28 个 id 必须都在 ``CATALOG`` 里（拼错就是一条永远不响的强制段）。"""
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

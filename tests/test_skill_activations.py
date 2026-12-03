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

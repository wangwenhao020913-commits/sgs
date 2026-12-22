"""``skill_state`` 的**位段分配审计**（2026-12-08 retro 票 01）。

## 为什么要有这条

``GameState.skill_state`` 是**全仓共用的一个 ``int``**：每条技能实例一个键，位段由各技能
自己挑。而 ``catalog.reset_phase_skill_state`` 在**每个出牌阶段开始**把
``_PHASE_STATE_MASK`` 里的位对**全部实例键**清一遍、``reset_turn_skill_state`` 在回合末清
``_TURN_USED``。位段挑错不会报错，只会让"该记住的事"在某个时刻被静默抹掉。

真实代价（用户 2026-12-07 实机报障，锋·司马懿）：【锋藏】把"下次翻面降级"放在 bit 0、
"本轮用 / 打出过手牌"放在 bit 8..17——前者是 A 族阶段位、后者是【仁德】座位上段 ⇒ 任意一名
角色进入出牌阶段就清空，表现为"① 翻面后永不降级、② 误判没用手牌"。2 人局单测全绿（他的
回合紧邻轮开始）。本文件把这类错误变成**提交前就红**。

## 它检查什么

1. **发现**：AST 扫 ``src/sgs/skills/*.py`` 里"形状就是位段"的模块级常量（见下），
   凡未登记 ⇒ 红（新增位段必须登记一行，登记即声明"这几位归我"）；
2. **登记不腐**：登记了但源码里扫不到 ⇒ 红（防止改了名字 / 形状后名单滞留）；
3. **两两不重叠**：所有登记位段彼此不相交（跨模块也算）——上面两个真实撞号就是这条抓到的：
   【回天】原占 bit 24（与【定乱】座位段 24..31 撞）、【驭雳】② 原占 bit 56（与【奋音】
   花色段 56..57 撞）；
4. **阶段作用域显式**：落在 ``_PHASE_STATE_MASK`` 里的位只许是 ``_PHASE_MASK_OWNERS`` 那几个
   （它们本身就是阶段掩码的分量）；反方向也查——声明了却没落进掩码就是过期声明。

## 扫的是什么形状（保守，宁少勿假）

只认"表达式本身就是位"的模块级常量：``1 << N`` / ``K << S`` / ``K` 位集``、``*_MASK`` /
``*_BITS`` / ``*_BIT`` 里可常量折叠的整型、以及 ``*_SHIFT`` 配同前缀 ``*_WIDTH`` 的位段。
**只扫 ``skill_state`` 相关模块**（源码里出现 ``skill_state`` 的那些）：``Marker.payload``
（整肃的进度位段）与牌 id 命名段（``virtual.UNBOUNDED_ID_BAND``）是**另一个 int**，
不在此列——`_NOT_SKILL_STATE` 记那些"形状像位、其实不是"的名字（出现即说明扫描口径要复核）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import sgs.skills.catalog as catalog_module
from sgs.skills import active as active_module

SKILLS_DIR = Path(__file__).resolve().parents[1] / "src" / "sgs" / "skills"

_BITS: dict[tuple[str, str], tuple[int, int]] = {
    ("active.py", "_SIZI_EXTRA_BIT"): (92, 92),
    ("active.py", "_SIZI_REMAINING_MASK"): (86, 88),
    ("active.py", "_SIZI_X_MASK"): (89, 91),
    ("active.py", "_SIZI_USED_SLASH_MASK"): (93, 100),
    ("catalog.py", "_GIVEN_TO_MASK"): (6, 13),
    ("catalog.py", "_USED_SECOND"): (14, 14),
    ("catalog.py", "_HUANGTIAN_MASK"): (15, 22),
    ("catalog.py", "_PHASE_USE_MASK"): (32, 35),
    ("catalog.py", "_QIANXUN_COST_MASK"): (48, 50),
    ("catalog.py", "_QIANXUN_EFFECT_MASK"): (52, 54),
    ("catalog.py", "_QIANXUN_WINDOW"): (51, 51),
    ("catalog.py", "_RUNWEI_EXTRA"): (129, 129),
    ("catalog.py", "_RUNWEI_LAST_GAIN_MASK"): (130, 132),
    ("catalog.py", "_RUNWEI_LOST_MASK"): (133, 135),
    ("active.py", "_RUNWEI_GAINED_MASK"): (136, 143),
    # shanbao-sunce 票 01：孙策【制霸】的"本阶段已用过制霸的座位"位段（座位 0..7）。
    ("catalog.py", "_ZHIBA_MASK"): (174, 181),
    ("hero_bingshi.py", "_SH_LAST_MASK"): (144, 147),
    ("catalog.py", "_CONDITION_SATISFIED"): (23, 23),
    ("hero_bingshi_shi.py", "_YUNAN_ROUND_DEATH"): (101, 101),
    ("hero_feng_simayi.py", "_FZ_PENDING"): (102, 102),
    ("hero_feng_simayi.py", "_FZ_OWN_FLIP"): (103, 103),
    ("hero_feng_simayi.py", "_FZ_OWN_VALUE"): (104, 104),
    ("hero_feng_simayi.py", "_FZ_HAND_SHIFT"): (105, 114),
    ("hero_feng_simayi.py", "_FC_FLIPPED_EVER"): (115, 115),
    ("hero_guanyu.py", "_YIYUN_SUIT_BITS"): (44, 47),
    ("hero_mou_gong_neng.py", "_YC_DEFENSE_BIT"): (118, 118),
    ("hero_mou_gong_neng.py", "_YC_ROUND_SHIFT"): (119, 128),
    ("hero_mou_gong_neng.py", "_MOU_TUXI_USES_MASK"): (148, 149),
    ("hero_mou_gong_neng.py", "_YIJUE_USED_MASK"): (150, 157),
    ("hero_mou_gong_neng.py", "_YIJUE_CANCEL_MASK"): (158, 165),
    ("hero_mou_gong_zhi.py", "_JIJIANG_MOU_SKIP_BITS"): (64, 71),
    ("hero_mou_gong_zhi.py", "_ZHANGWU_BLACK_BIT"): (80, 80),
    ("hero_mou_gong_zhi.py", "_ZHANGWU_COUNT_BITS"): (82, 85),
    ("hero_shiji_yong.py", "_YULI_DEAL_BIT"): (55, 55),
    ("hero_shiji_yong.py", "_YULI_TAKE_BIT"): (117, 117),
    ("hero_sp1.py", "_LIANGZHU_SEAT_BITS"): (36, 43),
    ("hero_sp1.py", "_FENXUN_SEAT_BITS"): (166, 173),
    ("hero_xiuli.py", "_FENYIN_COLOR_BITS"): (56, 57),
    ("hero_yan.py", "_HUITIAN_FIRED"): (116, 116),
    ("hero_yujin.py", "_SEAT_BITS"): (24, 31),
    # sp12-wangyuanji 票 01：王元姬【谦冲】② 本阶段所选大类的码 / 【尚俭】本回合失去牌数。
    # 两段都**不进** `_PHASE_STATE_MASK`（谦冲要"本阶段一结束就失效"、尚俭的作用域是回合），
    # 复位分别靠 `PHASE_PLAY_END` / `TURN_START` 两条簿记段。
    ("hero_sp12.py", "_QIANCHONG_TYPE_MASK"): (182, 183),
    ("hero_sp12.py", "_SHANGJIAN_LOST_MASK"): (184, 191),
    # sp12-zhaotong-zhaoguang 票 01：赵统赵广【龙渊】的觉醒条件 = 本局已发动【翊赞】次数
    # （饱和 3）。作用域 = **整局**、不进任何复位掩码；写点 = 两条簿记钩子
    # （USE_ON_USE / PLAY_ON_PLAY）。
    ("hero_sp12.py", "_YIZAN_COUNT_MASK"): (192, 193),
    # sp10-zhangyi 票 01：张翼【执义】的"本回合使用 / 打出过的基本牌名"（每个牌名一位，
    # 内容包的基本牌名恒 ≤ 8 个）。作用域 = **一个回合**、`TURN_START` 簿记段清零；
    # 写点 = USE_ON_USE / PLAY_ON_PLAY 两条簿记钩子（打出也算）。
    ("hero_sp10.py", "_ZHIYI_BASIC_MASK"): (194, 201),
    # mo-caozhi 票 01：【式微】的累积进度（0–7，见 `hero_mo_caozhi._SHIWEI_MASK`）。
    # 0–204 已被既有技能占满，故从 205 起取三位；失去技能时 `prune_skill_state` 清键 ⇒
    # "失去【式微】清除入口进度"（用户裁定 B5）不需要另写清理点。
    ("hero_mo_caozhi.py", "_SHIWEI_MASK"): (205, 207),
    # sp8-luzhi 票 01：鲁芝【清忠】的"本出牌阶段已发动、阶段末要交换"位。作用域 = 一个出牌
    # 阶段 ⇒ 并入 `_PHASE_STATE_MASK`，由 `reset_phase_skill_state` 在出牌阶段起点清。
    ("catalog.py", "_QINGZHONG_PENDING"): (202, 202),
    # jie-huo-yanliang 票 01：界颜良文丑【双雄】"以此法获得的牌"的颜色（0 无 / 1 红 / 2 黑）。
    # 作用域 = **一个回合**，复位点 = 自己的 `TURN_END` 簿记段（不并入 `_PHASE_STATE_MASK`：
    # 转化许可要活到出牌阶段之后的弃牌 / 结束阶段）。不借 `Player.shuangxiong_judge_color`——
    # 那是标版的字段，两版同场（左慈【化身】一类）时不能互相覆盖。
    ("phase_body.py", "_JSX_COLOR_SHIFT"): (203, 204),
    # sp3-caiwenji 票 01：SP蔡文姬【默识】的"本回合出牌阶段使用过的第一 / 第二张牌名"
    # （两槽 × 6 bit，0 = 空）。作用域 = **一个回合**、`TURN_START` 簿记段清零；
    # 写点 = `USE_ON_USE` 簿记钩子（打出不算、视为使用 / 转化产物照记）。
    ("hero_sp3.py", "_MOSHI_RECORD_MASK"): (208, 219),
    # bingshi-qi-dengai 票 01：势邓艾【急袭】的本回合目标集（座位 0..7）、本回合末已发动
    # 位、回合戳（`turn_seq` 低 16 位）。作用域 = 一个回合，复位靠戳而不是引擎清理。
    ("hero_bingshi_qi.py", "_JIXI_TARGET_MASK"): (220, 227),
    ("hero_bingshi_qi.py", "_JIXI_USED_BIT"): (228, 228),
    ("hero_bingshi_qi.py", "_JIXI_TURN_MASK"): (229, 244),
}
"""位段登记表（**唯一位分配真源**）：``(模块文件名, 常量名) -> 闭区间 [起, 止]``。

新增一条"要记住一件事"的技能位，就在这里加一行（并在模块里写清为什么从这一位起）。
**下一段的起点 = 245**（102..117 已用：锋·司马懿 102..115 / 【回天】116 / 【驭雳】② 117；
118..128 = 谋公孙瓒【义从】的"本轮"位段 + 选项位；129..147 = 势陆郁生【润微】的再次发动 /
X / 已失去三段 + 本回合获得掩码 + 霜怀的上一次目标段；174..181 = 孙策【制霸】的座位段；
182..183 = 王元姬【谦冲】② 所选大类；184..191 = 王元姬【尚俭】本回合失去牌数；
192..193 = 赵统赵广【翊赞】的发动次数；194..201 = 张翼【执义】的基本牌名段；
202 = 鲁芝【清忠】的"本阶段已发动、阶段末要交换"；203..204 = 界颜良文丑【双雄】本回合
"以此法获得的牌"的颜色；220..244 = 势邓艾【急袭】的本回合目标集 / 已发动 / 回合戳）。
"""

_NOT_SKILL_STATE: dict[tuple[str, str], str] = {}
"""形状像位段、但**不住** ``skill_state`` 的常量（``Marker.payload`` / 牌 id 段 …）。

登记在这里等于写明"它属于另一个 int"；扫到未登记的形状 ⇒ 红，逼下一个作者复核口径。
今天的扫描口径（只认出现 ``skill_state`` 的模块）已经把 ``zhengsu.py`` / ``virtual.py``
排除在外，故本表为空。
"""

_PHASE_MASK_OWNERS: frozenset[tuple[str, str]] = frozenset(
    {
        ("catalog.py", "_GIVEN_TO_MASK"),
        ("catalog.py", "_USED_SECOND"),
        ("catalog.py", "_HUANGTIAN_MASK"),
        ("catalog.py", "_PHASE_USE_MASK"),
        ("catalog.py", "_QIANXUN_COST_MASK"),
        ("catalog.py", "_RUNWEI_EXTRA"),
        ("catalog.py", "_RUNWEI_LAST_GAIN_MASK"),
        ("catalog.py", "_RUNWEI_LOST_MASK"),
        # shanbao-sunce 票 01：孙策【制霸】的座位位段——作用域 = **本出牌阶段**
        # （"每名吴势力角色每个出牌阶段一次"），随阶段复位是**对的**。
        ("catalog.py", "_ZHIBA_MASK"),
        # sp8-luzhi 票 01：鲁芝【清忠】的"本阶段已发动、阶段末要交换"位——作用域就是
        # 这个出牌阶段（牌面第二段挂在同一个阶段的阶段末），随阶段复位是**对的**。
        ("catalog.py", "_QINGZHONG_PENDING"),
    }
)
"""**允许**落在 ``_PHASE_STATE_MASK`` 里的位段（= 那个掩码自己的分量）。

它们每个都是"本出牌阶段"作用域，被 ``reset_phase_skill_state`` 清掉是**对的**；
别的任何位段都不许落进来（落进来 = 阶段开始被静默抹掉）。
"""


def _fold(node: ast.AST, env: dict[str, int]) -> int | None:
    """把模块级常量表达式折成整数（只认 ``<<`` / ``|``；认不出返回 ``None``）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return int(node.value)
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.LShift, ast.BitOr)):
        left, right = _fold(node.left, env), _fold(node.right, env)
        if left is None or right is None:
            return None
        return left << right if isinstance(node.op, ast.LShift) else left | right
    return None


def _scan() -> dict[tuple[str, str], tuple[int, int]]:
    """扫出"形状就是位段"的模块级常量（口径见模块 docstring）。"""
    found: dict[tuple[str, str], tuple[int, int]] = {}
    for path in sorted(SKILLS_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "skill_state" not in text:
            continue
        tree = ast.parse(text)
        env: dict[str, int] = {}
        assigns: list[tuple[str, ast.AST]] = []
        for node in tree.body:
            name: str | None = None
            value: ast.AST | None = None
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                name, value = node.targets[0].id, node.value
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.value is not None
            ):
                name, value = node.target.id, node.value
            if name is None or value is None:
                continue
            folded = _fold(value, env)
            if folded is not None:
                env[name] = folded
            assigns.append((name, value))
        for name, value in assigns:
            if name.endswith("_SHIFT"):
                width = env.get(name[: -len("_SHIFT")] + "_WIDTH")
                start = env.get(name)
                if start is not None and width is not None:
                    found[(path.name, name)] = (start, start + width - 1)
                continue
            shaped = isinstance(value, ast.BinOp) and isinstance(value.op, ast.LShift)
            if not (shaped or name.endswith(("_MASK", "_BITS", "_BIT"))):
                continue
            if isinstance(value, ast.BinOp) and isinstance(value.op, ast.BitOr):
                continue  # 组合掩码：分量各自成行
            folded = _fold(value, env)
            if folded is None or folded <= 0:
                continue
            indices = [bit for bit in range(folded.bit_length()) if folded >> bit & 1]
            found[(path.name, name)] = (indices[0], indices[-1])
    return found


def _bits(span: tuple[int, int]) -> frozenset[int]:
    start, end = span
    return frozenset(range(start, end + 1))


def _mask_bits(value: int) -> frozenset[int]:
    return frozenset(bit for bit in range(value.bit_length()) if value >> bit & 1)


def test_every_skill_state_bit_field_is_registered() -> None:
    """扫到的位段必须登记；登记的必须还扫得到（名单不许滞留）。"""
    discovered = _scan()
    missing = sorted(set(discovered) - set(_BITS) - set(_NOT_SKILL_STATE))
    stale = sorted(set(_BITS) - set(discovered))
    assert not missing, (
        "这些位段形状出现在源码里但没登记："
        f"{missing}\n→ 在 tests/test_hero_skill_state_bits.py 的 `_BITS` 里加一行"
        "（并写清为什么从这一位起）"
    )
    assert not stale, f"登记了但源码里扫不到（改名 / 改了形状？）：{stale}"
    for key, span in _BITS.items():
        assert discovered[key] == span, f"{key} 的登记区间与源码不符：{span} vs {discovered[key]}"


def test_registered_bit_fields_never_overlap() -> None:
    """所有位段两两不相交——跨模块也算（同一局里这些技能可能同时在）。

    这条抓到过两处**存量**撞号（2026-12-08）：【回天】的 bit 24 撞【定乱】座位段 24..31、
    【驭雳】② 的 bit 56 撞【奋音】花色段 56..57 ⇒ 同局时先写的一方改坏另一方。
    """
    owners: dict[int, list[tuple[str, str]]] = {}
    for key, span in _BITS.items():
        for bit in _bits(span):
            owners.setdefault(bit, []).append(key)
    clashes = {
        bit: sorted(names) for bit, names in owners.items() if len(names) > 1
    }
    assert not clashes, "这些位被多条技能同时占用：" + "；".join(
        f"bit {bit} = {names}" for bit, names in sorted(clashes.items())
    )


def test_only_phase_scoped_fields_live_inside_the_phase_reset_mask() -> None:
    """阶段复位掩码里的位只许是它自己的分量（别的技能落进来 = 阶段开始被抹掉）。"""
    phase_bits = _mask_bits(catalog_module._PHASE_STATE_MASK)
    intruders = {
        key: span
        for key, span in _BITS.items()
        if _bits(span) & phase_bits and key not in _PHASE_MASK_OWNERS
    }
    assert not intruders, (
        "这些位段落在 _PHASE_STATE_MASK 里、但不是它的分量（会随出牌阶段开始被清）："
        f"{sorted(intruders)}"
    )
    for key in sorted(_PHASE_MASK_OWNERS):
        assert key in _BITS, f"{key} 声明为阶段分量，但登记表里没有它"
        assert _bits(_BITS[key]) & phase_bits, (
            f"{key} 声明为阶段分量，但已不在掩码里"
        )


def test_the_phase_mask_still_matches_the_a_family_bits() -> None:
    """A 族三个阶段位确实在掩码里、且整局位不在（与 `test_hero_active` 的并集断言互证）。"""
    family_bits = (
        active_module._USED | active_module._RECOVERED | active_module._GAVE_ANY
    )
    mask_bits = _mask_bits(catalog_module._PHASE_STATE_MASK)
    assert _mask_bits(family_bits) <= mask_bits, "A 族阶段位必须被阶段复位覆盖"
    for name in ("_LIMITED_USED", "_AWAKENED", "_TURN_USED", "_CONDITION_SATISFIED"):
        bits = _mask_bits(int(getattr(catalog_module, name)))
        assert not bits & mask_bits, f"{name} 是跨阶段 / 整局位，不该进阶段掩码"

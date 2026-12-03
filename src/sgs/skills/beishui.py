"""关键词「背水」的业务层约定（背水批；机制权威 = 用户 2026-12-04 口述）。

**它不是第六种原语**：选项步 + 段机的一种**约定**，不新 ``QueryKind`` / 帧型 / 派发点。
``shapes.md`` 的封闭集一行都不用加。

用户口述（逐字，`.scratch/beishui-batch/spec.md` §1）：

    本次做出选择时，符合"背水"的前置要求时可以选择"背水"以选择所有选项……但是要先承担
    "背水"的后果……而且背水是和其它选项效果一起被压入事件帧的……选择后把要承担的代价和
    所有选项一并压入栈中，先代价，再选项1、选项2···

三条不变量（本模块逐条兑现）：

- **B1 选项面现算**：:func:`beishui_options` 只回答"拼不拼那一条"；前置不成立 ⇒ **不出现**
  （不是置灰）。用户 2026-12-04 追加：**所有选项都必须可执行**才给背水（少一项就不给）。
- **B2 先代价、后选项**：:func:`beishui_plan` 定稿的段序 = ``(代价?, 选项 1, 选项 2 …)``。
- **B3 先压栈、后执行**：段序在**任何一段开始执行之前**写进当前事件帧；段体是**技能模块里的
  模块级函数**（不是闭包、不回头解析技能实例）⇒ 技能失效 / 失去 / 阵亡都不改变段序。

**代价段与选项段必须落在同一个 effect pass**（本模块唯一一处"反直觉"的地方）：
`出牌阶段开始时` 这类帧外时机的帧**不压栈**（住 `_turn_data`），操作者若被自己的背水代价
打死，回合收尾会把那个帧清掉、**不会再有重入**（§3.3.1 的实证 = `phase_body._qinyin_effect`
的 docstring 是同一裁定）。故 :func:`run_beishui` 的执行序是：

    定稿段序 → 跑代价段（可压帧，记下它的 ``"stay"``）→ **同一 pass** 里跑完纯写入的选项段
    → 最后统一把代价段的 ``"stay"`` 上抛

代价帧在"上抛之后"才结算，故**可观测的结算序仍然是代价先落地**（代价帧结算期间没有任何
读者会去看选项段落的那些座位事实）；而"阵亡不吞效果"因此是真的。谋韩当（代价 = 此技能失效）
同一形状：代价先跑、选项段随后照跑，不重解析实例。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

__all__ = [
    "BEISHUI_COST",
    "BEISHUI_DONE",
    "BEISHUI_PLAN",
    "BEISHUI_SUFFIX",
    "beishui_id",
    "beishui_options",
    "beishui_plan",
    "run_beishui",
]

BEISHUI_SUFFIX = ":beishui"
"""选项 id 的后缀：**per-skill**（``yilie:beishui`` / ``zhenxi:beishui``）。

为什么不共用一个裸 ``beishui``：两将的**代价不同**（陈武董袭 = 失去 1 点体力，谋田豫 = 无
代价），而 AI 的选项估值表（``heuristic._OPTION_VALUES``）与 ``OPTION_LABELS`` 都按选项 id
建键——共用一个 id 会把两种截然不同的选择拟合成一个权重。文案相同（都是「背水」）。
"""

BEISHUI_PLAN = "beishui_plan"
"""帧私有：这一次背水**已经定稿**的段序（元组，只写一次）。"""

BEISHUI_DONE = "beishui_done"
"""帧私有：逐段完成位的前缀（``f"{BEISHUI_DONE}:{段名}"``）；**先落位、再执行**。"""

BEISHUI_COST = "beishui_cost"
"""段名：背水代价那一段（段序里的第 0 项；没有代价的将不出现这一段）。"""

Segment = Callable[[Any, Any], Any]
"""一个段：``(host, frame) -> Control``（``None`` = 跑完；``"stay"`` = 让出）。"""


def beishui_id(prefix: str) -> str:
    """这条技能的「背水」选项 id（``prefix`` = 技能的短 id 或全限定 id 前缀）。

    >>> beishui_id("yilie") == "yilie:beishui"
    """
    return f"{prefix}{BEISHUI_SUFFIX}"


def beishui_options(
    options: Sequence[str],
    *,
    beishui: str,
    precondition: bool = True,
    all_available: bool = True,
) -> tuple[str, ...]:
    """B1：闭集里**拼不拼**那一条「背水」（纯函数，调用方在选项可调用档里现算）。

    ``beishui`` = 本技能的背水选项 id（:func:`beishui_id`）。
    ``precondition`` = 牌面的背水前置（陈武董袭没有 ⇒ 恒 ``True``；谋田豫 = 体力值条件）。
    ``all_available`` = **所有选项此刻都执行得了**（用户 2026-12-04：「其中一项不可执行时，
    不能背水」）。

    不满足 ⇒ 原样返回（「背水」**不出现**，不是置灰）。
    """
    plain = tuple(options)
    if not precondition or not all_available or not plain:
        return plain
    return (*plain, beishui)


def beishui_plan(
    frame: Any,
    *,
    chosen: str,
    options: Sequence[str],
    has_cost: bool,
) -> tuple[str, ...]:
    """B3：把"这一次要跑哪几段"**定稿**写进帧，返回它（幂等：重入读同一份）。

    选「背水」⇒ ``(BEISHUI_COST?, *options)``；选普通项 ⇒ ``(chosen,)``（代价段不存在）。
    """
    plan = frame.data.get(BEISHUI_PLAN)
    if plan is not None:
        return tuple(plan)
    if chosen.endswith(BEISHUI_SUFFIX):
        plan = ((BEISHUI_COST,) if has_cost else ()) + tuple(options)
    else:
        plan = (chosen,)
    frame.data[BEISHUI_PLAN] = plan
    return plan


def run_beishui(
    host: Any,
    frame: Any,
    *,
    chosen: str,
    options: Sequence[str],
    cost: Segment | None,
    effects: Mapping[str, Segment],
) -> Any:
    """B2 + B3：按定稿的段序执行；返回 ``"stay"`` / ``None``。

    ``cost`` = 背水代价段（``None`` = 本将的背水没有代价）；``effects`` = 选项 id → 段。
    代价段先跑，它压出的子帧挂起**不立刻返回**（其余纯写入段在本 pass 跑完再统一上抛）。
    """
    plan = beishui_plan(frame, chosen=chosen, options=options, has_cost=cost is not None)
    pending: Any = None
    for name in plan:
        key = f"{BEISHUI_DONE}:{name}"
        if frame.data.get(key):
            continue
        if name == BEISHUI_COST:
            # 代价段：**先落位**（它压出的子帧一旦结算就不会重来），然后照常执行；它挂起
            # 不立刻返回——其余纯写入段在本 pass 跑完（B3 的"阵亡不吞效果"）。
            frame.data[key] = True
            result = None if cost is None else cost(host, frame)
            if result == "stay":
                pending = "stay"
            continue
        segment = effects.get(name)
        if segment is None:
            frame.data[key] = True
            continue
        # 选项段：**跑完才落位**。段体可以提问 / 搬牌并让出（``"stay"``）——那一次不能算
        # 完成，重入要回到这一段（段自己的帧私有完成位负责"不重做"已经做过的那半）。
        result = segment(host, frame)
        if result == "stay":
            return "stay"
        frame.data[key] = True
    return pending

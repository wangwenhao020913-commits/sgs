#!/usr/bin/env python3
"""相似技能反查：给定一条技能的"形状"，列出库里最像的几条（只读）。

新增技能时回答 **「有没有同形的现成技能可抄」**——比通读 `CATALOG` 快，也比凭印象可靠。
形状来自 :mod:`tools.dump_catalog` 的指纹（钩子时机 / 接缝 / 修饰点 / 步骤序列 / 预发动位）。

    # 一条已在库里的技能跟谁最像（写"界版参考标准版"这种场合最常用）
    .venv/bin/python tools/similar_skills.py --like hero.jie_sunshangxiang.jieyin

    # 还没写代码的技能：直接报形状
    .venv/bin/python tools/similar_skills.py --hook PHASE_DRAW
    .venv/bin/python tools/similar_skills.py --step option --step cards
    .venv/bin/python tools/similar_skills.py --flow seats,option,cards
    .venv/bin/python tools/similar_skills.py --modifier COUNT_LIMIT --hook DAMAGE_AFTER_TAKE

    # 复用判定（`skill-authoring.md` §3.4 的入口）：这条技能能不能直接复用某条现成的
    .venv/bin/python tools/similar_skills.py --reuse hero.zhouyu.yingzi                       # 报可复用面
    .venv/bin/python tools/similar_skills.py --reuse hero.zhouyu.yingzi --as hero.sunce.yingzi  # 逐项比

    # 多源（组合复用）：`--as` 的这条已在 `reuse.py:REUSE` 里登记了 `parts` 时，判定只对
    # 主体段跑，并逐段打出 source / 落点 / 借什么（`skill-authoring.md` §3.4「组合复用」）
    .venv/bin/python tools/similar_skills.py --reuse <主体源> --as <已登记的新 id>

打分是**可解释的加权和**（不是黑箱）：每一分都能在输出的 `+` 列表里看到来源。只读、确定性。

`--reuse` 的**视野边界**（写在这里是为了让人别把结论读大）：它比的是**声明面**——形状指纹、
锁定位、`requirement` / `step_requirements` / `option_descriptions` 三段文案。
**参数 / 授予表 / 条件闭包里的差异它看不见**（那些在工厂函数里），所以「复用」是**上限**：
真有参数差异就人工降为「小改」，并把差异写进票面。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dump_catalog import SkillShape, collect  # noqa: E402

from sgs.skills.reuse import (  # noqa: E402
    REUSE,
    REUSE_TIER,
    SAME_TEXT_TIER,
    TWEAK_TIER,
    Part,
)

NOT_REUSABLE = "不可复用"
"""判定结果里的第四档：形状不同构 ⇒ 快速通道关闭，回六问（`skill-authoring.md` §3.4）。"""

__all__ = ["ReuseVerdict", "Scored", "NOT_REUSABLE", "rank", "reuse_verdict", "main"]

# 权重：改了这些数就改了"像"的定义，故集中在一处并写清理由。
# 时机 / 接缝最贵（它们决定"什么时候被叫起来"，选错就要换原语）；
# 修饰点其次（连续型 vs 一次性）；步骤序列再次（交互形状）；其余是决胜的细枝末节。
WEIGHTS = {
    "hook": 6,
    "seam": 6,
    "modifier": 4,
    "step": 3,
    "flow_length": 2,
    "preactivated": 1,
    "locked": 1,
    "regtion": 1,
}
"""各特征的权重（``regtion`` 是"同上区 / 上轮"之外的杂项：放置类 / 改判类）。"""


@dataclass(frozen=True)
class Scored:
    """一条候选与它的得分来源（``why`` 逐项列出加了多少分）。"""

    shape: SkillShape
    score: int
    why: tuple[str, ...]


def _target(args: argparse.Namespace, shapes: tuple[SkillShape, ...]) -> SkillShape | None:
    """``--like`` 时取库里那条技能的形状（找不到就退出 2）。"""
    if not args.like:
        return None
    for shape in shapes:
        if shape.skill_id == args.like:
            return shape
    raise SystemExit(f"没有这条技能：{args.like}")


def rank(
    shapes: tuple[SkillShape, ...],
    *,
    like: str | None = None,
    hooks: tuple[str, ...] = (),
    seams: tuple[str, ...] = (),
    modifiers: tuple[str, ...] = (),
    steps: tuple[str, ...] = (),
    flow: tuple[str, ...] = (),
    preactivated: bool | None = None,
    locked: bool | None = None,
    limit: int = 5,
) -> tuple[Scored, ...]:
    """按形状相似度排序；``like`` 给定的那条技能自身不计入结果。"""
    base = None
    if like is not None:
        base = next((s for s in shapes if s.skill_id == like), None)
        if base is None:
            raise ValueError(f"没有这条技能：{like}")
        hooks = hooks or tuple(timing for timing, _ in base.hooks)
        seams = seams or base.seams
        modifiers = modifiers or base.modifiers
        steps = steps or tuple(step.split("(")[0] for step in base.steps)
        flow = flow or tuple(base.steps)
        preactivated = base.preactivated if preactivated is None else preactivated
        locked = base.locked if locked is None else locked

    wanted_steps = {step.split("(")[0] for step in steps}
    scored: list[Scored] = []
    for shape in shapes:
        if base is not None and shape.skill_id == base.skill_id:
            continue
        score = 0
        why: list[str] = []
        for timing in hooks:
            if timing in {name for name, _ in shape.hooks}:
                score += WEIGHTS["hook"]
                why.append(f"时机 {timing}")
        for seam in seams:
            if seam in shape.seams:
                score += WEIGHTS["seam"]
                why.append(f"接缝 {seam}")
        for point in modifiers:
            if point in shape.modifiers:
                score += WEIGHTS["modifier"]
                why.append(f"修饰点 {point}")
        for step in sorted(wanted_steps & {s.split("(")[0] for s in shape.steps}):
            score += WEIGHTS["step"]
            why.append(f"步骤 {step}")
        if flow:
            shape_flow = tuple(step.split("(")[0] for step in shape.steps)
            if shape_flow == tuple(step.split("(")[0] for step in flow):
                score += WEIGHTS["flow_length"]
                why.append("步骤序列相同")
        if preactivated is not None and shape.preactivated == preactivated:
            score += WEIGHTS["preactivated"]
            why.append("预发动位相同" if preactivated else "都不预发动")
        if locked is not None and shape.locked == locked:
            score += WEIGHTS["locked"]
            why.append("锁定位相同" if locked else "都非锁定")
        if shape.rejudge or shape.places_on_hero_card:
            other = base.rejudge if base else False
            if shape.rejudge and other:
                score += WEIGHTS["regtion"]
                why.append("都是改判类")
        if score <= 0:
            continue
        scored.append(Scored(shape=shape, score=score, why=tuple(why)))
    scored.sort(key=lambda item: (-item.score, item.shape.skill_id))
    return tuple(scored[:limit])


@dataclass(frozen=True)
class ReuseVerdict:
    """`--reuse --as` 的判定结果：档位 + 看得见的差异 + 形状指纹。"""

    source: str
    fresh: str
    tier: str
    shape: str
    differences: tuple[str, ...]

    @property
    def reusable(self) -> bool:
        """形状同构就算可复用（「复用」是上限，参数面要靠人工降档）。"""
        return self.tier != NOT_REUSABLE


def reuse_verdict(source_id: str, fresh_id: str) -> ReuseVerdict:
    """判 ``fresh_id`` 能不能算 ``source_id`` 的复用，并给出档位与差异清单。

    判据只在**声明面**（形状指纹 + 锁定位 + 三段文案）。参数 / 授予表 / 条件闭包里的差异
    它在结构上看不见——所以「复用」是**上限**，不是"一定只改了文案"。
    """
    from sgs.skills import CATALOG

    for skill_id in (source_id, fresh_id):
        if skill_id not in CATALOG:
            raise SystemExit(f"没有这条技能：{skill_id}")
    shapes = {shape.skill_id: shape for shape in collect(include_equipment=False)}
    base_shape, fresh_shape = shapes.get(source_id), shapes.get(fresh_id)
    if base_shape is None or fresh_shape is None:
        raise SystemExit("这条技能没有形状指纹（装备技能请走 --like）")
    base, fresh = CATALOG[source_id], CATALOG[fresh_id]
    shape = fresh_shape.fingerprint()
    if base_shape.fingerprint() != shape:
        return ReuseVerdict(
            source_id,
            fresh_id,
            NOT_REUSABLE,
            shape,
            (f"形状不同构：{base_shape.fingerprint()} ≠ {shape}",),
        )
    differences: list[str] = []
    if base.locked != fresh.locked:
        differences.append(f"锁定位 {base.locked} → {fresh.locked}")
    if base.requirement != fresh.requirement:
        differences.append("requirement 文案不同")
    if base.step_requirements != fresh.step_requirements:
        differences.append("step_requirements 不同")
    if base.option_descriptions != fresh.option_descriptions:
        differences.append("option_descriptions 不同")
    if not differences:
        tier = SAME_TEXT_TIER
    elif base.locked != fresh.locked:
        tier = TWEAK_TIER
    else:
        tier = REUSE_TIER
    return ReuseVerdict(source_id, fresh_id, tier, shape, tuple(differences))


def _registered_parts(fresh_id: str) -> tuple[Part, ...]:
    """登记表里这条新技能的全部段（主体段在首；空 = 单源 / 未登记）。"""
    entry = REUSE.get(fresh_id)
    return entry.parts if entry is not None else ()


def _run_reuse(source_id: str, fresh_id: str | None) -> int:
    """`--reuse` 的两种用法：只给源 ⇒ 报"可复用面"；给了 `--as` ⇒ 逐项判档。"""
    if fresh_id is None:
        shapes = {shape.skill_id: shape for shape in collect(include_equipment=False)}
        shape = shapes.get(source_id)
        if shape is None:
            raise SystemExit(f"没有这条技能（或它没有形状指纹）：{source_id}")
        print(f"可复用面：{source_id}")
        print(f"  形状：{shape.fingerprint()}")
        print("  下一步：写好新声明后跑 --reuse <源 id> --as <新 id> 逐项判档")
        return 0

    parts = _registered_parts(fresh_id)
    judged = parts[0].source if parts else source_id
    verdict = reuse_verdict(judged, fresh_id)
    print(f"复用判定：{verdict.fresh} ← {verdict.source}")
    if parts and source_id != judged:
        print(f"  （登记的多源主体段是 {judged}；`--reuse` 给的是 {source_id}，判定按主体段跑）")
    print(f"  档位：{verdict.tier}")
    print(f"  形状：{verdict.shape}" + ("（同构）" if verdict.reusable else ""))
    if verdict.differences:
        print("  差异：")
        for line in verdict.differences:
            print(f"    - {line}")
    else:
        print("  差异：无（声明面逐字相同）")
    if parts:
        print(f"  多源：{len(parts)} 段（主体 1 + 机制 {len(parts) - 1}）")
        for index, part in enumerate(parts):
            print(f"    {'主体' if index == 0 else f'机制 {index}'}：{part.source}")
            print(f"      落点：{part.anchor}")
            if part.note:
                print(f"      借什么：{part.note}")
    if not verdict.reusable:
        if not parts:
            print("  → 快速通道关闭：回 skill-authoring.md §2 六问")
            return 3
        # 多源：机制段可能带新钩子 / 新步骤，主体段与它不同构是允许的（§3.4「组合复用」）。
        print("  主体段判「不可复用」不关闭快速通道：多源不对形状同构负责（机制段可能带新钩子 / 新步骤）")
    print("  视野：参数 / 授予表 / 条件闭包**看不见**；有差异 ⇒ 人工降为「小改」并把差异写进 note")
    if parts:
        print("  机制段不做形状判定（skill-authoring.md §3.4「组合复用」）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="相似技能反查（只读）：按形状给库里最像的几条排序；`--reuse` 判能不能复用。",
    )
    parser.add_argument("--like", help="以库里这条技能为参照（如 hero.jie_sunshangxiang.jieyin）")
    parser.add_argument("--reuse", help="复用判定：这条现成技能能不能直接复用（`skill-authoring.md` §3.4）")
    parser.add_argument("--as", dest="fresh", help="与新写的这条技能逐项比（配合 --reuse）")
    parser.add_argument("--hook", action="append", default=[], help="时机名（可重复）")
    parser.add_argument("--seam", action="append", default=[], help="接缝名（可重复）")
    parser.add_argument("--modifier", action="append", default=[], help="修饰点名（可重复）")
    parser.add_argument(
        "--step", action="append", default=[], help="步骤短名（cards / seats / option / provide / arrange）"
    )
    parser.add_argument("--flow", help="完整步骤序列，逗号分隔（如 seats,option,cards）")
    parser.add_argument("--preactivated", action="store_true", help="只看预发动的同类")
    parser.add_argument("--locked", action="store_true", help="只看锁定技的同类")
    parser.add_argument("--limit", type=int, default=5, help="最多输出几条（缺省 5）")
    args = parser.parse_args(argv)

    if args.reuse:
        return _run_reuse(args.reuse, args.fresh)

    shapes = collect(include_equipment=False)
    if not args.like and not (args.hook or args.seam or args.modifier or args.step or args.flow):
        parser.error("至少给一个形状来源：--like / --reuse，或 --hook / --seam / --modifier / --step / --flow")

    scored = rank(
        shapes,
        like=args.like,
        hooks=tuple(args.hook),
        seams=tuple(args.seam),
        modifiers=tuple(args.modifier),
        steps=tuple(args.step),
        flow=tuple(args.flow.split(",")) if args.flow else (),
        preactivated=args.preactivated or None,
        locked=args.locked or None,
        limit=args.limit,
    )
    if not scored:
        print("没有形状相近的现成技能——很可能是架构缺口（见 shapes.md 的「新机制三档判定」）")
        return 0
    for item in scored:
        print(f"{item.score:3d}  {item.shape.skill_id:34s} {' + '.join(item.why)}")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())

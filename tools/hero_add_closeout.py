#!/usr/bin/env python3
"""加将收口：把「只有加武将 / 改技能才会变」的站点**一次跑完**，并说清每处红该改哪里。

为什么要有它：孙策那批 4 处「加将才炸」的站点是在门禁里**逐个**暴露的，于是同一轮门禁跑了
6 次（≈31 min 纯等待）。这些站点有一个共同性质——**它们不是行为回归，是"复述派生量的
字面量"**。把它们的检查合成一条命令，4 轮等待就变 1 轮。

    .venv/bin/python tools/hero_add_closeout.py --report   # 只看映射表（不跑任何东西）
    .venv/bin/python tools/hero_add_closeout.py --check    # 跑快站点（默认）
    .venv/bin/python tools/hero_add_closeout.py --check --all   # 连 AI 摘要两条慢探针一起跑
    .venv/bin/python tools/hero_add_closeout.py --write    # 先让 pool_census 改机械站点，再复核
    .venv/bin/python tools/hero_add_closeout.py --record-parity          # 只算：PARITY 条数+摘要的旧→新
    .venv/bin/python tools/hero_add_closeout.py --record-parity --apply  # 写回 tests/test_heuristic_ai.py
    .venv/bin/python tools/hero_add_closeout.py --next-seed 142          # 换种不换判据：从 142 起重扫

**重录类读数读的是测试自己的实现**（2026-12-12 复盘 P6）：`--record-parity` 调
`tests/test_heuristic_ai.record_parity_batch` / `parity_constants`，`--next-seed` 调
`tests/test_all_ai_games.closeout_seed_criterion`。此前每次加将都要手写一份探针（sp2-zhugeke
那轮写了 `probe_parity.py` + `probe_seed.py`，还踩了 import 名的坑），而探针与用例各算一遍
同一个摘要 = 两处真源。工具只做「算完把旧值→新值打出来 / 按需写回」，判据仍住在测试里。

**它不碰的东西**（各自有主，写在这里是为了防止"顺手自动化"）：

- **四张人签登记表**（`SHAPE_COUNTS` / `SKILL_SHAPE` / `SKILL_FILES` / `STEP_LANGUAGE_SHAPES`）：
  `pool_census.py --write` 的纪律就是永不落盘，本工具只把它的「旧值 → 新值」转述出来；
- **固定种子**：不重钉。用户 2026-12-16 裁定 Q1 / Q2——随机配将面本身是 bug 探测器，
  钉死等于钉掉覆盖；红了的种子只**报**出来，改不改由人按同一判据重扫；
- **金录像**：一条不动；
- `src/sgs/data/files/skill-values.json`：出厂价值表按批次由用户统一补。
"""

from __future__ import annotations

import argparse
import importlib
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
"""仓根。"""

PYTEST = ROOT / ".venv" / "bin" / "pytest"
"""门禁只认项目虚拟环境里的 pytest（与 `tests/run_all.sh` 同一条纪律）。"""

COUNT_DECL = re.compile(r"^PARITY_CANDIDATES = \d+$", re.MULTILINE)
"""`tests/test_heuristic_ai.py` 里候选条数那一行：重录只准改它本身。"""

DIGEST_DECL = re.compile(r'^PARITY_DIGEST = "[0-9a-f]{64}"$', re.MULTILINE)
"""摘要那一行。形状对不上 ⇒ fail-closed（说明常量被人换了写法，别硬写）。"""


@dataclass(frozen=True)
class Site:
    """一处「加将才炸」的站点。"""

    key: str
    label: str
    kind: str
    """``pytest`` / ``tool`` / ``manual``。"""

    target: tuple[str, ...]
    """``pytest`` = 测试路径（可带 ``::用例名``）；``tool`` = 脚本 + 参数；``manual`` = 人改的文件。"""

    fix: str
    """红了该改哪里的**人话**说明（`--report` 原样打印）。"""

    slow: bool = False
    """慢站点（AI 摘要 / 打分批）：``--check`` 缺省跳过，``--all`` 才跑。"""


SITES: tuple[Site, ...] = (
    Site(
        key="pool-census",
        label="将池计数（派生量站点）",
        kind="tool",
        target=("tools/pool_census.py", "--check"),
        fix="`--write` 能机械改站点数字；四张人签表照它打印的「旧值 → 新值」人工改",
    ),
    Site(
        key="hero-catalog",
        label="四张人签登记表 + 技能 / 形态计数",
        kind="pytest",
        target=("tests/test_hero_catalog.py",),
        fix="改 `SHAPE_COUNTS` / `SKILL_SHAPE` / `SKILL_FILES` / `STEP_LANGUAGE_SHAPES` 与"
        " `test_hero_catalog.py` 里的总计数（人签，不许脚本写）",
    ),
    Site(
        key="heroes-validation",
        label="武将数据校验（版本 / 真名 / 界版清单）",
        kind="pytest",
        target=("tests/data/test_heroes_validation.py",),
        fix="改 `tests/data/test_heroes_validation.py` 的版本数与界版清单",
    ),
    Site(
        key="hero-skills",
        label="主公技派生集合",
        kind="pytest",
        target=("tests/test_hero_skills.py",),
        fix="新主公技要进 `tests/test_hero_skills.py` 的主公技清单（漏了这条派生集合是空集之外的多余项）",
    ),
    Site(
        key="static-frozen",
        label="手工冻结清单（主公技 / 减上限调用点）",
        kind="pytest",
        target=("tests/test_identity.py", "tests/test_maxlife_decrease.py"),
        fix="按提示补清单行；这两条在 `static` 票档，任何 `src/sgs/**` / `tests/**` 改动都会跑",
    ),
    Site(
        key="card-family-sites",
        label="牌族站点登记（全树审计：该拦 / 不该拦）",
        kind="pytest",
        target=("tests/test_card_family_sites.py",),
        fix="新判族站点（`\"slash\"` 这类牌名字面量 / 判族函数）要在 `tests/test_card_family_sites.py`"
        " 登记「该拦 / 不该拦」并写计数；它是 static 档的全树审计，不登记就红"
        "（sp12 复盘项 4：这条本来就在门禁里，只是收口工具没接线，白付一次被拒提交）",
    ),
    Site(
        key="web-script",
        label="剧本面技能目录条数",
        kind="pytest",
        target=("tests/test_web_script.py",),
        fix="`pool_census` 不覆盖这三处之一：改 `tests/test_web_script.py` 的目录条数",
    ),
    Site(
        key="web-skill-catalog",
        label="网页技能目录两处计数（278 / 282）",
        kind="pytest",
        target=("tests/test_web_skill_catalog.py",),
        fix="`pool_census` 不覆盖的三处之一：改 `tests/test_web_skill_catalog.py` 的两个计数",
    ),
    # ---- 2026-12-13 复盘（mo-caozhi 票 01）：门禁**逐个**抓到的另外七处登记站 ----
    # 那一轮 `--check` 是绿的，但提交被拒了 5 次——上面这 15 条一条都没覆盖到它们。
    # 共同形状与别的站点一样：**不是行为回归，是"复述派生量"的登记**（加包 / 加 delta /
    # 加询问字段 / 加选项 / 加流水线步骤 / 加势力 / 引擎侧字面量）。
    Site(
        key="pack-order",
        label="扩展包装载序（新包只能追加在末位）",
        kind="pytest",
        target=("tests/test_pool_census.py::test_the_pack_load_order_is_append_only",),
        fix="把新包追加到 `tests/test_pool_census.py:EXPECTED_PACK_ORDER` 的**末位**"
        "（插队会让固定种子配将结果与金录像一起漂）",
    ),
    Site(
        key="step-visibility",
        label="流水线步骤的可见性登记（新步骤必须登记 PUBLIC / HIDDEN / CLAIM）",
        kind="pytest",
        target=("tests/test_visibility_table.py",),
        fix="在 `src/sgs/skills/visibility.py:STEP_VISIBILITY` 补一行（键 = 技能 id、"
        "值 = 步骤名 → 三值闭集）。只登记 `SkillFlow` 叶子步骤；手写段机的答案不在表里",
    ),
    Site(
        key="ai-read-points",
        label="AI 读点表（新询问字段必须登记「读 / 不读」）",
        kind="pytest",
        target=("tests/test_ai_adaptation.py",),
        fix="新询问字段在 `src/sgs/agents/heuristic.py:_AI_READ_POINTS` 与"
        " `tests/test_ai_adaptation.py` 的两张表里同步登记（读 / 不读都要一句理由）",
    ),
    Site(
        key="ai-option-values",
        label="技能选项 id 的分值表（不登记 = 0 分 = 与放弃打平）",
        kind="pytest",
        target=("tests/test_hero_ai_option_values.py",),
        fix="新选项 id 在 `src/sgs/agents/heuristic.py:_OPTION_VALUES` 补一行"
        "（值 + 「AI 更愿意选哪一项」的理由）",
    ),
    Site(
        key="public-surface",
        label="引擎级事实类别（新 delta / MoveReason 必须登记）",
        kind="pytest",
        target=("tests/test_public_surface.py::test_the_engine_level_registry_names_every_delta_and_move_class",),
        fix="新 delta 类型进 `src/sgs/state/models.py:ENGINE_LEVEL_FACT_CLASSES`（有角色主体的"
        "还要进 `_DELTA_SUBJECT_FIELD`；公开面另见 `state/projection._DELTA_PAYLOAD_RULES`）",
    ),
    Site(
        key="source-discipline",
        label="engine/ 不许出现具体技能 id / 装备名、不许深导入 skills 子模块",
        kind="pytest",
        target=(
            "tests/test_source_discipline.py::test_engine_contains_no_concrete_skill_id_or_equipment_name",
            "tests/test_source_discipline.py::test_engine_does_not_import_concrete_skill_modules",
        ),
        fix="把 `hero.*` / `equip.*` 常量挪到 `skills/`，引擎从 `sgs.skills` **包入口**取"
        "（纯语音 / 展示类 id 同样）；引擎不认识具体技能",
    ),
    Site(
        key="kingdom-count",
        label="势力闭集派生量（`len(Kingdom)` 的结构上界）",
        kind="pytest",
        target=(
            "tests/test_hero_jie_qun.py::test_chuli_still_asks_one_discard_per_target_after_the_seat_step",
        ),
        fix="新势力落地后，按 `len(Kingdom)` 派生的结构上界跟着变（除疠的座位多选上限）；"
        "改**测试里的期望**，不改代码里的结构",
    ),
    Site(
        key="ui-smoke",
        label="UI 冒烟里的格数 / 名单",
        kind="manual",
        target=("tests/support/ui_smoke.mjs",),
        fix="`pool_census` 不覆盖的三处之一：改 `ui_smoke.mjs` 的 `heroCatalog` /"
        " `catalogVersions` / `skill-values` 格数；跑它要 node，不在本工具的自动面里",
    ),
    Site(
        key="agent-skills",
        label="票面字段校验（Status / Touches / Human / Answer）",
        kind="manual",
        target=("tests/test_agent_skills.sh",),
        fix="`.scratch/*/issues/*.md` 的字段要合法：`Touches:` **一行一条字面路径**"
        "（`{a,b}` / `*` 不是路径）、新增文件写 `path (new)`、`resolved` 票不许停在"
        "`Human: 待`。收口时点名你改的票即可："
        "`bash tests/test_agent_skills.sh --only .scratch/<effort>/issues/*.md`（全量 ≈56 s，"
        "点名 ≈亚秒）",
    ),
    Site(
        key="web-seeds",
        label="网页固定种子",
        kind="pytest",
        target=("tests/test_web.py",),
        fix="固定种子**不钉阵容**（裁定 Q2）：按同一判据从 1 起重扫、只换失效的那颗，并把命中写回注释",
    ),
    Site(
        key="script-seeds",
        label="剧本可胜种子",
        kind="pytest",
        target=("tests/test_script_content.py",),
        fix="按「只换失效的那一颗」换 `WIN_SEEDS`（判据逐字不动）",
    ),
    Site(
        key="ai-parity",
        label="AI 打分批（候选数 + 摘要）",
        kind="pytest",
        target=(
            "tests/test_ai_parity.py::test_the_score_refactor_keeps_every_candidate_score_float_for_float",
        ),
        fix="**名录改动不再动这颗常量**（8 局钉死 `PARITY_HEROES`、逐行去掉记录坐标）⇒ 剩下的"
        "触发只有「打分器真的变了」或「这五名将的行为变了」。读数用 `--record-parity`（算）/"
        "`--record-parity --apply`（写回），并在常量上方写清「行为改动，不是打分重构」；"
        "别另写探针。**录完不许再动 `src/`**：读数取自当前源码，之后再改一次就作废。"
        "断言入口在 `tests/test_ai_parity.py`（engine 票档，≈8 s）⇒ 碰 `src/**` 的提交当场红",
        slow=True,
    ),
    Site(
        key="m6-seeds",
        label="M6 收口种子的发将面（标准版在场 + ≥2 版本 + 8 真名互异）",
        kind="pytest",
        target=("tests/test_all_ai_games.py::test_the_m6_closeout_seeds_deal_a_mixed_pool",),
        fix="池一改，旧种子可能发不出标准版 ⇒ **换种不换判据**：用 `--next-seed <失效种子>` "
        "重扫 32 种子验收批，把命中的那颗写回 `M6_CLOSEOUT_SEEDS` 并在上方注释记依据（人签）",
    ),
    Site(
        key="ai-frame",
        label="AI 特征层摘要（FRAME_DIGEST）",
        kind="pytest",
        target=("tests/test_ai_features.py::test_the_frame_digest_is_pinned",),
        fix="重录 `FRAME_DIGEST`，并复核 `violations` / `linear_breaks` / `position_instability` 全零",
        slow=True,
    ),
)
"""站点的**唯一真源**：`--report` 按它打印映射，`--check` 按它挑命令。"""

SITES_BY_KEY = {site.key: site for site in SITES}
"""按 key 查站点（测试与 `--site` 用）。"""


def _run(command: list[str]) -> tuple[int, str]:
    """跑一条命令，返回（退出码, 输出）。**只读**：不带 `--write` 时本工具不写任何文件。"""
    completed = subprocess.run(  # noqa: S603 - 命令由本文件内的常量拼出，不接受外部输入
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def _command_for(site: Site) -> list[str]:
    """把一个站点翻成一条可执行的命令。"""
    if site.kind == "tool":
        return [str(PYTEST.parent / "python"), site.target[0], *site.target[1:]]
    return [str(PYTEST), "-q", "--no-header", "-p", "no:cacheprovider", *site.target]


def failures(site: Site, output: str) -> list[str]:
    """从 pytest / 工具输出里摘出"红在哪一行"（`FAILED …` 与第一个 AssertionError 句）。"""
    picked: list[str] = []
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("FAILED ") or stripped.startswith("ERROR "):
            picked.append(stripped)
        elif stripped.startswith("E   ") and not picked:
            picked.append(stripped[4:].strip())
        elif stripped.startswith("--- ") and "对账不一致" in stripped:
            picked.append(stripped)
    return picked


def report_lines() -> list[str]:
    """`--report` 的正文：站点 → 红了改哪里。不碰任何文件、不跑任何命令。"""
    lines = ["站点映射（红了改哪里）：", ""]
    for site in SITES:
        slow = "（慢）" if site.slow else ""
        lines.append(f"- {site.key}{slow}：{site.label}")
        lines.append(f"    → {site.fix}")
    return lines


def plan(include_slow: bool) -> list[tuple[Site, str]]:
    """本工具打算对每个站点做什么：``run`` / ``skip-slow`` / ``manual``。

    纯函数，不碰文件也不跑命令——`--check` 照它执行，测试也照它钉"慢站点必须缺省跳过"。
    """
    actions: list[tuple[Site, str]] = []
    for site in SITES:
        if site.kind == "manual":
            actions.append((site, "manual"))
        elif site.slow and not include_slow:
            actions.append((site, "skip-slow"))
        else:
            actions.append((site, "run"))
    return actions


def check(include_slow: bool) -> int:
    """跑站点并打印报告；任一红 ⇒ 返回 1。"""
    if not PYTEST.exists():
        print(f"FAIL  找不到 {PYTEST}——先跑 bash tools/setup-dev.sh")
        return 1
    red = 0
    for site, action in plan(include_slow):
        if action == "manual":
            print(f"SKIP  {site.key}（{site.label}）：{site.fix}")
            continue
        if action == "skip-slow":
            print(f"SKIP  {site.key}（{site.label}）：慢站点，加 --all 才跑。{site.fix}")
            continue
        command = _command_for(site)
        code, output = _run(command)
        if code == 0:
            print(f"PASS  {site.key}（{site.label}）")
            continue
        red += 1
        print(f"FAIL  {site.key}（{site.label}）")
        for line in failures(site, output)[:4]:
            print(f"      {line}")
        print(f"      → {site.fix}")
    if red:
        print(f"\n共 {red} 处红。**别直接提交**：先把上面每一处改掉，再跑一次 --check。")
        return 1
    print("\n全绿。")
    return 0


def write() -> int:
    """先让 `pool_census --write` 改机械站点，再把"仍需人工改"的部分原样转述出来。"""
    python = PYTEST.parent / "python"
    print("=== pool_census --write ===")
    code, output = _run([str(python), "tools/pool_census.py", "--write"])
    print(output.rstrip() or f"（退出码 {code}）")
    print()
    print("=== 收口清单（人改）===")
    for site in SITES:
        if site.kind in ("manual",) or site.key in ("hero-catalog", "ai-parity", "ai-frame"):
            print(f"- {site.key}：{site.fix}")
    print()
    return check(include_slow=False)


def tests_module(name: str):
    """导入 `tests/` 下的测试模块（`src/` + `tests/` 上 ``sys.path``，与 pytest 同一条口径）。"""
    for extra in (ROOT / "src", ROOT / "tests"):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))
    return importlib.import_module(name)


def parity_record_text(
    *, old: tuple[int, str], new: tuple[int, str], violations: list[str]
) -> list[str]:
    """`--record-parity` 的正文：旧值 → 新值 + 分项自洽违例。纯函数（测试照它钉格式）。"""
    old_count, old_digest = old
    new_count, new_digest = new
    lines = ["AI 打分批（PARITY）读数："]
    if (old_count, old_digest) == (new_count, new_digest):
        lines.append(f"  与冻结值一致：{new_count} 条 / {new_digest}")
    else:
        lines.append(f"  候选条数 {old_count} → {new_count}")
        lines.append(f"  摘要     {old_digest[:8]}… → {new_digest[:8]}…")
    lines.append(f"  分项自洽违例 {len(violations)}")
    for violation in violations[:5]:
        lines.append(f"    - {violation}")
    return lines


def apply_parity_record(path: Path, *, count: int, digest: str) -> list[str]:
    """把新读数写回测试文件的**两个常量**，返回改动行（其它字一字不动；形状不符即退出）。"""
    text = path.read_text(encoding="utf-8")
    wanted = (
        (COUNT_DECL, f"PARITY_CANDIDATES = {count}"),
        (DIGEST_DECL, f'PARITY_DIGEST = "{digest}"'),
    )
    changed: list[str] = []
    for pattern, new_line in wanted:
        found = pattern.findall(text)
        if len(found) != 1:
            raise SystemExit(
                f"FAIL  {path.name} 里 `{pattern.pattern}` 命中 {len(found)} 次（期望 1）"
                "——常量换过写法，人工核对后再重录"
            )
        if found[0] == new_line:
            continue
        text = pattern.sub(new_line, text, count=1)
        changed.append(f"{found[0]}  →  {new_line}")
    if changed:
        path.write_text(text, encoding="utf-8")
    return changed


def record_parity(*, apply: bool) -> int:
    """算一遍 AI 打分批并打印旧 → 新；`--apply` 才写回。违例不为 0 时**绝不写**。"""
    module = tests_module("test_heuristic_ai")
    path = ROOT / "tests" / "test_heuristic_ai.py"
    print("跑 8 个固定种子的打分批（实测 ≈7 s，前台可以直接跑）……", flush=True)
    lines, violations = module.record_parity_batch()
    count, digest = module.parity_constants(lines)
    old = (module.PARITY_CANDIDATES, module.PARITY_DIGEST)
    print("\n".join(parity_record_text(old=old, new=(count, digest), violations=violations)))
    if violations:
        print(
            "\n违例不是 0 ⇒ **不许重录**：这是打分器自己的回归（Score 累加次序 / 分项丢失），"
            "不是名录改动。"
        )
        return 1
    if (count, digest) == old:
        return 0
    if not apply:
        print(
            "\n（只算不写）确认这是**名录改动**（不是打分重构）后加 `--apply` 写回；"
            "写回后仍要自己补常量上方那段注释与账本行。"
        )
        return 0
    for line in apply_parity_record(path, count=count, digest=digest):
        print(f"  写回  {line}")
    print(
        f"\n已写回 {path.relative_to(ROOT)}。接着跑 `--check --all` 复核，"
        "并把「名录改动，不是打分重构」写进常量上方的注释。"
    )
    return 0


def seed_scan(from_seed: int) -> int:
    """「**换种不换判据**」：从 `from_seed` 起重扫验收批，打印每颗的发将面与判定。

    判据住在 `tests/test_all_ai_games.closeout_seed_criterion`（本工具不抄一份）；
    只读，不写任何文件——写回种子是人签的事。
    """
    module = tests_module("test_all_ai_games")
    from support import ACCEPTANCE_SEEDS

    pinned = set(module.M6_CLOSEOUT_SEEDS)
    candidates = [seed for seed in ACCEPTANCE_SEEDS if seed >= from_seed]
    print(
        f"从 {from_seed} 起重扫 {len(candidates)} 颗验收种子"
        "（判据 = 标准版在场 + ≥2 版本 + 8 真名互异 + 都在启用池）：",
        flush=True,
    )
    hit: int | None = None
    for seed in candidates:
        ok, why = module.closeout_seed_criterion(seed)
        occupied = seed in pinned
        if occupied:
            mark = "已占用"
        elif ok and hit is None:
            mark = "**首个命中**"
        elif ok:
            mark = "可换"
        else:
            mark = ""
        print(f"  {seed:>4}  {'OK  ' if ok else '不合格'}  {mark:<10} {why}")
        if ok and not occupied and hit is None:
            hit = seed
    print()
    if hit is None:
        print(f"从 {from_seed} 起没有既合格又未占用的种子：换判据要用户裁定，不要自己放宽。")
        return 1
    print(
        f"首个命中：**{hit}**。写回 `M6_CLOSEOUT_SEEDS` 里失效的那一颗，"
        "并在上方注释记发将面与依据（换种不换判据，用户签认）。"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="加将收口：一次跑完「只有加将才炸」的站点，并说清每处红该改哪里。",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--report", action="store_true", help="只打印站点映射（不跑任何命令）")
    group.add_argument("--check", action="store_true", help="跑快站点并报告（任一红 ⇒ 退出 1）")
    group.add_argument("--write", action="store_true", help="先跑 pool_census --write，再 --check")
    group.add_argument(
        "--record-parity", action="store_true", help="算 AI 打分批读数并打印旧 → 新（实测 ≈7 s）"
    )
    group.add_argument(
        "--next-seed", type=int, metavar="N", help="换种不换判据：从 N 起重扫验收批（只读）"
    )
    parser.add_argument("--all", action="store_true", help="--check / --write 时连慢站点（AI 摘要）一起跑")
    parser.add_argument(
        "--apply", action="store_true", help="--record-parity 时把新读数写回 tests/test_heuristic_ai.py"
    )
    args = parser.parse_args(argv)
    if args.apply and not args.record_parity:
        parser.error("--apply 只跟 --record-parity 配（其余模式不写任何文件）")

    if args.report:
        print("\n".join(report_lines()))
        return 0
    if args.record_parity:
        return record_parity(apply=args.apply)
    if args.next_seed is not None:
        return seed_scan(args.next_seed)
    if args.write:
        return write()
    return check(include_slow=args.all)


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())

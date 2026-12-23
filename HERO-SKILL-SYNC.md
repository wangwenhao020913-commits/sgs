# hero-skill sync pack

来源：SGS `master` @ `320ec8f5`（2026-12-23 打包）。

本次重切：`73f550a5` → `320ec8f5`（上一版 pack `76a6c198`）；刷新 1 个文件
（`开发文档/06-里程碑与风险.md`），无新增、无删除。重切后包 **53 个文件**（52 个来自 master + 本文件）。

这是**独立（orphan）分支** `hero-skill-sync` 的根。不要 `merge` / `rebase` 它；只 `fetch` 后按路径取文件。
`git fetch` 不会改工作树；**不要 `git pull`**，你那边已有的本地改动不会被这次同步碰到。

## A. 只装 DSH 的 hero-skill（不碰现有仓库）

```bash
git fetch origin hero-skill-sync
mkdir -p ~/hero-skill-sync
git archive origin/hero-skill-sync | tar -x -C ~/hero-skill-sync

mkdir -p "$HOME/.dsh/skills/hero-skill"
cp -r ~/hero-skill-sync/. "$HOME/.dsh/skills/hero-skill/"
cp ~/hero-skill-sync/skills/hero-skill/SKILL.md \
   "$HOME/.dsh/skills/hero-skill/SKILL.md"

# 新开 DSH 会话，工作区开在 SGS 仓，输入 /hero-skill
```

`~/hero-skill-sync` 把文档 / 工具也装进了 skill 的 base directory，所以 `SKILL.md` 里的
`docs/agents/skill-authoring.md` 与 `开发文档/06-里程碑与风险.md` 都能解析；工具仍需你现有仓库的
`src/` / `.venv` 才能运行。

## B. 把文件覆盖进现有 SGS 仓库（可选）

先确认这些路径在新机上有没有**未提交改动**：

```bash
cd /path/to/SGS
git fetch origin hero-skill-sync
git status --short -- <路径>
git diff --stat HEAD origin/hero-skill-sync -- <路径>
```

只有确认没有本地改动，才单独 checkout：

```bash
# 只取 skill 入口与文档（最安全）
git checkout origin/hero-skill-sync -- \
  skills/hero-skill \
  docs/agents

# 再按需取工具（确认这些文件没有本地改动）
git checkout origin/hero-skill-sync -- \
  tools/acceptance_seed.py tools/build-portraits.py tools/build-skill-voices.py \
  tools/check_goldens.sh tools/dump_catalog.py tools/dump_public_surface.py \
  tools/gate-staged.sh tools/hero_add_closeout.py tools/ledger_index.py \
  tools/pool_census.py tools/preflight.sh tools/serve-position.py \
  tools/setup-dev.sh tools/similar_skills.py tools/install-hooks.sh \
  tools/check_env.sh tools/ai_eval/compat.py tools/ai_eval/misses.py \
  tools/ai_eval/seeds.py tools/sgs_neural/seeds.py tools/sgs_web/display.py \
  tools/sgs_web/projection.py tools/sgs_train/fit.py
```

**不要** `git checkout origin/hero-skill-sync -- .`。特别是 `开发文档/06-里程碑与风险.md`、
`GLOSSARY.md`、`CODING_STANDARDS.md`、`AGENTS.md` 这类你那边可能已经改过的文件，先
`git diff`、备份或手工合并，不要让本次同步覆盖你已有的改动。若本地有未提交改动，先
`git stash push -u -m "before hero-skill sync"`（或 commit），再取。

## 本分支包含

- `skills/hero-skill/SKILL.md`
- `docs/agents/**`（`skill-authoring.md`、五份子文档、`exemplar.md`、`ai-adaptation.md`、
  `ai-versions.md`、`diy-heroes.md` 及其他引用到的 agent 文档）
- `开发文档/04-AI与交互设计.md`、`开发文档/06-里程碑与风险.md`
- `GLOSSARY.md`、`AGENTS.md`、`CODING_STANDARDS.md`、`LICENSE`、`NOTICE`
- `tools/` 里 skill authoring / 门禁 / AI 锚表引用到的工具（见上面的 checkout 列表；本次新增
  `tools/sgs_neural/seeds.py`）
- `src/sgs/agents/weights.py`
- `tests/test_skill_authoring_docs.py`
- 本文件

**不含**：引擎源码（`src/sgs/` 其余部分）、武将数据、金录像、素材盘、`.venv`、`.scratch/`。

## 本次更新要点

- 仅刷新 `开发文档/06-里程碑与风险.md` 至 §5.89：补 §5.88（势桓阶 / 两处共享层加法）与 §5.89（蒋钦【尚义】【俭衣】；含 `TURN_END` 强制段 `announce=True` 的墨字 + 语音实机报障补丁）。
- `skills/hero-skill/SKILL.md`、`docs/agents/**`、`tools/**`、`src/sgs/agents/weights.py`、`tests/test_skill_authoring_docs.py` 与 `73f550a5` 相同（无变化）。

## 文件清单（53）

```text
AGENTS.md
CODING_STANDARDS.md
GLOSSARY.md
HERO-SKILL-SYNC.md
LICENSE
NOTICE
docs/agents/acceptance-ai.md
docs/agents/acceptance-web.md
docs/agents/ai-adaptation.md
docs/agents/ai-qeval.md
docs/agents/ai-value.md
docs/agents/ai-versions.md
docs/agents/diy-heroes.md
docs/agents/domain.md
docs/agents/frontend-map.md
docs/agents/issue-tracker.md
docs/agents/manual-checks.md
docs/agents/skill-authoring.md
docs/agents/skill-authoring/batch-ticket.md
docs/agents/skill-authoring/edge-cases.md
docs/agents/skill-authoring/exemplar.md
docs/agents/skill-authoring/readings.md
docs/agents/skill-authoring/shapes-registry.md
docs/agents/skill-authoring/shapes.md
docs/agents/ui-port.md
skills/hero-skill/SKILL.md
src/sgs/agents/weights.py
tests/test_skill_authoring_docs.py
tools/acceptance_seed.py
tools/ai_eval/compat.py
tools/ai_eval/misses.py
tools/ai_eval/seeds.py
tools/build-portraits.py
tools/build-skill-voices.py
tools/check_env.sh
tools/check_goldens.sh
tools/dump_catalog.py
tools/dump_public_surface.py
tools/gate-staged.sh
tools/hero_add_closeout.py
tools/install-hooks.sh
tools/ledger_index.py
tools/pool_census.py
tools/preflight.sh
tools/serve-position.py
tools/setup-dev.sh
tools/sgs_neural/seeds.py
tools/sgs_train/fit.py
tools/sgs_web/display.py
tools/sgs_web/projection.py
tools/similar_skills.py
开发文档/04-AI与交互设计.md
开发文档/06-里程碑与风险.md
```

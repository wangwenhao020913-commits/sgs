# AGENTS.md

本文件是本仓**唯一的流程口径**（2026-12-02 用户裁定 R1–R6）。细则文档只做指向，不另立规矩；
两处冲突时以本文件为准。

## 流程（唯一口径）

1. **先签后做，分三类**
   - 武将技能 / 新功能 / 有 spec 的规格类 ⇒ 先把票面 `### 询问剧本`（或 spec 摘要）交用户，
     **签了才写第一行代码**。
   - **复用类武将**（`docs/agents/skill-authoring.md` §3.4）：**A 档（复用）/ C 档（同文对）
     不签**，复用表随交付；**B 档（小改）只签差异行**，不铺九段。档位由
     `.venv/bin/python tools/similar_skills.py --reuse` 判；说不可复用 ⇒ 回上一条。
   - 解票（修 bug、优化、重构、文档订正）⇒ **不签，直接做**，做完交人验收。
2. **先验收后提交**：改动做完 = 交一张**窗口卡**（URL / 要看的面 / 你要判什么）并**结束 turn**，
   由用户实机验收。**验收通过之前：不提交、不跑全量**（唯一的例外 = 注意事项 5 的 `wip:`
   中断保险：长票过半可以落，交付前 squash / amend）。验收不过 ⇒ 本窗口结束，改完再出新卡。
   **窗口单位**：复用类（A / C 档）**一批一窗**，其余武将**一将一窗**——前半句取代
   `skill-authoring.md` §3.1「不做多将一次验收」对复用票的限制。
3. **默认不自检**：开工不做全量自检（`dump_catalog` 指纹 / `smoke-web` / `precommit-screen` /
   文档体检），**用户点名才跑**；迭代期只跑被改动的单文件：`.venv/bin/pytest <file>`。
   **收口站点不算"自检"**：`pool_census --check` / `check_goldens` / `hero_add_closeout` 按
   第 8 条与「注意事项」6–7 跑——把它们读成"用户点名才跑"，门禁就会替你发现，一次 2.5 min。
4. **该停就停**：发现 bug、需要顺手优化、门禁变红、口径拿不准 ⇒ 立即停下报告，等用户回
   「继续 / 解决」。不许偷偷修完继续，不许换条路绕过去，不许把"顺手改的"混进本次交付。
5. **测试归测试，人看归人看**
   - **必须写测试**：引擎语义与规则结算、数据规模——金录像、不变量 fuzz、统计类、池计数、
     AI 适配登记。这些靠人眼看不出。
   - **必须人验收**：视觉 / 版式 / 动效 / 手感、武将设计、新功能体验。这类**不写观感断言**；
     机械锚只保留三条：**进入处理区 / 舞台卡更新 / 弃牌**。
6. **浏览器自动化只用于排障**：验收一律由人做。agent 不用 `browser_*` 走流程、不截图当证据；
   只有用户说「去看看」，或出现白屏 / 点不动这类硬故障时才用。
7. **UI 移植 / 转写 / 照抄**（= 把仓外 prototype 搬进正式版）：整段复制粘贴，只换数据接入。
   **不问实现细节**；只有两类冲突才问：① 原型 UI 表达不了引擎要展示的内容；② 冗余 UI 无处接入。
8. **提交门禁**（唯一的机械强制，分级在 `tools/gate-staged.sh`）

   | 改了什么 | 提交时跑 |
   |---|---|
   | `src/sgs/**`（引擎 / 数据 / 武将声明） | 票档 ≈2 min + **static 档**（手工冻结清单） |
   | `tools/sgs_web/*.py`（接入层） | web 票档 ≈74 s |
   | `tests/**`（测试文件本身） | **static 档**（覆盖自检：新文件必须登记票档） |
   | 纯前端 `tools/sgs_web/static/*`、文档、`.scratch/` | **跳过** |
   | 未登记的新顶层目录 | 全量档（fail-closed） |

   全量档 ≈12 min，**不再阻塞合并**（2026-12-07 用户裁定）：由用户按批次 / 夜间点名跑；日常提交只跑票档。出厂价值表（`src/sgs/data/files/skill-values.json`）同样**按批次由用户统一补**，加武将不强制进 PvE 奖励池（`tests/test_script_growth.py` 已按此放宽）。门禁红了一定不能提交。

   **加将 / 改技能**：`tools/hero_add_closeout.py` 一个入口、按阶段用（括号里是实测耗时）：

   | 什么时候 | 跑什么 |
   |---|---|
   | 动手前 | `--report`（只打站点映射，不跑命令；亚秒） |
   | 写测试之前 / 改完 | `--check`（快站点，≈86 s ⇒ **后台跑，别接 `tail`**：它边跑边打） |
   | 提交前 | `--check --all`（连两条 AI 摘要慢站点，≈2 min） |
   | 打分器 / 被钉五将的行为变了 | `--record-parity`（只算）/ `--record-parity --apply`（写回；≈7 s） |
   | 固定种子失效 | `--next-seed <失效种子>`（换种不换判据，≈5 s） |

   红了按它给的「改哪里」改。它不重钉种子、不碰四张人签表、不碰金录像。
   分数批（`tests/test_ai_parity.py`，≈8 s）**在 engine 票档里**，碰 `src/**` 的提交当场红；
   它还钉死了配将面、并把记录坐标从摘要里去掉，故**名录改动不再要求重录**。特征摘要
   （`FRAME_DIGEST`）仍只在全量档跑，那条仍靠 `--check --all`。
   **录完不许再动 `src/`**：`--record-parity` 的读数取自当前源码，之后再改一次就作废
   （sp2-zhugeke 那批就是这么坏的：14:54 录读数、15:16 又改了技能文件，读数当场作废）。

## 注意事项

1. **门禁**：唯一入口是仓根 `bash tests/run_all.sh`（GitHub Actions 跑同一条）。开跑前
   `git config core.hooksPath` 应是 `.githooks`（`bash tools/install-hooks.sh` 接的）。全量放
   **后台任务**跑；失败先 `grep -nE 'FAIL|失败' <log>` 看完全部失败，不要只 `tail`。统计类
   （`test_heuristic_ai.py` / `test_all_ai_games.py`）只在全量档、独立成片、单测上限 600 s。
2. **新机器 / 换机器**：先 `bash tools/setup-dev.sh`（关换行转换、装 hook、建 `.venv`）。
   缺它 = 门禁静默不跑，或金录像因 CRLF 整片红。换行口径的唯一真源是 `.gitattributes`。
3. **派发**：同一 checkout 同时只能有一个实现者。只 `git add <显式路径>`，禁止 `git add -A`
   与 `-am`；不得对别人未提交的改动做 `git checkout --` / `git stash` / `git reset`。
   **派发前先提交**（或明确告知它"工作树未提交"）。要对照基线走
   `bash tools/baseline-worktree.sh`（仓外另开一棵 worktree，不动你手上的）。
4. **linked worktree 共用 `.git/config`**：`SGS-retro` 与主工作树共用 `SGS/.git/config`。那边只许
   `git config --get`；写坏 `core.bare` / 身份会让全仓 git 报
   `fatal: this operation must be run in a work tree`（修复清单见 `tools/check_env.sh`）。
5. **长跑检查点**：预计 >30 min 的票，过半时落一个 `wip:` 提交（交付前 squash / amend），
   它是中断保险，不是"中途白拿一次检查"。
6. **引擎侧登记纪律**（第 5 条"必须写测试"那半边）：新增牌族要在
   `tests/test_card_family_sites.py` 登记每个判族站点（该拦 / 不该拦）；新 delta 类型要在
   `tests/test_m5_no_leak.py` 登记；界面动作走 `tests/test_action_contract.py` 的回环契约；
   金录像红先用 `bash tools/check_goldens.sh` 定位，再决定修行为还是重录（**重录要用户签**）。
7. **工具**（默认只读，按需用）：账本裁定行 `tools/ledger_index.py --grep <关键词>`；验收种子
   `tools/acceptance_seed.py --players 4 --card <type>`；将池清单 `tools/pool_census.py`。
8. **改文件用工具**：`edit`（一个 old→new 一次调用，多处同样写法用 `replace_all`）/ `write`；
   bash 里只跑命令。整文件重写在 diff 里读不出改了什么，还会让"已读"失效、白吃一次
   `file has not been read` 的返工（sp2-zhugeke 那批 50 次整文件重写 vs 35 次 `edit`）。

## Agent skills

### Issue tracker

工单以 markdown 文件形式存放于本仓库的 `.scratch/` 目录。详见 `docs/agents/issue-tracker.md`。

### Domain docs

单上下文（single-context）布局。当前 ADR 见 `开发文档/06-里程碑与风险.md` 第 4 节，稳定态设计见 `开发文档/`。详见 `docs/agents/domain.md`。

### Coding standards

评审期（`code-review` 的 Standards 轴）的判断题标准见 `CODING_STANDARDS.md`。

### AI 适配契约

新机制 / 新模式进仓前先读 `docs/agents/ai-adaptation.md`（两套 checklist + 三张登记表，代码侧
断言住 `tests/test_ai_adaptation.py`）；启发式的版本台账与三档评估口径见
`docs/agents/ai-versions.md`。

### AI 实机验收

`docs/agents/acceptance-ai.md`：人机对局一局的读数配方。读数用 `ai_eval live`（两行摘要 +
空报账表，**不判 verdict、不打胜率**）；网页不加版本选择面，现在就在打 HEAD。

### Frontend / Web

改 `tools/sgs_web/static/` 或验收前端行为前，先读这三份：

- **UI 移植 / 转写 / 照抄 → `docs/agents/ui-port.md`**：整段复制粘贴、不新增文案/图标、
  **不问实现细节**；原型在仓外时以原型为唯一规范。
- `docs/agents/frontend-map.md`：脚本职责、舞台 / live view / 轮询 / 动效入口——先定位文件，
  不要从头通读 `session.js`。
- `docs/agents/acceptance-web.md`：起服务与窗口卡配方。
- 评审口径：`CODING_STANDARDS.md` §4（次序断言）、§6（读取方断言走真实产出路径）、
  §7（回放生命周期 / 新局底稿）。

### 新增 / 修改武将技能

先读 **`docs/agents/skill-authoring.md`**（六问流水线 + 13 条硬停判据 + 一将一票），再按需读
`docs/agents/skill-authoring/` 下的 `readings.md`（读法）、`shapes.md`（形状）、`shapes-registry.md`（封闭集登记表）、
`edge-cases.md`（边界清单）、`batch-ticket.md`（票面骨架与 DoD）。

工具按需用：`tools/dump_catalog.py`（形状指纹 / 封闭集枚举）、`tools/similar_skills.py --like
<技能 id>`（相似技能反查）、`tools/pool_census.py`（加武将 / 改池后核对，`--check` 不一致即非零退出）。

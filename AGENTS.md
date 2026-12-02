# AGENTS.md

本文件记录本项目（SGS）中所有协作者与自动化 Agent 必须遵守的注意事项。

## 注意事项

1. 每次改动后，必须编写或更新相关测试，并在交付前跑通测试和验证。收口时对本 effort 再跑一次
   **`.venv/bin/python tools/check_acceptance.py .scratch/<effort>`**：它扫该 effort 的
   `.scratch/*/issues/*.md` 里 `## Answer` 引用的 `test_*`，逐个核成"存在且绿"（模块名 /
   省略号占位 / 明说不存在的名字不算引用）。它是只读工具，**不进** `tests/run_all.sh` ——
   `.scratch/` 是 gitignore 的，门禁不能依赖它。`/implement-spec` 收口另写
   **`.scratch/<effort>/acceptance-map.md`**（spec 验收条目 → 断言），交给 `/code-review` 的
   Spec 轴。
2. 唯一门禁是仓根的 **`bash tests/run_all.sh`**（全部 shell 校验 + pytest）；GitHub Actions 跑
   **同一条**（`.github/workflows/ci.yml` 只调它，2026-11-13 开源收口引入），本地仍以提交时的
   hook 为准。开跑前先 `git config core.hooksPath` 查一次——本 checkout 应是 `.githooks`
   （`bash tools/install-hooks.sh` 接的）。
   **门禁按风险面分三档**（族表见 `开发文档/05-测试与验证策略.md` §7「门禁与交付标准」）：
   - **票档**：每次提交由 hook 自动跑，实测 **54–132 s**（engine 132 / web 74 / ui 54 /
     content 79，含 shell 档；8 核 / 3.8 GB）。分级在 `tools/gate-staged.sh`——
     `src/` / `tests/` 不再是"一律全量"的判据，改按**引擎语义 / 接入层 / 前端静态 / 内容文档**
     四类风险面取族。**未登记的路径一律退回全量档**（fail-closed）：加新顶层目录时先把它登记进去。
   - **全量档 ≈8 分钟**：只在**合并提交**（同源的 `.githooks/pre-merge-commit`；`git merge`
     不触发 pre-commit）与 effort 收口时跑一次。**票档绿了不等于可以合并，全量绿了才算。**
     hook 走 `tests/run_all.sh --quiet`（每条一行 PASS，成功摘要约 227B）；失败只补打失败摘要 +
     末 40 行，完整日志留 `runs/gate-<时间戳>/`。人工看全量用不带参数的 `bash tests/run_all.sh`。
     它超过多数前台工具调用的超时，**放后台任务跑**再取输出。
   - **人工档**：`docs/agents/manual-checks.md` 的清单 + **实机验收**窗口，**不在门禁内**
     （`tests/test_dod.py::test_the_gate_is_non_interactive` 要求门禁不向人要输入）。票面
     `Human:` 行在置 `resolved` 前必须是 `过` 或 `不适用:<理由>`；`待` 不算收口。
   **统计类**（胜率批 / 多种子整局）在全量档里**独立成片、单测上限 600 s**，不进票档——它们是
   `test_heuristic_ai.py` / `test_all_ai_games.py`，历史上唯一的挂死点就在第一条上。
   迭代期要快就用**单文件子集**：**`.venv/bin/pytest <file>`**——`python` 不在 PATH，门禁也只认
   `$ROOT/.venv/bin/pytest`、不回退系统 pytest——或 `bash tests/smoke-web.sh`（实测 60–70 s）。
   **提交前 screen**：`bash tools/precommit-screen.sh`（快档 ≈47 s；`--full` 加 `test_fuzz`
   ≈2 min，动 AI 随机流 / 共享原语时必跑）——它是门禁的**子集**，只挑历史上真红过的家族
   （金录像与 PvE 基线 / 剧本内容与出货表 / 文档漂移 / 武将总表 / 池计数）。**绿了不代表能合并
   （它只跑 ≈190/4924），红了一定不能提交。**
   全量失败先 `grep -nE 'FAIL|失败' <log>` 看完全部失败，不要只 `tail`。
   **新机器 / 换机器**：先跑 **`bash tools/setup-dev.sh`**（幂等：关换行转换、装 hook、建
   `.venv`、环境预检——这三样都不随 clone 走，缺一样就是"门禁静默不跑"或"金录像因 CRLF
   整片变红"）。装完日常换机器只剩 `git pull` / `git push`。换行口径的唯一真源是仓根的
   `.gitattributes`（全仓 LF，`tests/replays/*.jsonl` 连文本都不当）。
3. **派发子代理之前先提交**（或先明确告知它"当前工作树未提交"）。子代理会在自己的会话里
   跑 git 命令收尾自己的临时改动；工作树未提交时，一条 `git checkout -- <file>`
   就把你手上的活打回 HEAD 了。本仓已发生过两次：`ui_smoke.mjs` 被抹回 HEAD；票 13 的实现者
   用 `git stash` 做"改前对照"，把自己的活从工作树里清掉（靠 `git fsck` 找回游离对象）。
   **要对照基线就走安全通道**：`bash tools/baseline-worktree.sh` —— 它在仓外另开一棵 worktree，
   绝不动你手上的工作树。
   **linked worktree 共用 `.git/config`**：`SGS-retro`（M5 retro，分支 `retro/m5-env`）是
   SGS 仓的 linked worktree，**与主工作树共用 `SGS/.git/config`**。在那边跑环境探针只许读
   （`git config --get ...`），**不许写** `core.bare` / `user.name` / `user.email`；写坏后主
   工作树的 git 会一起报 `fatal: this operation must be run in a work tree`。
   `bash tools/check_env.sh` 现在对 `core.bare=true` 或 `probe` 身份**硬失败**。真碰到那句
   fatal，先 `git config --get core.bare` 确认，再按 `check_env` 的修复清单恢复
   `core.bare=false` 与身份 `dsh-agent <dsh-agent@localhost>`。
4. 前端改动想快速看一眼，用 **`bash tests/smoke-web.sh`**（实测 60–70 s：起临时服务 +
   跑 `ui_smoke.mjs` + 收尾）。它在门禁之外，跑完整门禁才用 `tests/run_all.sh`。
   **实机验收**（2026-11-20 用户裁定 Q5 B / Q6 B / Q11 A）：**每做完一个武将**开一个验收窗口，
   由**用户自由玩**——新技能的新问题只能靠他玩出来，这是流程里刻意分工的一半，不派脚本让他照着点。
   需要构造局面时用户点名，agent 用 `tools/serve-position.py --position <json>`（示例在
   `tools/positions/`）起一张"从那个局面开始"的牌桌。窗口协议（正文见
   `docs/agents/acceptance-web.md` §0）：
   ① agent 用**受管后台任务**起服务、打印 URL；
   ② 交付卡四字段：URL / 快照指纹 / 这票要看的面 / 已知红项；
   ③ 窗口期间**冻结**所有被跟踪文件（只许写 `.scratch/`）：不提交、不重录、不重启；
   ④ **结束 turn**（不要用 `ask_user_question` 阻塞），用户回「过 / 不过 + 现象」；
   ⑤ 用户中途要修 bug ⇒ 本窗口结束，出新的快照。
   改动 DOM API 的 UI 票在置 `resolved` 前，`bsk` 可用时仍由 **agent 自己先走一遍真实浏览器**
   （`browser_session` / `browser_page` / `browser_inspect` / `browser_interact`）；
   最小覆盖 = **进入处理区 / 舞台卡更新 / 弃牌**。验收前先跑
   **`bash tools/check_env.sh`**（现在含共享 `.git/config` 护栏）；起服务用
   **`bash tools/serve-dev.sh start|stop|status|restart [port]`**（缺省 8100；pid / log 在
   gitignored 的 `runs/serve-<port>.*`，起来后打印实际 URL；底层
   `.venv/bin/python tools/sgs_web/serve.py --host 0.0.0.0 --port <port> --quiet`）。
   验收配方见 `docs/agents/acceptance-web.md`。
   浏览器 / `bsk` 探针读配置只走 **`git config --get`**（或**本地 config 副本**），写共享
   `.git/config`（`core.bare` / probe 身份）会被 `check_env` 判红并挡住全仓 git 命令。
   **哪些检查已经交还给人和窗口**（以及逃逸后怎么把它放回票档）记在
   **`docs/agents/manual-checks.md`**；票面 `Human:` 行引用那里的条目。
5. **派发**：同一 checkout 同时只能有一个实现者。确需并行时，每个实现者只
   `git add <显式路径>`，禁止 `git add -A` 与带 `-am` 的提交；任何人不得对别人未提交的改动做
   `git checkout --` / `git stash` / `git reset`。并行安全的前提是"改的文件不重叠"，而它只能
   从**显式路径**读出来——`git add -A` 会把别人的半成品卷进你的提交（本轮真踩过：两张票同时
   改 `virtual.py`，被迫撤回）。
6. **长跑检查点**：预计超过约 30 分钟的票，实现者在过半时落一个 `wip:` 提交（交付前 squash
   或 amend 掉）；机器中断时，工作树就是恢复点。本仓丢过一整轮上下文，靠工作树里的半成品
   才接上。**`wip:` 也照跑一次 hook**——它跑的是**票档**（≤2 分钟），不是全量；它是**中断
   保险**，不是"中途白拿一次检查"——预计 ≤30 分钟的票不要 `wip:`。
7. **写回 / 验收工具**：改完 `06`（§5「程序化约定与偏离一手」）先跑
   **`.venv/bin/pytest -q tests/test_writeback_landing.py && bash tests/test_dev_docs.sh`**；
   写回票按**票档**提交，全量只在合并时跑一次。找该节裁定行用 **`.venv/bin/python tools/ledger_index.py --grep <票号/关键词>`**；
   实机验收找种子用 **`.venv/bin/python tools/acceptance_seed.py --players 4 --card <type>`**
   （只读起始手牌；配方写进验收票的 `## 复现配方`）。
8. **新增检查（M5 retro）**：
   - **`tests/test_card_family_sites.py`**：新增牌族（含【杀】的转化 / 属性变体）时，把每个
     判族站点登记成"该拦 / 不该拦"；未登记的新站点直接判红——别只修实机撞到的那一处。
   - **`tests/test_m5_no_leak.py`**：不泄露判据是 **delta-generic** 的（八种 delta 逐类 +
     新增 delta 类型强制登记），别只给已知卡面补特例。
   - **`tests/test_action_contract.py`**：界面动作 → 服务端 `parse_action` 的回环契约
     （`tests/support/action_probe.mjs` 加载真实前端脚本，不另抄一份 JS）。
   - **`bash tools/check_goldens.sh`**：金录像变红先用它定位（47 条标准录像的冻结字节 +
     相对基准 ref 的既有录像未改），再决定修行为还是重录。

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

改 `tools/sgs_web/static/` 或验收前端行为前，先按这三份读：

- **UI 移植（用户说“照抄 / 按 index 来 / 和原型一致”）→ 先读 `docs/agents/ui-port.md`**：
  照抄 = 整段复制粘贴（只换数据接入）、不新增文案/图标、宁肯多问；这类任务默认**不跑**
  烟测 / 全量门禁，交用户实机核验；原型在仓外时以原型为唯一规范。
- `docs/agents/frontend-map.md`：脚本职责、舞台 / live view / 轮询 / 动效入口、测试垫片与
  烟测清单——先定位文件，不要从头通读 `session.js`。
- `docs/agents/acceptance-web.md`：实机验收配方（环境预检、起服务、browser-skill、种子 12）。
- 评审口径：`CODING_STANDARDS.md` §4（次序断言）、§6（读取方断言走真实产出路径）、
  §7（回放生命周期 / 新局底稿）。

### 新增 / 修改武将技能

先读 **`docs/agents/skill-authoring.md`**（六问流水线 + **13 条硬停判据** + 一将一票的批次纪律），
再按需读它的四份子文档：`docs/agents/skill-authoring/readings.md`（官方默认书写规范）、
`docs/agents/skill-authoring/shapes.md`（形状表与封闭集登记表）、
`docs/agents/skill-authoring/edge-cases.md`（极端情况清单）、
`docs/agents/skill-authoring/batch-ticket.md`（票面骨架与 DoD）。

三份工具（默认只读）：`.venv/bin/python tools/dump_catalog.py`（形状指纹 / 反查 / 封闭集枚举）、
`.venv/bin/python tools/similar_skills.py --like <技能 id>`（相似技能反查）、
`.venv/bin/python tools/pool_census.py`（将池构成清单：**加武将 / 改池后先跑它**，`--check`
不一致即非零退出；`--write` 是显式 opt-in，只改能机械定位的站点数字，四张人签登记表仍要人改——
口径见 `docs/agents/skill-authoring.md` 的工具那一行）。
开工前跑 `.venv/bin/pytest -q tests/test_skill_authoring_docs.py`：它红 = 框架变了而文档没跟上。

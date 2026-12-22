# 一将一票：票面骨架（Batch Ticket）

**先看填好的样子再抄骨架**：`docs/agents/skill-authoring/exemplar.md` 是同一张票的成品
（票头 + §0.2 签字面 + 读法表 + 询问剧本 + Answer），本文件只给**空格**。

新增一个武将 = **一张票**。**验收按武将开窗口、提交按用户一次给的那批**（可跨包，
见 `skill-authoring.md` §3）。本文件是那张票的骨架与 DoD，复制成
`.scratch/<effort>/issues/<NN>-<slug>.md` 用（`.scratch/` 不进版本库）。

票面字段遵守 `docs/agents/issue-tracker.md`：`Status:` 一行、可选 `Touches:` / `Ruling:` /
`规则原文:` / `Human:`；开工先置 `Status: claimed`，收口写 `## Answer` 再置 `Status: resolved`。
`Human:` 是**人工档签字**（`docs/agents/manual-checks.md`）：`过` / `不适用:<理由>` / `待`，
`resolved` 的票不许停在 `待`。

票里若带来新的**机制 / 动作面 / 信息通道**，先过一遍 AI 适配契约的 §1 checklist
（`docs/agents/ai-adaptation.md`）：AI 会不会被悄悄打废，就在那一张清单里问。
**新技能的 AI 分数走三族特征 × 版本化权重（同文件 §3.4）**：`SKILL_VALUES` 是 A 族锚、
新 `Score.add` 项名自动扩 B 键（锚 1.0）、既有项名不许改、`weights_data.py` 不许手改。
票面因此多一节「AI 打分登记」——它是 §1 第 3 / 4 条的落点，别等评审时才想起来。

**复用票（`skill-authoring.md` §3.4）用裁剪版**：跳过 `### 读法表` / `### 六元组` /
`### 相似技能` / `### UI 触点` / `### 边界`，改贴 §3.4 的**复用表**；「AI 打分登记」A / C 档
照抄源技能那一行 + 一句依据。收口勾选只留这 7 项：`heroes.<pack>.json` 新条目 /
`descriptions.json` / 素材两行 / `pool_census --check` / 复用登记表一行 /「加武将收口站点」
逐行 / 窗口结论回填。**票面四字段不变**：`Status:` / `Touches:` / `Human:` / `## Answer`。

**多源（组合复用 = 多源 B 档，§3.4「组合复用（多源 B 档）」）**：复用表按**段**写，
列是 `段 / 档 / 源 id / 落点（文件:符号） / 借什么、哪条不照搬`，一行一段、主体段在首行；
只许「小改」，差异仍逐字写在 `note`，登记时 `parts[0].source == source`。窗口**一将一窗**、
复用段 **≤300 行**。

---

## 骨架

```markdown
# NN: 界·<包>：<武将名>（<N> 条技能）

**What to build:** 按 OL 现行文本实现 <武将名> 的 <N> 条技能，逐条走
`docs/agents/skill-authoring.md` 的六问流水线。

**Blocked by:** None
Status: claimed
规范确认: 待签（一将一票一次签；签了才写码，见 `skill-authoring.md` §2.1）
Touches: src/sgs/skills/<模块>.py, tests/test_hero_<包>.py, 开发文档/06-里程碑与风险.md
规则原文: 三国杀详细规则.txt §十九 L<起>–L<止>
Ruling: <若本票依赖某条既有裁定，写账本行关键词>
Human: 待（收口前改成 `过` 或 `不适用:<理由>`；见 `docs/agents/manual-checks.md`）

## 批次清单

- [ ] 技能 A：<形状> / 票内小节 §1
- [ ] 技能 B：<形状> / §2
- [ ] …（**全部**技能都在这张清单里，包括"本批不做、摘出"的）

## §1 <技能名>

### 读法表
| 行 | 结论 | 依据（账本行关键词 / 歧义表编号） |
|---|---|---|
| 回合 / 阶段 | … | 默认读法（二）④ |
| 来源区域 | … | 默认读法（一）② |
| 指代 | … | 默认读法（二）③ |
| 数值与次数 | … | 默认读法（二）⑥ |
| **触发粒度** | … | 默认读法（三） |

### 六元组
时机 / 代价 / 目标池 / 效果 / 修饰值 / 触发次数

### 相似技能（`tools/similar_skills.py`）
1. `<skill id>` —— 抄哪一行
2. …

### 形状
`shapes.md` 第 2 节第 X 行：<形状名>；样板 `<skill id>`

### 询问剧本（规范确认门，签了才写码）
每个预发动步骤、每一段效果一问一行；四列缺一列不算填完。

| 步 / 段 | 询问文本（**逐字**） | 文案槽位 | 实现方式（`shapes.md` §4.1 闭集） | 套用模板 | 兜底（`edge-cases.md` §3.1） |
|---|---|---|---|---|---|
| 预发动第 1 步 | 「…」 | `requirement` | 牌面直选 | `hero.sunquan.zhiheng`（抄选牌那一步） | 无候选 ⇒ 该步不出现 → `test_...` |
| 效果第 1 段 | 「…」 | `step_requirements[<键>]` | 选择型弹窗 | 不套用：<为什么> | 必答只剩一条 ⇒ 直提态 → `test_...` |

### UI 触点
- [ ] 直选 / 选项标签 / 逐步文案 / 预发动清单 / 舞台 / 标签（逐项，不适用的写"不适用"）
- [ ] 显示组件（要 / 不要；要则 类别 + 数据读口 + 可见性 + 空态）

### 边界（`edge-cases.md` 逐组过）
- [G1] …→ `test_...`
- [第 2.3 组] 不适用（无选项步）

### AI 打分登记（`docs/agents/ai-adaptation.md` §1 第 3 / 4 条 + §3.4）
| 项 | 本票 |
|---|---|
| 打分档 | 常量档：`SKILL_VALUES` 写 `<值>`（= A 族锚；说明写清**有无代价** + 读哪些字段）/ 形状档：`_score_<技能>`（锚落 `unregistered_anchor()`，今天 2.0——写一句为什么够） |
| 新 `Score.add` 项名 | 无 / `<项名>`（新名自动扩 B 键、锚 1.0，**不必回补权重表**；既有项名一个字都不改） |
| 覆盖场景 | `_COVERAGE_CASES` 一条；锁定 / 强制技不出询问 ⇒ 构造测试 |
| 回归 | `tests/test_ai_cases.py` 一条（"不犯已知的蠢"） |

### 断言
- [ ] `tests/test_hero_<包>.py::test_...`（红 → 绿）

## 摘出记录（命中硬停时填）

| 技能 | 命中判据 | 裁定票 |
|---|---|---|
| 界<技能> | D1：目标同槽已占怎么办 | `.scratch/<effort>/issues/NN-<slug>.md` |

## 验收窗口

| 项 | 内容 |
|---|---|
| URL | 窗口开时实际打印的 `http://127.0.0.1:<port>/` |
| 要看的面 | 3–5 条（技能按钮 / 触发时机 / 询问文案 / 日志 / 弃牌） |
| 结论 | 「过」/「不过 + 现象」（座位 / 第几轮 / 期望 vs 实际）；不过时把现象落成断言回填 |

## 收口

> 收口前先跑**本票的票头校验**（亚秒级，别等提交门禁把整轮打回）：
> `bash tests/test_agent_skills.sh --only .scratch/<effort>/issues/*.md`
> （`--only` 支持 glob / 逗号列表；全票扫描 ≈40 s，只在门禁里跑）

- [ ] 票头 `Status:` 已置 `resolved`，且 `Human:` **不是** `待`（`过` / `不适用:<理由>`）
- [ ] 新时机 / 新步骤 / 新接缝已在 `shapes.md` 的封闭集表里登记（`tests/test_skill_authoring_docs.py` 会红）
- [ ] 票头 `规范确认:` 已填日期（「询问剧本」已由用户签）
- [ ] 批内每条技能：已实现（带回归）或已摘出（附票）
- [ ] 窗口结论已回填（`过` / `不过 + 现象`）
- [ ] `.venv/bin/python tools/pool_census.py --check` 退出 0（加武将 / 改池必跑）
- [ ] 「AI 打分登记」四行齐（打分档 / 新项名 / 覆盖 / 回归）
- [ ] 账本写入（若有新裁定）——**只提案，等用户签**
- [ ] `docs/agents/frontend-map.md` / `AGENTS.md` 若有触点变化已同步
- [ ] **下面的「加武将收口站点」逐行打勾**（2026-12-07 从 xing-ganning 的返工里固化；
      漏一行的症状是「票档绿、全量档红」或「加了将但 PvE 打不赢」）

### 加武将收口站点（逐行打勾，一遍过）

**数据 / 注册**

- [ ] `src/sgs/data/files/heroes.<pack>.json` 新条目（`enabled: true`；放置技写 `placement` 三项）
- [ ] `src/sgs/data/loader.py` 扩展包元组**末位**追加（位置一改，固定种子的配将就动）
- [ ] `src/sgs/skills/<hero>.py` + `catalog.py` 末尾晚 import + `*<pack>_skill_definitions()`
- [ ] 技能要"记住一件事"（`skill_state` 位段）⇒ 登记 `tests/test_hero_skill_state_bits.py` 的
      `_BITS` 一行，并从**下一个空位**起（以 `tests/test_hero_skill_state_bits.py` 的 `_BITS` 尾注为准；`shapes-registry.md` §3 有指针）——位段撞号不会报错，
      只会让"该记住的事"在某个时刻被静默抹掉
- [ ] `tools/sgs_web/descriptions.json` 每条技能一条（缺了前端印 id）
- [ ] `tests/test_hero_card_zone.py` 放置技能登记表（放置类技能）

**PvE / 剧本（最常漏）**

- [ ] `src/sgs/data/files/skill-values.json` 每条启用技能一条（`test_script_growth.py` 的集合相等）
      ⇒ 它是**出厂奖励池**：加完先跑 `tests/test_script_content.py` 的可胜断言与 `tests/test_script_e2e.py`
- [ ] 可胜断言红了 ⇒ 按「只换失效的那一颗」换种子（`WIN_SEEDS` + `tests/test_script_e2e.py::SEED`），
      探针写法见 `.scratch/xing-ganning/scan_win_seed.py`（判据 = 逐场 `_heuristic_battle_side == "ally"`）

**计数站点 / 测试替身**

- [ ] `pool_census --check`（15 处站点 + 7 张登记表）
- [ ] **它不覆盖的三处**：`tests/test_web_script.py`（技能目录条数）、`tests/test_web_skill_catalog.py`
      （278/282 两处）、`tests/support/ui_smoke.mjs`（`heroCatalog` / `catalogVersions` / `skill-values` 格数）
- [ ] 新字段被合成实例读到的读点：实现里用 `getattr(..., 默认)`，否则
      `grep -rn "SimpleNamespace(definition=" tests/` 会命中（只在**全量档**红）

**AI / 登记表**

- [ ] `ai-adaptation.md` §1 六条逐条写：`SKILL_VALUES`（常量档的说明必须写「不读任何字段」）、
      `_COVERAGE_CASES`、`tests/test_ai_cases.py` 回归、信息通道变则 §3.2 读点表一起改
- [ ] **改了既有技能的 hook 时机** ⇒ 该技能的 A 行地址失效：同票在
      `src/sgs/agents/weights_data.py` 重寻址对应 `a|hero...|…` 行（先确认是不是死键），并在
      `docs/agents/ai-versions.md` 记账；没有测试 / parity 会替你报警（`ai-adaptation.md` §3.4）
- [ ] `tests/test_card_family_sites.py`（新判族站点：该拦 / 不该拦各一条）
- [ ] `tests/test_m5_no_leak.py`（新 delta / 新可见性通道：公开区与仍隐藏的区各一条）

**文档 / 素材**

- [ ] `docs/agents/skill-authoring/shapes.md` §2 新形状行（若出现新形状）
- [ ] `开发文档/06`（§5「程序化约定与偏离一手」）新增小节（标 `**提案，待用户签**`；落地位置写到「做这件事的那几行」，
      跨线字段两侧都写——`CODING_STANDARDS.md` §1）
- [ ] `pic/portraits/<真名>/<显示名>/`：立绘 + `voice/<技能>/`；先 `build-skill-voices.py --check`
      核差集（无参运行会把**全仓**缺口一起补，只提交本将的），缺素材在票面说人话

**门禁顺序（省掉一轮返工）**

- [ ] 批提交**前**跑 `.venv/bin/python tools/hero_add_closeout.py --check`——把「只有加将才炸」的
      站点（计数表 / 成员表 / 固定种子 / AI 摘要）一次看完；加 `--all` 连 AI 两条慢探针一起跑。
      它**不重钉种子、不碰四张人签表、不碰金录像**（用户 2026-12-16 裁定 Q10）
- [ ] 批提交**前**跑 `bash tools/preflight.sh`（≈60 s：价值表 / 剧本可胜 / 泄漏登记 / 杀族站点 / 47 条金录像）
- [ ] 全量档**不再阻塞合并**（用户 2026-12-07 裁定）：由用户按批次 / 夜间跑；日常只跑票档
- [ ] PvE 价值表按批次由用户统一补（新武将不强制进奖励池）

## Answer
<收口结论：实现了什么、摘出了什么、门禁结果、遗留>
```

---

## DoD（两条腿）

**前提**：票头 `规范确认:` 已填日期（用户签过「询问剧本」）；没签不动工——六问的产出不是许可。

| 腿 | 判据 |
|---|---|
| **已实现** | 有能红的回归（先写红再修绿）；相关单文件绿；金录像不变 |
| **已摘出** | 有裁定票（`Status: open`）、票面写明命中哪条硬停、本票的「摘出记录」指过去 |

**不许**出现第三种状态（"做了一半"）。批次收口时若还有技能悬着，本票不置 `resolved`。

## 门禁与提交节奏

| 时点 | 动作 |
|---|---|
| 迭代期（逐票） | 只跑该包单文件 `.venv/bin/pytest -q tests/test_hero_<包>.py`。**默认不自检**：不跑 `smoke-web` / `precommit-screen` / 截图（用户 2026-12-02 裁定 R1 / R3 / R5），用户点名才跑。**不提交** |
| 实机验收（逐将） | 每做完一个武将开**一个窗口**：agent 起服务 + 发**窗口卡**（`## 验收窗口`：URL / 要看的面 / 你要判什么），用户自由玩，窗口内 agent **冻结**被跟踪文件 |
| 批次收口 | **验收通过之后**，用户一次给的那批（可跨包）**合成一次提交**；提交时 hook 跑引擎票档，红了一定不能提交 |
| 提交 | **一次**（一批一次）。`wip:` 分档不变；**改共享原语的框架票永远单独提交**——E1 金录像变红时要能归因 |

## 为什么是"一将一票"

- 一个武将的几条技能通常共享同一个包、同一个测试文件、同一批金录像判断 —— 拆成 N 张票，
  N 次门禁全是重复劳动。
- 但**硬停仍然按技能粒度**：某条技能命中硬停时只摘出它，其余照做。批次的 DoD 用"已实现 /
  已摘出"两条腿收口，所以摘出不会让整批陪葬，也不会被掩盖。
- 若同一武将的两条技能**互相依赖**（后一条要用前一条的落点），在批次清单里写明顺序，
  但仍是一张票、一次门禁。

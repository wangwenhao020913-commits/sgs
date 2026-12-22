# AI 版本台账（AI versions）

**何时读**：给启发式打 tag、跑 `quick` / `promote` / `seal`、或要回答"这一版比上一版强吗、
凭什么"的时候。本文件是**版本台账**——每条 tag 的提交、启发式字节、种子批、结果 JSON 路径、
一句话理由与人类裁定。判据住 `.scratch/ai-light/spec.md`（§2.3 / §2.5 / §2.6），实机结论住
`.scratch/ai-light/acceptance.md`（本文件只放指针）。

工具在 `tools/ai_eval/`（**不进 `src/`**，与 `tools/sgs_batch/` 同层）。统一调用方式：

```bash
PYTHONPATH=tools .venv/bin/python -m ai_eval <quick|promote|seal|curve|live|replay> ...
```

`PYTHONPATH=tools` **不可省**：`.venv` 是 editable 只指 `src/`，漏写会
`No module named ai_eval`——响亮失败，不是静默打错版本（spec §2.9）。

## 1 · 三档评估命令 / 实机读数 / 回放台

| 档 | 命令 | 内容 | 成本 |
|---|---|---|---|
| 快检 | `quick --baseline ai-vN [--deals 128]` | commit 派生批上的**决策 diff**（不看胜负） | ≈2 min |
| 晋级 | `promote --baseline ai-vN --anchor ai-v0 --deals 768 --workers 8` | 换座配对胜率差 + 决策 diff + 分身份 + 五条件字段 | ≈26 min CPU |
| 封印 | `seal --batch sealed-1 --versions ai-v0 ai-vN --workers 8` | **1024 副写死**批（CLI 不暴露副数），**只出聚合**、不打印逐种子 | ≈17 min |
| 实机 | `live --run <stem> [--runs-dir runs]` | 一局 journal + meta 的两行读数（§2.11 两个廉价指标 + 人类超时）；**不判 verdict、不打胜率** | ≈1 s |
| 回放台 | `replay <stem> [--explain [--seq N]] [--score] [--godview]` | 一次引擎重放的决策解释 / 基线尺子 / 上帝视角复盘；**不判 verdict、不打胜率** | ≈1–2 s |
| 局势读数 | `curve --deals 128 [--players 5]` | commit 派生批上的四类结局概率 + 局面曲线 + 事件打点（阵亡 / 体力归零 / 装备变更）；**不判 verdict、不进决策** | ≈40 s |

```bash
# 快检：改完立刻（改的是**提交**里的代码；工作树与提交不一致会打一行警告）
PYTHONPATH=tools .venv/bin/python -m ai_eval quick --baseline ai-v0 --out runs/quick-<sha>.json

# 晋级：一个批次 / 一个里程碑
PYTHONPATH=tools .venv/bin/python -m ai_eval promote --baseline ai-v0 --anchor ai-v0 \
    --deals 768 --workers 8 --out runs/ai-eval-<sha>.json

# 封印：里程碑一次性
PYTHONPATH=tools .venv/bin/python -m ai_eval seal --batch sealed-1 --versions ai-v0 ai-v1 --workers 8

# 实机：终局后读最新一局（配方见 docs/agents/acceptance-ai.md）
PYTHONPATH=tools .venv/bin/python -m ai_eval live --run <stem> --runs-dir runs

# 局势读数：四类结局概率 + 局面曲线（ai-view 票 09；不进决策、不写记录流）
PYTHONPATH=tools .venv/bin/python -m ai_eval curve --deals 128 --out runs/curve-<sha>.json
```

- `live` 只读一局录像（`<stem>.jsonl` + `<stem>.meta.json`），输出是**两行摘要 + 空报账表**，
  不写 JSON、不判 verdict、不打胜率、不打逐种子；缺文件时点名完整路径失败。

- `replay` 的三个模式共用一次引擎重放：explain 的剪枝面**只对出牌阶段**开目标剪枝
  （响应 / 选项 / 选牌窗口不套用出牌阶段的目标规则；Pass / EndPhase 按最高分候选的牌给出
  目标面；转化确认读引擎 `check_targets` 解析后的牌）；score 的真值优先读**阵亡亮明**，
  终局仍暗的幸存者用发牌表兜底；godview 的"真值"按**真实存活局面**求（内奸行动态局面
  函数，不读静态历史行）。seed=7004 的入仓夹具是前 526 条前缀（全量 ai-v4 录像在 PEACH
  顺序上与今天引擎分歧），`--explain --seq` 可用；`--score` / `--godview` 要整局，不能用
  那条前缀。票面 / 读数：`.scratch/ai-view/issues/03-replay-console.md`。

- `curve` 只读**公开视图**：四类结局概率来自 `sgs.agents.position.read`，事件打点只比
  公开快照（阵亡 / 体力归零 / 装备区增减），**不写记录流、不参与任何决策**；平局是第四类
  （正常身份局罕见，概率给极小底）。票面 / 读数：`.scratch/ai-view/issues/09-position-score.md`。

- **候选 = 提交**：`--candidate-ref`（缺省 `HEAD`）解析出的完整 sha 既派生种子批、也
  `git show` 出被评估的启发式字节。工作树与提交不一致时 CLI 在 stderr 警告一行，但**照样评估
  提交字节**——"判决批随提交而换"（spec §2.4 A）靠这条成立。
- `--out` 省略时 JSON 写 stdout；摘要行恒走 stderr。退出码：0 = 完成且无错；1 = 有对局
  报错 / worker 崩溃；2 = 参数、规格或版本加载错误。
- `--workers 1..8`（默认 1，不做 auto）；`--predicted-kind <KIND>` 可重复，给出后
  `verdict.diff_attributed` 才有值（见 §4）。
- **真实批量不进** `bash tests/run_all.sh`：128 / 768 / 1024 副只是人工 / 受管后台任务。
  门禁里跑的是 2–4 副极小批的 JSON / 退出码 / 装置对照（`tests/test_ai_eval.py`），不新增
  统计断言；`seal` 的副数在 CLI 侧写死 1024，测试靠库参数缩小批。

## 2 · 结果 JSON（`sgs.ai_eval.v1`）

顶层键：`schema` / `tier` / `candidate` / `baseline` / `anchor` / `engine_ref` /
`deck_profile` / `players` / `mode` / `seed_batch` / `design` / `vs_baseline` / `vs_anchor` /
`decision_diff` / `cases` / `miss_rate` / `verdict` / `errors` / `capability_gaps`；
`seal` 另加 `versions`。

- `candidate` / `baseline` / `anchor` = `{ref, heuristic_sha256}`；`candidate.ref` 是**解析后的
  提交 sha**（种子批的派生输入就是它），基线 / 原点用 tag 名。
- `seed_batch` = `{kind, deals, sha256, identity_allocation}`（封印批多 `batch`）：
  `kind` ∈ `commit_derived` / `sealed`；`sha256` = 排序后逐行 `"<seed>\n"` 的 SHA-256。
- `design` = `{duplicate_play, per_seat_streams}`：`duplicate_play` 表示逐副换座重打
  （A 局候选坐 0 号、B 局基线坐 0 号、其余四席同一个对手）；`seal` 是自身四副本，故为
  `false`。
- `vs_baseline` = `{win_rate_candidate, win_rate_baseline, diff, ci95, by_identity}`；
  `vs_anchor` = `{diff, ci95}`。`quick` 不测胜负 ⇒ 两个字段都是 `null`。**一副有效配对都
  没有**（对局全报错 / 没终局）时也写 `null`（不是全零）——未测 ≠ 通过，`non_inferior` /
  `anchor_non_inferior` 随之为 `null`。
- `decision_diff` = `{deals_differing, first_divergence_by_kind, examples}`：A / B 两臂按决策
  序号逐条比，第一个不同步的**询问类型**就是这次 diff 的归因；A/A（两侧同版本）恒为空。
- `cases` = `{total, passed, failed}`：`tests/test_ai_cases.py` 的 D 类用例。模块不存在 ⇒
  全 0 且 `verdict.cases_green = null`（未测 ≠ 通过）；strict xfail 既不算 passed 也不算
  failed，故 `total > passed + len(failed)` 时 `cases_green` 为 false。
- `miss_rate` = `{pass_with_options, unfilled_composite}`，口径见 `tools/ai_eval/misses.py`
  （票 15 的 `live` 复用同一份实现，包括**按询问类型分**的 `by_kind` 明细）。`pass_with_options`
  的分母 = 含非 Pass 选项的 AI 询问，分子 = 其中答了 `Pass` 的；`EndPhase` / 弃牌不是 `Pass`，
  只剩 `Pass` 可答的窗口不在分母。
  批量档只有决策侧车投影（`kind` / `legal_count` / `action`）⇒ `unfilled_composite` 写
  `null`（"未测"）；分母为 0 的口径也写 `null`，不写 0.0。
- `errors` = 对局报错数（聚合；封印批不点名）。`errors > 0` ⇒ CLI 退出码 1。
  **只数真正的崩溃**：旧版本对"它打 tag 之后才新增的 `QueryKind`"由加载侧兼容层回一个
  合法放弃（票 36），不进 `errors`。
- `capability_gaps` = `{policy, total, by_version}`（票 36）：`policy` 恒为 `legal_decline`；
  `by_version[ref]` = `{kinds, queries}`——`kinds` 是这个版本的选路表**缺**的询问类型
  （版本级、静态，按 `QueryKind` 枚举序），`queries` 是本次各臂里兼容层**实际替它放弃**的
  次数（跨臂累加；从决策侧车的 `kind` 数，`--workers 1..8` 同口径）；`total` = 全部版本
  的放弃次数之和。选路表完整的版本（当前 HEAD）`kinds` / `queries` 都是空。它**不改**
  退出码，但读 diff / 胜率时必须知道基线被替答过几次。CLI 摘要行以 `gaps=<total>` 标出，
  非 0 时另起一行按版本 / 类型展开。
- `quick` 也出 `decision_diff`；给了 `--predicted-kind` 时同样填 `diff_attributed`，但不测
  胜负（`vs_baseline` / `vs_anchor` / `non_inferior` / `anchor_non_inferior` 恒 `null`）。
- `seal` 的逐版本读数在 `versions[]`（`ref` / `commit` / `heuristic_sha256` / `deals` /
  `win_rate` / `ci95` / `by_identity` / `miss_rate`）；顶层 `miss_rate` 是各版本合并后的聚合，
  顶层的比较与判定字段恒 `null`。
- `--no-cases` 不跑用例：`cases` 记 0/0/`[]`，`cases_green` 记 `null`（未测 ≠ 通过）。

## 3 · 种子带（一律登记，混用即失去判决力）

| 带 | 范围 | 用途 |
|---|---|---|
| 趋势带 | `104..231`（旧 128 局）、`4000..4127`、`5000..5127`（新验收）、历史 `1000..1511` / `1000..1319` / `2000..2319` / `3000..3211` | 只作诊断读数；**不得**作调参 / 判决批 |
| 实机带 | `7001–7099`（轮换：首版 7001，下一版 7002…） | 人机对局验收专用；派生批**主动跳过**。配方见 `docs/agents/acceptance-ai.md`，读数用 `ai_eval live`，结论写 `.scratch/ai-light/acceptance.md` |
| 判决批 | commit 派生，任意 64 位，批内间距 ≥ 97 | `quick` / `promote`；同一轮所有参战版本跑同一批 |
| 封印批 | 名字派生（`sealed-1`…），1024 副写死 | `seal`；只出聚合、用一次退役 |
| PvE 批测带 | `9000..9031`（32 局） | 剧本模式（PvE）的**机械判据**专用：跑完 ∧ 终局与 `solve_pve_outcome` 一致 ∧ 零非法应答 ∧ 可回放；**不判 verdict、不打胜率**。入口 = `run_games(mode="pve")`（`tools/sgs_batch`），断言在 `tests/test_all_ai_games.py`（`PVE_SEEDS` 与 `test_the_pve_seed_band_*`）；判决 / 趋势 / 实机派生批**主动跳过**这条带 |
| PvE 基准带 | `6101..6106`（6 颗） | M7 票 12 的 PvE 基准录像种子（`tests/replays/61`–`66`）；**不是评估批、不判 verdict**；Q 尺子命名批派生**主动跳过**这条带（`REGISTERED_SEED_BANDS` 的镜像），断言在 `tests/test_all_ai_games.py` / `tests/test_doudizhu.py` / `tests/test_doudizhu_shared.py` |
| 斗地主批测带 | `9100..9131`（32 局） | 斗地主变体（`PveConfig.variant == "doudizhu"`）的**机械判据**专用：跑完 ∧ 终局与 `solve_doudizhu_outcome` 一致 ∧ 零非法应答 ∧ 可回放；**不判 verdict、不打胜率**。入口 = `tests/test_doudizhu.py` 的 `_doudizhu_seed_config` + `Engine.new_game`，断言在 `tests/test_doudizhu.py`（`DOUDIZHU_SEEDS`、`test_the_doudizhu_seed_batch_is_thirty_two_seeds_that_miss_the_registered_bands`、`test_the_doudizhu_batch_configs_carry_the_spec_shape`、`test_the_doudizhu_heuristic_batch_finishes_consistently_and_replays`）；判决 / 趋势 / 实机派生批**主动跳过**这条带 |
| Q 尺子命名批 | 名字派生（`named:<name>`）：`qeval-train-1` 500 / `qeval-dev-1` 128 / `qeval-gold-1` 25 / `qeval-sealed-1` 768 / `qeval-sealed-2` 768 | 斗地主单步决策质量（Q 尺子，`ai-qeval` spec §2.3）的采集 / 校准 / 金标 / sealed 考卷；派生规则在 `tools/ai_eval/seeds.py`（`derive_qeval_batch`，派生时**主动跳过**本表已登记的全部种子带），名字与种子批 sha256 登记在 `docs/agents/ai-qeval.md` §1，断言在 `tests/test_doudizhu_shared.py`；sealed 批 **一次用后退役**、不参与拟合 / 调参（`qeval-sealed-1` 已退役，`qeval-sealed-2` 为票 06 换卷、已用（2026-12-17 门 2 签）并退役） |
| V 读数验证批 | 名字派生（`named:<name>`）：`vval-1` 256 副 | 局势打分（V，`ai-value` spec §2.4）的独立验证批：**全参照启发式**（`random_seats=False`）、斗地主产品建局；**不是评估判决带**（不判 verdict、不打胜率、不进决策）；派生规则在 `tools/ai_eval/seeds.py`（`derive_veval_batch`，派生时**主动跳过**本表已登记的全部种子带），名字与种子批 sha256 登记在 `docs/agents/ai-value.md` §1，断言在 `tests/test_doudizhu_shared.py` |
| 教师训练专用批 | 名字派生（`named:<name>`）：`ddz-teacher-pilot-2` 600 副、`ddz-teacher-pilot-3` 600 副 | `ai-v18-pilot2` S2 的零续播选点专用批（不跑续播 / 筛选 / 复核）与 `ai-v18-v-teacher` 票 03 的 192 点配对试点专用批（不训练 / 不写权重）；派生规则在 `tools/ai_eval/seeds.py`（`derive_teacher_batch`，派生时**主动跳过**本表已登记的全部种子带），名字与种子批 sha256 登记在 `docs/agents/ai-qeval.md` §1.8，断言在 `tests/test_doudizhu_shared.py`；与 Q 五批 / `vval-1` / 彼此互斥，未知名字 fail-closed |
| 神经试点研究批（`ai-neural-pilot`） | 名字派生（`named:<name>`）：`neural-short-1` 512 / `neural-bc-1` 12,000 / `neural-ppo-1` 24,000 / `neural-ppo-2` 24,000 / `neural-dev-1` 512 / `neural-final-1` 4,096 / `neural-direct-1` 512 / `neural-final-2` 4,096 | 研究试点（spec §4.8）的独立闭集：标准白板斗地主，**不进产品 AI 版本 / 不判产品 verdict**；派生规则在 `tools/sgs_neural/seeds.py`（按 `named:<name>` + 仓库 LCG，跳过本表已登记的全部种子带、既有 Q/V/教师命名批与先前 `neural-*` 批），名字、副数与 sha256 冻结在该模块；`neural-final-2` 是票 08 六臂最终确认的只读新批（追加在既有批之后，不改前七批）；`neural-bc-ref-1` 不是新种子批，而是 `neural-bc-1` 的 1,000 副 quality split 上 BC / BC+ 两臂各 1,000 局的 run（2,000 执行）；其余新批两两不交，未知名字 fail-closed；断言在 `tests/test_sgs_neural_seeds.py` |

判决批由 `sha256(candidate_commit)` 经 §2.7 的 LCG 派生，再按座位 0 的身份凑 **1:1:2:1**
（最大余数法：768 副 ⇒ 154 / 154 / 307 / 153）。派生规则在
`tools/ai_eval/seeds.py`，金值在 `tests/test_ai_eval.py`。

**测试夹具批**（不属上表四条判决带）：`tests/test_ai_eval.py` 的 `sealed-test*` 只作票 36
兼容层的回归夹具，判据是"旧版遇到未知 `QueryKind` ⇒ 合法放弃 + `capability_gaps`"。夹具批
随**配将面**重画（加武将 ⇒ 固定种子换将，不是打分回归——同 `a3f7f14` 的 PARITY 重录说明）。
`sealed-test` 于 2026-12 退役：`a3f7f14`（袖里乾坤-武将组1，池 129→132 版本 / 87→90 真名）
后它的第二副从「界甘宁【奋威】：`fenwei:seat`」换到「标准甘宁 / 孙茹」，整批不再发
`SELECT_OPTIONS` / `DISTRIBUTE`，旧种子 `14777593171243393873` 一并退役；改锚
`sealed-test-11`（第二副 = 界张辽【突袭】`tuxi:seat`，每个摸牌阶段一次、本次读数 7 次）。
`sealed-test-11` 于 2026-12 再退役（原因不是配将面，是**牌堆**）：doudizhu 票 01 把产品
默认牌堆档位从 `standard_108` 翻到 `standard_ex_160` ⇒ 固定种子的牌堆换了，第二副
（`14897998470341255857`）整批不再发 `SELECT_OPTIONS` / `DISTRIBUTE`（`gaps.total == 0`）；
改锚 `sealed-test-14`（第二副 = 神姜维【天涛】`tiantao:seat`，本次读数 5 次）。

## 4 · 晋级五条件（`verdict`）

| 字段 | 含义 | 判据 |
|---|---|---|
| `cases_green` | D 类用例全绿 | `tests/test_ai_cases.py` 无 failed、无 strict xfail；模块缺失 ⇒ `null` |
| `non_inferior` | 对父版本没变差 | `vs_baseline.ci95[0] ≥ −δ` |
| `anchor_non_inferior` | 对原点基线没变差（防梯子漂移） | `vs_anchor.ci95[0] ≥ −δ` |
| `diff_attributed` | diff 落点 ⊆ 预注册预测 | 给出 `--predicted-kind` 时判 `first_divergence_by_kind ⊆ 预测`；未给 ⇒ `null` |
| `human_decision` | 人类裁定 | 工具恒写 `null`，由人填进台账 |

δ = 该 N 下的噪声底（spec §2.3 / §2.5）：`1.96 · sqrt(2 · 0.25 · 0.408 / N)`，
N = 768 ⇒ **0.0319**（约 3pp）、N = 128 ⇒ 0.078。绝对胜率只打印、不断言，并按身份分报。

## 5 · 版本加载契约（spec §2.6）

旧版**不 vendored**：`git show <tag>:src/sgs/agents/heuristic.py` → 落到 gitignored 的
`runs/ai-versions/<tag>.py` → `importlib` 以独立模块名（`_sgs_ai_version_*`）加载。三条硬断言：

1. 缺 tag / `git show` 失败 ⇒ 点名 ref 的错误，**没有**回退 HEAD 的分支；
2. 副本逐字节等于 `git show` 读到的字节（写完读回再比）；
3. `__file__` 指向 `runs/ai-versions/` 的副本，不指向主树（`.venv` 是 editable，`.pth` 会
   让"以为在打旧版"静默成立）。

冻结基线必须**仍可加载**：`sgs.effects` / `sgs.state` 的公开面若改，旧版加载失败即契约违约。

**权重随版本冻结（票 15）**：除 `heuristic.py` 外再冻结
`src/sgs/agents/weights_data.py`——原始字节落 `runs/ai-versions/<safe>-weights.py`，写完读回
比对 sha256；`LoadedVersion.weights_sha256` / `weights_path` 可进 manifest。ref 里没有这份
文件（08b 结构件 `e4f5a8a` 之前）⇒ **显式空表** + `weights_frozen=False`：不读主树的拟合值，
也不报错。副本的 `from . import weights as weight_policy` 在 `exec_module` 期间解析到
**版本局部代理**（`sgs.agents.weights.local_policy`：冻结的 B 表 + `b_weight_cached` /
`has_fitted_b` / `has_bucketed_b` / `weight` 四个读口；A/C 块不冻结，`weight` 对 A/C 键
显式拒绝），加载完
`sys.modules` 与包属性逐项还原——主树模块一个字段都不改，两版可同进程并存（`quick` 的
candidate / baseline 就是同进程）。权重副本字节不一致 / 行格式坏 / ref 读不到都按 heuristic
同一纪律 `AiVersionError` 点名 ref。

**未知询问类型（票 36）**：副本的选路表是**它那个提交的** `_SCORERS`；引擎后来新增的
`QueryKind` 它没有那一行。三条硬断言一条不动——兼容层只在**加载侧**
（`tools/ai_eval/compat.py`）：`capability_gap_kinds(module)` 读出缺哪几类，
`fail_closed_player_class` 把这些类型的应答换成**该询问下合法**的"放弃 / 空选择"（答案
只从引擎枚举的 `query.legal_actions` 里挑、过 `parse_action`，不自己拼）。选路表完整的
版本零包装（`player_class is raw_player_class`）；这类回答记 `capability_gaps`、**不**进
`errors`。副本字节 / 副本路径 / `__file__` 三条契约与包装无关。

## 6 · 台账

一行一版，**只增不删**。字段：`tag` / `commit` / `engine_ref` / `heuristic_sha256` /
`weights_sha256` / `种子批 sha256` / `deals` / `结果 JSON` / `一句话理由` / `人类裁定`。

| tag | commit | engine_ref | heuristic_sha256 | weights_sha256 | 种子批 sha256 | deals | 结果 JSON | 一句话理由 | 人类裁定 |
|---|---|---|---|---|---|---|---|---|---|
| `ai-v0` | `ae7da0ad72d75c2cad96663a8e78f6fae3921439` | `ae7da0ad72d75c2cad96663a8e78f6fae3921439` | `09a56098ffe98701c8499ee1db60e85cf13b6400ada1d9a894b7a12b231c5bd2` | — | `93ada125f14cfc3bbe41663363eee3b1f3db59f6da4be2e3d2033f42686611cb` | 128（commit 派生） | —（原点，未跑批） | 原点：规则工程开工前的 HEAD（票 11 批量 + 票 12 座位子流已落地，AI 语义未动） | —（原点不裁定） |
| `ai-v1` | `65609d40387e9b54c83ff14aa998d6e9d16cafb0` | `65609d40387e9b54c83ff14aa998d6e9d16cafb0` | `90ad861f387be9399124bb01d2a21b3f255c5abb687a77c80cda5f2aad0dca7a` | — | `29fb76e9d330b4c3a55915e6fec4f44c49e3a3eba378299fa6164d64b327793e` | 768（commit 派生） | `runs/ai-eval-65609d4-capped.json` | D1 无懈目标化（票 18）：`NULLIFY` 按"被取消的牌对目标利 / 害 × 已明关系"宣 / 不宣（嵌套与未登记牌名 `Pass`）。`quick` 59/128 全落 `RESPOND`；`promote` diff 311/768 全落 `RESPOND`，对父版本 `+0.0026`、CI `[-0.0169, 0.0235]`，对 `ai-v0` 同值 | **人类裁定通过**（agent 只记读数；`cases_green=false` 与 767/768 两条见下，不替人接受） |
| `ai-v2` | `c01cbf25327201de300034280dc95be88d779c5c` | `c01cbf25327201de300034280dc95be88d779c5c` | `6d200c6803dfbcfe71aa5b055af182f3106df05f69e90c37906e6962e243f49d` | — | `f294c836a49a27747736b867aefff73e031c7cda10eaf749a72394c744fc7eaa` | 768（commit 派生） | `runs/ai-eval-c01cbf2.json` | D2 斩杀优先（票 19）：`_score_attack` 加"这一下就打死"（`_damage_to >= 目标体力`）的斩杀项，与【酒】的 `_wine_enables_kill` 共用 `_lethal_to` 一条判据；藤甲把普通【杀】挡成 0 时不算，白银狮子只把伤害封在 1（够不够仍看体力）。`quick` 38/128（37 落 `PLAY_PHASE`）；`promote` diff 192/768（183 `PLAY_PHASE` + 9 条下游平分抽签漂移），对父版本 `-0.0065`、CI `[-0.0221, 0.0091]`，对 `ai-v0` `-0.0013`、CI `[-0.0247, 0.0221]`，`errors=0`；`quick` JSON `runs/quick-c01cbf2.json`。**实机 seed=7002**（HEAD `5f2d329`，行为 = 本版）：4 项必验通过（能开局 / AI 应答 / 无非法 / 到终局），**D2 局面未遇上**（按用户裁定不算失败），读数见 `.scratch/ai-light/acceptance.md` §四 | **人类裁定通过（2026-10-30）**：① `cases_green=false` 按"本项 D 用例全绿"解释、② ③ 成立、④ 10 条下游平分抽签漂移按书面说明接受、⑤ 台账理由齐全；缓存下限重取与 tag 先建一并接受（逐条见下） |
| `ai-v3` | `e2e4753464147d1bed51730236b7969c8627eedb` | `e2e4753464147d1bed51730236b7969c8627eedb` | `7768049d4b127f0da63f89349762f15dfc60015e029dd5cafa24312ca439cef4` | — | `e3ff03a0bfacc715b76de6735a785c578e6f019f108fc9b90342392aa2b5b1ce` | 768（commit 派生） | `runs/ai-eval-e2e4753.json` | C1 记牌 P(闪)（票 20）：`_score_attack` 的「0.25 × 手牌数（封顶 1.0）」换成「未知池超几何 P(目标有闪) 导出的期望伤害 + 躲掉也消耗一张【闪】的收益（1.0 分/张）」；档位靠守恒量反推、对不上就关闭记牌回落到旧公式。`quick` 45/128（43 `PLAY_PHASE` + 2 条下游平分抽签漂移）；`promote` diff 283/768（277 `PLAY_PHASE` + 6 条下游漂移），对父版本 `+0.0078`、CI `[-0.0104, 0.0273]`，对 `ai-v0` `+0.013`、CI `[-0.0104, 0.0352]`，`errors=0`；`quick` JSON `runs/quick-e2e4753.json`。**实机 seed=7003**（4 项必验通过；新增 2 条 D 报账——忠臣【决斗】主公后自无懈，进 v2 候选，见 `acceptance.md` §五）。**预注册「中后期更明显」被实测否定**（效果跟手牌厚度走、峰值在早期；见票 20 的 Answer），两处读数偏差（武将牌上的牌 / D2 的一致漂移）也留给人类裁定 | **人类裁定通过（2026-10-30）**：① ② ③ ④ 全部接受（①–③ 用户原话「1~3签字我都确认没问题」；④ 用户原话「确认通过，截至本票没有问题，因为以后票 27 会完善的」——武将牌读取面由票 27 补，D2 一致漂移由反向对齐测试兜） |
| `ai-v4` | `d00badb2e7e853f91b8bd32ad0147cbe0602ed16` | `d00badb2e7e853f91b8bd32ad0147cbe0602ed16` | `e85629b76c2cbb5f0b3596bdd09b304d18958e25a02cefe1baa6d06ec5172b4b` | — | `2ef8d79409584b82b632222dc246772e0aeaa52bcbba81a0cf51fd7ab3b4042e` | 768（commit 派生） | `runs/ai-eval-d00badb.json` | I1 身份保守档（票 21）：敌友从"主公 ↔ 反贼"的 0/1 换成**配比均匀后验**——已亮明身份（本人 / 主公 / 已阵亡 / `identity_visible`）从启发式内的 4~8 人配比字面表里减掉，存活未知座位按人头均分得 `(P(敌), P(友))`，替换约 8 个用点的 0/1（伤害目标 / 火攻 / 座位步三类 / 铁索四条分支 / 无懈宣判 / 濒死救援）；算不出就退回中性的 (0, 0)。内奸语义保留（主公对内奸恒 (0, 0)）。`quick` 61/128（34 `PLAY_PHASE` + 10 `PEACH` + 9 `RESPOND` + 7 `SELECT_OPTION` + 1 条下游平分抽签漂移）；`promote` diff 352/768（216 `PLAY_PHASE` + 62 `PEACH` + 47 `RESPOND` + 22 `SELECT_OPTION` + 5 条下游漂移），对父版本 **+0.0365**、CI **[0.0156, 0.0586]**，对 `ai-v0` **+0.0326**、CI **[0.0026, 0.0612]**，`errors=0`；分身份：忠臣 **+0.1104**（0.1948 → 0.3052）、内奸 +0.0588、主公 +0.0065、反贼 +0.0033；`quick` JSON `runs/quick-d00badb.json`。**8 人局 32 局 sanity**：32/32 跑完、0 非法、32/32 可回放；同阵营伤害 198/703（28.2%）vs `ai-v3` 194/640（30.3%），其中**主公 → 忠臣 53 vs 38（上升）**、忠臣 → 主公 17 vs 32（读数见 `acceptance.md` §六）。**实机 seed=7004**（用户驱动，5p / 160 档）：4 项必验全过（能开局 / AI 应答 / 无非法 / 到终局），人类能看出忠臣护主；新增 1 条 D 报账（档 2 出 scope，见 `acceptance.md` §七） | **人类裁定通过（2026-10-30）**：① ② ③ ④ 全部接受（用户原话「四条口径均通过」），实机 4 项必验全过（原话「必验4条没有问题，全部通过」） |
| `ai-v5` | `3b1fdcaa0946e27d5252dc668fc2098212c960e4` | `3b1fdcaa0946e27d5252dc668fc2098212c960e4` | `76df7a59ac75202db491feba39c6c5f65d187f94454ef34a72d1145b308e549a` | — | `61ebdb9ef9e8bd2ebf68586b6fbeef9b4689560b3cf5a88d42813182fe3172fb` | 768（commit 派生） | `runs/ai-eval-3b1fdca.json` | 武将牌上的牌进 `PlayerView`（票 27）：`PlayerPublic.hero_zone_count`（逐座位公开张数，多区求和）+ `PlayerView.hero_zone_cards`（本人区牌面，宿主可见）——两者 `exclude=True`、记录流 / 47 条金录像逐字节不变；记牌守恒量补 `Σhero_zone_count`、可见面补本人区牌面，【谦逊】放置期间不再关闭（票 20 的偏差 1）。`quick` 0/128；`promote` diff **0/768**（59/768 副出现放置、其中 11 副焦点座位真读到两个新字段——403 条询问 / 19 条含【杀】候选；分值变化没有翻转焦点座位的决策），对父版本 `0.0`、CI `[0.0, 0.0]`，对 `ai-v0` `+0.0482`、CI `[0.0208, 0.0755]`，`errors=0`；`quick` JSON `runs/quick-3b1fdca.json`。本项 D 用例（`tests/test_ai_cases.py` 的两条）全绿；投影 / 守恒单元面另在 `tests/test_queries_views_actions.py` / `tests/test_heuristic_ai.py`；实机 **seed=7006** 4 项必验全过（`.scratch/ai-light/acceptance.md` §九） | **人类裁定通过（2026-10-30）**：①–⑤ 全部签认（用户原话「其它所有需要签认的地方我都签认」）；实机 seed=7006 4 项必验全过（询问=333 / pass=10/133=7.5% / composite=12/17=70.6% / 超时 0），2 条报账——seat2 忠臣对 seat1 主公【兵粮寸断】（v2 #7 既有证据）与借刀次数跨回合（新引擎 bug 票 `w5-borrowed-sword/04`），均不阻塞本版 |
| `ai-v6` | `f6c677ff54759164337624255a8da13748dc4e45` | `f6c677ff54759164337624255a8da13748dc4e45` | `576914b62f75a2deb84e5dc0d4f0629c5a398e409643721191b5ee44a7c1e7d4` | — | `68eebd40d6b8752c400156e973e4d13c3e209f9ff8edabe93f323c87dd80477a` | 768（commit 派生） | `runs/ai-eval-f6c677f.json` | S1 技能表 top3（票 22）：据守 / 贯石斧 / 谦逊三条常量换成「读得出代价」的打分器——据守已翻面 ⇒ 发动（翻回正面、不跳回合）、正面 1 体力 ⇒ Pass；贯石斧**可能的斩杀 ⇒ 恒发动**（击杀不扣牌价），否则 1 点非致命伤害 − 两张最便宜牌的价；谦逊 1 体力且手里有续命牌（闪 / 桃 / 酒）⇒ Pass。`quick` 2/128 全落 `SKILL_ACTIVATION`（2 据守，`results/t22-attrib-quick.txt`：0 条越界）；`promote` diff 20/768 全落 `SKILL_ACTIVATION` （9 斧子 / 9 据守 / 2 谦逊，`results/t22-attrib-promote.txt`：0 条越界），对父版本 `−0.0013`、CI `[-0.0052, 0.0026]`，对 `ai-v0` `+0.0208`、CI `[-0.0078, 0.0482]`，`errors=0`；`quick` JSON `runs/quick-f6c677f.json`。spec 附录 A 的 71 条逐行盘点已回填（68 条保持常量 / 3 条本票修）。**实机 seed=7032**（2026-10-30 用户驱动，5p / 160 档：4 项必验全过；**谦逊 1 体力 + 【闪】**的 Pass 在真局里看到，【贯石斧】那格本局没遇到、按用户裁定不算失败；读数 `询问=393 / pass=16/158(10.1%) / composite=13/15(86.7%) / 超时 0`，`acceptance.md` §十） | **人类裁定通过（2026-10-30）**：7 条口径全部签认（用户原话「7 条口径我全部签任，没有问题」），4 项必验全过（原话「必验4项全部通过没有问题」）；两条实机报账按归口处理、不阻塞本版（① 忠臣对主公出【杀】= spec v2 候选第 7 条的**已知 AI 蠢点**，本局证据 3 次都是「主公是唯一合法【杀】目标」；② 主公杀忠臣后弃置不触发【连营】= 引擎缺口，另开 bug 票 `m2-standard-identity/33`） |

| `ai-v7` | `b098a7732cbbcbc546d78127484fe8485b3f7586` | `b098a7732cbbcbc546d78127484fe8485b3f7586` | `9a45c204d25e9a2ce18c4fe7ed587ad972f713b02469427623d40fb72084187b` | — | `45eee43b44664440af0b8b7a86465ed41893981b06226f8c86b02c5555d40db2` | 768（commit 派生） | `runs/ai-eval-b098a77.json` | C2 记牌批 2（票 23）：`_card_value(None)` 与四处「未知牌 × 1.0」（苦肉 / 界苦肉 / 克己 / 势斩）换成**未知池期望牌价**（档位表逐项加权、装备按槽位价；空池 ⇒ 0.0，记牌关闭 ⇒ 1.0）；单目标、当回合结算的锦囊按**目标手里有【无懈可击】的概率**折成期望（拆 / 顺 / 决斗 / 借刀 / 火攻 / 铁索；零 / 负收益不打折）；斩杀分按 **P(救回)** 折成期望（濒死者自救【桃】/【酒】＋ 它那一侧的【桃】× 关系权重 P(敌)/P(友)）。频率读数（128 副、焦点座位）：单目标锦囊 320 次里 **223 次被折价**（p 中位数 0.071、max 0.413）、斩杀目标 131 个里 **108 个「救得回来」**（p 中位数 0.184、max 0.709）、选牌步 575 次里 **251 次指到无牌面槽**（期望牌价 3.11 而不是 1.0）。`quick` 84/128（52 `PLAY_PHASE` + 30 `SELECT_CARDS` + 1 `DODGE` + 1 `RESPOND`；2 条越界均为下游漂移）；`promote` diff 504/768（341 `PLAY_PHASE` + 145 `SELECT_CARDS` + 5 `SELECT_OPTION` + 4 `DODGE` + 3 `ARRANGE` + 2 `RESPOND` + 2 `PEACH` + 1 `DISCARD` + 1 `SKILL_ACTIVATION`），对父版本 `+0.0078`、CI `[-0.0234, 0.0378]`，对 `ai-v0` `+0.0195`、CI `[-0.0104, 0.0495]`，`errors=0`；分身份：主公 0.0、忠臣 +0.0195、反贼 +0.0033、内奸 +0.0131；**160 档另跑 32 副** diff 19/32（13 `PLAY_PHASE` + 5 `SELECT_CARDS` + 1 `SELECT_OPTION`，`errors=0`）；`quick` JSON `runs/quick-b098a77.json`。**未实机**（批末一局待用户驱动，见下第 8 条） | **人类裁定通过（2026-10-30）**：10 条口径全部签认（用户原话「10条口径全部验收」）+ 实机 4 项必验全过（「必验4项没有问题，全部通过」「实机感受没有问题」）；实机读数 `pass=3/149(2.0%) / composite=24/36(66.7%) / 超时 0`，两条报账（铁索 v2 #10 / 恂恂排列 UI 另开票）均不阻塞本版 |
| `ai-v8` | `0c20bdf78148e73f5a84deb6931196390f37e8b1` | `0c20bdf78148e73f5a84deb6931196390f37e8b1` | `d23255e393adb1e716f9d458c7a345a0068b4c549142b397de240c16030c89e2` | — | `df73659e6eafa8ce95485e8200161dfa90f4c693373248b56c8d345f814ae1ad` | 768（commit 派生） | `runs/ai-eval-0c20bdf.json` | D3 遗计收牌人（票 24）：`yiji:give` 座位步把"给自己"从帮助类的 `+2` 改成 **no-op（0 分）**——这批牌是从牌堆顶亮出来、直接交出去的，交给自己等于没有交出；其余座位仍按 `2·(P(友) − P(敌))`（盟友正、敌人负），已亮明的主公因此严格高于自己 / 敌人（I1 的后验只做幅度）。选牌步不动：收牌人下一步才选，仍按最坏情形只交 1 张。`quick` 3/128、`promote` diff **11/768 全落 `SELECT_OPTION`**（探针逐条核 `skill_id ∈ yiji:give:*`，0 条越界；examples 全是"基线给自己 `seat:0` → 候选给队友 `seat:N`"），对父版本 **0.0**、CI `[-0.0052, 0.0052]`，对 `ai-v0` **+0.0286**、CI `[-0.0026, 0.0612]`，`errors=0`；四个身份 `diff` 全 0.0；`cases` **38/38**（票 14 的 D3 strict xfail 转绿并摘标记）。**实机 seed=7796**（2026-10-31 用户驱动，5p / 160：四必验全过；3 次【遗计】6 次交牌全给已亮明主公 `seat:3`；读数 `询问=502 / pass=21/189(11.1%) / composite=30/33(90.9%) / 超时 0`；批末标准带实机待票 25 后补，见下第 5 条） | **人类裁定通过（2026-10-31）**：四必验全过 + 7 条口径全部签认（用户原话「四必验全通过，所有需要签认的全部通过，没有问题，收口本票」）；D3 语义在真局被覆盖（详见 `.scratch/ai-light/acceptance.md` §十二） |
| `ai-v9` | `8fcd35d0b14cf3801c30fa6f5f8c139747c47dbf` | `8fcd35d0b14cf3801c30fa6f5f8c139747c47dbf` | `9c0ec5aecd036b9ba4939f1fabcee493593f9039e2a3924a9f3542ec5d71db57` | — | `a2376daf477166fc582ed3d04e2eb2771bff800119da83a954af65262e023781` | 768（commit 派生） | `runs/ai-eval-8fcd35d.json` | D4 装备先手窄版（票 25）：装备分不再恒为 `_EQUIP_PLAY_VALUE`——先问「装上之后手里某张【杀】是不是**才**打得死」：是 ⇒ 抬到那条【杀】现在分 + 0.1（`max(2.5, …)`，只买「先后」这一格，不给装备加估值），不是 ⇒ 逐值不变。判据读公开面 + 真实候选：`_lethal_to` 的现视角与「假如装上」的局面副本各问一次，两次是「不斩杀 → 斩杀」才算数；副本走 `_view_wearing`，伤害仍由**同一份** `_damage_to` 算（含**同槽位替换**：古锭刀替下青釭剑后普通【杀】打藤甲重新是 0 点）。**108 档三件相关装备都不在**（古锭刀 / 藤甲 / 白银狮子），故 `quick` **0/128**、`promote` **0/768**（对父版本 **0.0**、CI `[0.0, 0.0]`；对 `ai-v0` **+0.0234**、CI `[-0.0052, 0.0521]`；四个身份 diff 全 0.0；`errors=0`；`cases` **42/42**）；**160 档**（本项判据只在这一档可见）：spec §6.9 的 32 副 **0/32**，诊断扩到 **512 副 = 1/512**（`PLAY_PHASE`，候选=古锭刀、基线=雷杀，`outside_predicted=0`）；频率读数：512 副里 9580 个出牌阶段窗口 / 2969 个含装备候选 / 判据命中 **1** 次且那一次就是最高分。**未实机**（批末一局待用户驱动，见下第 5 条） | **被 superseded（`ai-v10`）**：两轴评审在它上面抓到 ① **B2**——换更短射程的武器会白装一手（已装【麒麟弓】射程 5 换成【古锭刀】射程 2，距离 3 的目标装完掉出候选面）；② **B1**——`spec §6.7 ④` 的判空面（160 档 32 副）是 **0/32**，事后扩到 512 副的 1/512 属事后扩样、不作预注册证据。本行只作历史留存，不作候选 |
| `ai-v10` | `11ac9433be0801ec442d20f47ec912bf03e14f8c` | `11ac9433be0801ec442d20f47ec912bf03e14f8c` | `e1ac64b0cc658fd7d9b733bf7d56b36136d48d9c147b3c806310537686db8336` | — | `2fae6dbc076c8f35d7fcfc8902ddaf4308b0b1d14859e669de62d57c1b338bd8` | 768（commit 派生） | `runs/ai-eval-11ac943.json` | D4 装备先手窄版（票 25，第 2 轮）：装备分不再恒为 `_EQUIP_PLAY_VALUE`——先问「装上之后**候选面里**那张【杀】是不是**才**打得死」：是 ⇒ 抬到那条【杀】现在分 + 0.1（`max(2.5, …)`，只买「先后」这一格）。三条窄面闸门：① **同槽位替换**走 `_view_wearing` + 同一份 `_damage_to`（古锭刀替下青釭剑后普通【杀】打藤甲重新是 0）；② **够得着才算**（`_keeps_reach`：新射程更短 ⇒ 不追加分，堵掉「白装一手」）；③ 装上不改斩杀 / 非武器 / 已经装着同一件 ⇒ 逐值不变。**108 档结构性为空**（古锭刀 / 藤甲 / 白银狮子都不在），`quick` **0/128**、`promote` **0/768**（对父版本 **0.0**、CI `[0.0, 0.0]`；对 `ai-v0` **+0.0964**、CI `[0.0638, 0.1276]`；四个身份 diff 全 0.0；`errors=0`；`cases` **43/43**）。**160 档预注册判空批**（跑之前写死 N 与批，见 `.scratch/ai-light/t25-preregistration.md`）：`standard_ex_160` / **N=2048** / 批 `875cf60787b7cc6bb33ed8a5e97e7754a07fce23ecc715e83d2ca8a1e4b9c80d` ⇒ **3/2048**，全部 `PLAY_PHASE`、候选=古锭刀、基线=杀，`outside_predicted=0`、`errors=0`（只跑这一次、不因结果加 N）；同批预注册的 §6.9 诊断 32 副 **0/32**。**实机 seed=7007**（2026-10-31 用户驱动，5p / 160：四必验全过；**D4 局面未遇上**——整局 AI 只把【古锭刀】用出去 1 次且当时没有合法【杀】目标，纯装备投放；读数 `询问=407 / pass=13/193(6.7%) / composite=18/23(78.3%) / 超时 0`，终局内奸胜 `winners=[4]`，见 `.scratch/ai-light/acceptance.md` §13.1） | **人类裁定通过（2026-10-31）**：四必验全过 + 口径 1–7 全部签认（用户原话「四必验全通过，所有需要签认的全部通过，没有问题，收口本票」）；两条保留判断项（青釭剑用例保留 / `ai-v9` 留库标 superseded）一并签认 |
| `ai-v11` | `f5d23c85708b712b8695cd96691745a5ad207128` | `f5d23c85708b712b8695cd96691745a5ad207128` | `a077a7ca5e4a7463c5bfc344c087edbe228486881495e00fccadfa3c20cdb55e` | — | `b94f9608271e41ed91744b1d832b139c64d41810372857a85a3014c6b1201e54` | 768（commit 派生） | `runs/ai-eval-f5d23c8.json` | **内奸行的局面函数**（票 32；此行是票 36 fail-closed 之后的**重跑读数**，候选 = `HEAD` 而不是 `da702ec`——见下第 1 条）：`_identity_relation` 在 `mine == _RENEGADE` 时不查 `_HOSTILITY`，走 `H = (E[主公侧] − E[反贼侧]) / D`（`D = 存活座位数 − 1`；主公那格加护主护栏 `min(H, 0)`、反贼取反号、内奸 0），未知座位取该行对剩余多重集的期望；返回值仍是 `(max(H,0), max(−H,0))`（14 个调用点 / 读点 / header 零改）。**读数**：`errors=0`、`capability_gaps` 1411（`ai-v10` 776 / `ai-v0` 635 次合法放弃，全是 `SELECT_OPTIONS`）、`incompatible_deals` 74（四臂 22/17/19/16，旧版动作形状落后 ⇒ 从配对退出、不计 errors）、`deals_differing=438/768`、kinds `{PEACH: 17, PLAY_PHASE: 157, RESPOND: 31, SELECT_CARDS: 2, SELECT_OPTION: 14, SELECT_OPTIONS: 15, SKILL_ACTIVATION: 202}`；对父版本 **+0.0508**、CI **[0.0214, 0.0789]**（`non_inferior=true`），对 `ai-v0` **+0.0483**、CI **[0.0161, 0.0792]**（`anchor_non_inferior=true`），`cases=68/68`（`cases_green=true`），`diff_attributed=false`（`SELECT_OPTIONS` 15 条是兼容层替基线放弃的**假分叉**、`SELECT_CARDS` 2 条未进预注册，见下第 3 条）；分身份：主公 +0.0685（52→62/146）/ 忠臣 +0.0795（45→57/151）/ 反贼 +0.0602（154→172/299）/ **内奸 −0.0132（16→14/152）**。历史读数（票 36 之前、候选 `da702ec`、`errors=446`）保留在 `runs/ai-eval-da702ec.json` 与本行旧版本的说明里 | **人类裁定通过（用户 2026-11-20）**：① `errors` 选「先补旧版本 fail-closed 的票再重跑」（票 36，重跑后 `errors=0`）；② 把 `SELECT_OPTION` / `SKILL_ACTIVATION` 补进预注册（用户批准的事后扩样）；③ 接受均势局内奸变保守；④ 接受验收 32 种子批第三次重选种（12 个绑死种子不动、其余 20 个换 168..187）
| `ai-v12` | `5af950456bf26dbb917036c7f1d583f3cb9cccf1` | `5af950456bf26dbb917036c7f1d583f3cb9cccf1` | `bf66d6fcfec3f32ea37ad9d62cbae8db7509f42ab7bc4b6984266c1d00bf9bc3` | — | `93549ef66e90216a24642c561e6fab40d4a2018951f01f9a1d8f0b9e4176fc45` | 768（commit 派生） | `runs/ai-eval-5af9504.json` | **ai-view 票 07 + 票 11**（身份行为后验 + 内奸护主硬 veto）：`_identity_relation` 的未知座位从配比均匀后验换成行为后验边缘（`sgs.agents.identity`，234 局 `ai-v0/ai-v5/ai-v10` 混合表），内奸对主公的敌意牌在存活 > 2 时走 `_LORD_VETO_PENALTY` 硬边界；候选还含票 10 的谦逊选项面修复（引擎侧，不改变身份读点）。**票级**（`cbc8eb0` vs 父 `6277c44`）：`quick` **43/128**（批 `aeba211e4fb4`）全落预注册六类（`PLAY_PHASE` 30 / `RESPOND` 6 / `SELECT_OPTION` 5 / `SKILL_ACTIVATION` 2），`diff_attributed=true`；`promote` **275/768**（批 `c9217a59a4f7`），对父 **+0.0078**、CI **[-0.0117, 0.0273]**，对 `ai-v0` **+0.0975**、CI **[0.0628, 0.1295]**，`errors=0`、`cases=78/78`、`gaps=729`（`ai-v0` 的 `SELECT_OPTIONS` 合法放弃）、`incompatible_deals` 18/17；分身份：主公 +0.0455 / 忠臣 0 / 反贼 −0.0065 / 内奸 +0.0065；`diff_attributed=false`（见下第 2 条）。**版本级**（`HEAD` vs `ai-v11` 台账提交 `f5d23c8…`（仓内无 tag），批 `93549ef66e90`）：diff **575/768**，对基线 **+0.0521**、CI **[0.0208, 0.0821]**，对 `ai-v0` **+0.0691**、CI **[0.0359, 0.1011]**，`errors=0`、`cases=78/78`、`gaps=724`（`ai-v0` 的 `SELECT_OPTIONS`）、`incompatible_deals` 14/12；分身份：主公 −0.0065（52→51/154）/ 忠臣 **+0.0844**（50→63/154）/ 反贼 **+0.0619**（176→195/307）/ 内奸 **+0.0588**（6→15/153）；`diff_attributed=false`（见下第 2 条）。**判据**：δ=0.0319；两级 `vs_baseline.ci95[0]` / `vs_anchor.ci95[0]` 均 ≥ −δ ⇒ `non_inferior=true` / `anchor_non_inferior=true`；`cases_green=true`。**未实机**（本票只做护栏测量；ai-view 实机见 `.scratch/ai-view/acceptance.md` 票 07 / 票 11 两行） | **人类裁定通过（2026-11-25）**：用户在开工窗口选定「接受归因例外，建 `ai-v12` + 台账行」——护栏（非劣）与 `errors=0` / `cases=78/78` 全过；`diff_attributed=false` 的 11 条越界逐条归因为「4 条 `SELECT_OPTIONS` 直读（`_score_seat_option` 的多选形态，预注册漏项）+ 7 条下游平分漂移」，探针 `.scratch/ai-view/t13_attrib.py`，详见票 13 `## Answer` |
| `ai-v13` | `713de401360119f7e2855627f5401bf042c53e83` | `713de401360119f7e2855627f5401bf042c53e83` | `7a9bacb6777b7f4897f386a0b0e152eb9076727ca98f83a516a7fca6b151a1d1` | `576d9e669d3642ecc7573e14c7be0f771731b6bb4b37d5beb87026a871b2e850` | `13c42e7c0b906baddef90c26cf4002c5e3a02bce8a269a11d3dd0d9360917966` | 768（commit 派生） | `runs/ai-eval-08c.json` | **ai-view 08c 成对偏好拟合（行为克隆口径）**：B 族 69 行、λ_B=3e5、S=3.5（fitted 均值 1.0011、最大偏离 +2.07%），A/C 沿用 08b 首轮 4149 行；冻结路径 `src/sgs/agents/weights_data.py`（sha 见 `weights_sha256` 列）。`quick` 114/128、cases 80/80、纯 08c 决策效应 1.02%（32 局直接 diff）；`promote` 对 `ai-v10` **+0.0201**、CI **[-0.0161, 0.0549]**，对 `ai-v0` **+0.0819**、CI **[0.047, 0.1168]**，`errors=0`、`cases_green=true`。按版本加载 weights 的 loader 缺口另票 ai-view 15 | **人类裁定通过（2026-11-26）**：用户批准 08b 按 08c 数值收口并建 `ai-v13` 行；接受长尾一维闭式替代、quick 不补 `--predicted-kind`、`Human` 记不适用（MC-01/02/03 无新增人工项）；版本化 weights 加载按 3A 另票 |
| `ai-v14` | `38e5c4cd767c6fcdfbb854873d3454fc790f7812` | `38e5c4cd767c6fcdfbb854873d3454fc790f7812` | `7a9bacb6777b7f4897f386a0b0e152eb9076727ca98f83a516a7fca6b151a1d1` | `4e567a234162c69183fb2228b7a7c198147a53a620e9ae237501fff9ced9e3cc` | `da02ded81467e1d4bfc02fcf27b93e03fee062250f73705d55fb8309247357a2` | 768（commit 派生） | `runs/ai-eval-t02.json` | **ai-train 票 02 重跑（D4 语义约束，配置 F）**：10k 局、λ_B=1e4、lose_weight=0、ε=0.05；D4 写成硬不等式（margin 0.05），6 配置带约束重跑——D（valid 0.146936）被既有全量门禁的【除疠】用例拒、B（0.146959）被 quantization parity 拒，F（0.147008）全过。B 族 69 行、S=3.5；`quick` differing **12/128**（9.4%，全 `PLAY_PHASE`）、cases 80/80；`promote` diff 88/768（83 `PLAY_PHASE` + 4 `SELECT_CARDS` + 1 `DISCARD`），对 `ai-v13` **+0.0052**、CI **[-0.0026, 0.013]**，对 `ai-v0` **+0.1032**、CI **[0.0714, 0.1362]**，`errors=0`、`gaps=631`、`cases_green=true`；分身份：主公 −0.0065 / 忠臣 +0.0065 / 反贼 +0.0033 / 内奸 +0.0196。**契约**：D4 约束的向量来自测试与训练共用的 `tests/support/positions.py::d4_query`；默认 fit 路径仍逐字节复现 `ai-v13` | **人类裁定通过（2026-11-26）**：用户确认 **「ai-v14 读数通过」**（票 03 选 A；D 红【除疠】/ B 红 quantization parity，F 全过；`promote` 对 `ai-v13` **+0.0052**、CI **[-0.0026, 0.013]** 非劣） |
| `ai-v15` | `1d3896dfa2aeb1fdeeea8e7eac4409b9d64c93b3` | `1d3896dfa2aeb1fdeeea8e7eac4409b9d64c93b3` | `261d38f199f47752f6f237b6cb12a91acfd2de9ddd6655d44f72c67a309286c9` | `a398f489cdfbe328c76fe19ddc80e1efd54824496777074a3d7c211c22d93725` | `08cd5dd5c1a01ad3b2753929d0b4f6010cdd9da960d0ba8d03950bf7e7aef156` | 768（commit 派生） | `runs/ai-eval-1d3896d.json` | **ai-qeval 票 13（D4 公开身份约束）**：D4 语义约束 fixture 扩到公开身份 PvE（2 / 3 / 5 存活，座位 1 = 目标；`敌我关系 5.0` 进约束向量），`semantic_constraints.build("d4")` 按样本键面返回每形状一条（v2 基键：无身份 + 公开身份两条；v3 桶化键：每桶一条），`_D4_ITEMS` 增 `敌我关系`；`fit --constraint d4` 多约束（等式约束 Newton 取全部活跃行）。重拟合 config F：5,154 局 / 2,043,624 询问 / 2,565,221 对（v3 采样去 `u` 转 v2；data sha `e2b124dd…`），B 表 69→93 行、A/C 4149 行不变；落仓 D4 整数 gap 无身份 0.1067 / 公开身份 0.0517（margin 0.05）；sealed-2 两个公开身份考试点与同形状构造回归均先装【古锭刀】。`quick` differing **55/128**（`{DISCARD: 1, DODGE: 1, PLAY_PHASE: 24, SELECT_CARDS: 2, SELECT_OPTION: 6, SELECT_OPTIONS: 1, SKILL_ACTIVATION: 20}`）、`cases=143/143`、`errors=0`、`gaps=0`、`pass_with_options=0.0911`（批 `8521844732d1`；JSON `runs/quick-1d3896d.json`）；`promote` diff **266/768**（`{DISCARD: 1, DODGE: 1, PLAY_PHASE: 117, RESPOND: 2, SELECT_CARDS: 6, SELECT_OPTION: 21, SELECT_OPTIONS: 6, SKILL_ACTIVATION: 112}`），对 `ai-v14` **+0.0156**、CI **[-0.0065, 0.0378]**（`non_inferior=true`），对 `ai-v0` **+0.1028**、CI **[0.0677, 0.1394]**（`anchor_non_inferior=true`），`cases_green=true`、`errors=0`、`gaps=1212`（`ai-v0` 的 `SELECT_OPTIONS` 合法放弃）、`incompatible_deals` 26/21、`pass_with_options=0.094`、`diff_attributed=null`（未给 `--predicted-kind`）；分身份：主公 +0.0325 / 忠臣 +0.0455 / 反贼 +0.0033 / 内奸 −0.0065。**契约**：D4 约束向量仍来自 `tests/support/positions.py::d4_query`；本轮按 v2 基键面拟合（不落 08b 桶化容量表） | **人类裁定通过（2026-12-17）**：用户确认「看到了，现在会先上古锭刀了」并回「确认，签认，可以收口」；接受 D4 两点（公开身份 / 同形状回归）、5,154 局重采 + 配置 F、v2 基键表（不落 08b 桶化容量表）、promote 对 ai-v14 **+0.0156** / CI **[-0.0065, 0.0378]**（非劣）/ 对 ai-v0 **+0.1028**、cases 143/143、errors=0；`--predicted-kind` 未预注册 ⇒ `diff_attributed=null` 一并接受。复核中发现的界典韦【强袭】打队友另落票 14（open、未解），不阻塞本版 |
| `ai-v16` | `46e2c8d15a1db362d08f1613377d71988cc34a80` | `46e2c8d15a1db362d08f1613377d71988cc34a80` | `261d38f199f47752f6f237b6cb12a91acfd2de9ddd6655d44f72c67a309286c9` | `ac67e2b9b288b5dc5c557ebf7d64bb11c926d14ae492f19aae2d630ff0a454d7` | `673b64152c520ff9e0f17d8f1587886c7625bcb1774e21f214b57caa5c479cc4` | 768（commit 派生） | `runs/ai-eval-46e2c8d.json` | **10k 自弈重采 + 配置 F 重拟合（ai-v16 票 01；训练工具两处修补 `542aed4`）**：`sgs_train.fit collect --games 10000 --players 5 --seed-start 90000 --workers 8 --bucket-set alive,phase`（主树 = `ai-v15` 权重；v3 采样 10,000 局 / 3,958,193 询问 / 4,966,885 对 / 109 键，v2 转换 data sha `9889182651470cf0…`）；fit config F（λ_B=1e4 / lose_weight=0 / ε=0.05 / valid_mod=5 / `--constraint d4` / sparse；6 迭代、KKT 0.0266、loss 平台、valid pair log loss 0.13270 / acc 0.85679）；B 表 93→95 行（新增键「摸一张 + 回复转给主公」「没有蓄力点（付不起）」）、61 键值变化、A/C 4,149 行逐字节不变；连续 D4 gap 0.068339 / 0.050000、整数量化 gap 0.070 / 0.050（键「目标数」−1 格修补）；`quick` 批 `dee6046212f6` differing **1/128**（`PLAY_PHASE` 1：seed `11601500686238239246` actor 0 神郭嘉【辉逝】→ 改用牌）、`cases` 143/143、`errors=0`、`gaps=0`、`pass_with_options=0.0702`（JSON `runs/quick-46e2c8d.json`）；`promote` 批 `673b64152c52` diff **22/768**（`{PLAY_PHASE: 21, SELECT_CARDS: 1}`），对 `ai-v15` **+0.0039**、CI **[-0.0013, 0.0104]**（`non_inferior=true`），对 `ai-v0` **+0.1005**、CI **[0.0693, 0.1345]**（`anchor_non_inferior=true`），`cases` 143/143、`cases_green=true`、`errors=0`、`gaps=1038`（`ai-v0` 的 `SELECT_OPTIONS` 合法放弃）、`pass_with_options=0.0684`、`diff_attributed=null`（未给 `--predicted-kind`）；分身份：主公 +0.0130（74→76/154）/ 忠臣 −0.0065（65→64/154）/ 反贼 +0.0065（135→137/307）/ 内奸 0.0（11→11/153）。**训练工具修补**（`542aed4`）：约束牛顿分支在约束不活跃但盒子活跃时补充自由集 Newton（10k 配置 F 第 1 步线搜索 FAIL → 跑通）；整数量化新增 `repair_quantized_constraints`（整数表上按最小系数键挪 ±1 格保住 D4 gap，连续解不动；回归在 `tests/test_ai_train_fit.py`） | **人类裁定通过（2026-12-18）**：用户回「ai-v16 读数通过」——接受 10k 重采 + 配置 F 重拟合、D4 整数 gap 0.070 / 0.050（含键「目标数」−1 格量化修补）、promote 对 `ai-v15` **+0.0039** / CI **[-0.0013, 0.0104]**（非劣）/ 对 `ai-v0` **+0.1005**、cases 143/143、errors=0；`--predicted-kind` 未预注册 ⇒ `diff_attributed=null` 一并接受；本格已注明对 `ai-v15` **未量出显著更强**（CI 跨 0，quick 1/128）。**已打 tag** `ai-v16`（指到 `46e2c8d`）；v16 之后主树还有两笔未命名改动（A 行重寻址 / 空斗地主表，见本节末注） |

- **`weights_sha256` 列** = 该版 `src/sgs/agents/weights_data.py` 的字节摘要（版本加载器
  冻结到 `runs/ai-versions/<safe>-weights.py` 时读回比对的那一个）；`—` = 该版早于 08b
  结构件 `e4f5a8a`，加载为**显式空表**（`LoadedVersion.weights_frozen=False`），不读主树。
  冻结 / 还原 / 失败口径见 §5 的「权重随版本冻结」。
- `ai-v0` 是**原点基线**（spec §2.6）：`promote --anchor ai-v0` 用它防梯子漂移。
- 上表的**种子批**列 = **该版评估所用的批**：`ai-v0` 行是 `derive_batch(ai-v0 commit, 128)`
  的**参考摘要**（`quick` 批大小，没跑过）；`ai-v1` 起每一行是各自 `promote` 实际跑的 768 副
  commit 派生批（`derive_batch(<该版 commit>, 768)`）。各行不可直接比大小，比的是"这一版的
  读数来自哪一批"。
- 后续版本在跑完 `quick` → `promote` → 实机（可选）后追加一行；被接受的 tag 必须能被版本
  加载器加载。实机结论只放指针：`.scratch/ai-light/acceptance.md`。
- **`ai-v16` 之后主树的未命名改动（没有新版本号）**：`bd87fcb6` 把 7 条自书 A 行从
  `TURN_END` / `TURN_START` 重寻址到 `PHASE_FINISH_END` / `TURN_AFTER_END`（改时机之后的死键
  修复，不是重拟合）；`ab144639` 加了空 `DOUDIZHU_ROWS` 表（`ai-v18` 票 01）。因此主树
  `weights_data.py` 此刻不逐字节等于 `ai-v16` 的 `weights_sha256`。**改既有技能的 hook 时机
  前先看这一条**（口径见 `ai-adaptation.md` §3.4）。
- **`ai-v11` 的四条口径说明**（读那一行之前先看这四条；`人类裁定` 栏 = 用户 2026-11-20 **通过**）：
  1. **候选 = `HEAD`（`f5d23c8`），不是 `da702ec`**：`da702ec` 之后票 33（内置内容）与票 35
     （评审修复批）改过 `heuristic.py`，其中票 35 对 `_renegade_*` 只做**等价重构**（探针
     3361/3361 逐对相等），行为不变。重跑的候选因此取 `HEAD`，`engine_ref` 与
     `heuristic_sha256` 都按 HEAD 记；`da702ec` 那一版的读数（`errors=446`）只作历史留存。
  2. **`errors=446` 已在票 36 里消掉，重跑 `errors=0`**：两种旧版本缺口分别处置——
     ① **未知 `QueryKind`**（`SELECT_OPTIONS` / `DISTRIBUTE`）由 `ai_eval.compat` 换成**合法
     放弃**（从该问的候选动作里挑，再过 `parse_action`），计入 `capability_gaps`（本次 1411 次：
     `ai-v10` 776 / `ai-v0` 635，全是 `SELECT_OPTIONS`）；
     ② **动作形状落后**（预发动清单要复合动作、旧版回 `ActivateSkill`）⇒ `IllegalActionError`，
     记 `incompatible_deals`（74 副，四臂 22/17/19/16），从两臂配对退出、**不计 errors**。
     两类都**不动**冻结副本（"逐字节等于 `git show`"的硬断言一条不动）；候选臂（HEAD）的非法
     应答仍算真错误——兼容层不藏 bug。`policy = legal_decline+drop_incompatible`。
  3. **预注册 5 类（用户批准的事后扩样）**：`PEACH` / `RESPOND` / `PLAY_PHASE` +
     `SELECT_OPTION` / `SKILL_ACTIVATION`（后两类是 `_identity_relation` 的**直接读取面**：
     座位步 `_score_seat_option` 与复合发动的座位填写，如英魂 / 好施 / 从谏）。`diff_attributed`
     仍为 `false`：`first_divergence_by_kind` 里还有 `SELECT_OPTIONS` 15 条（**兼容层替基线
     放弃**造成的假分叉，不是候选行为）与 `SELECT_CARDS` 2 条（未登记为直接读取面）——两者都
     不由 agent 自行扩样，留作后续裁定。
  4. **行为面与验收种子**：均势局（5 / 7 人开局三个 H 全 0）内奸没有敌人权重、变保守——重跑
     读数内奸 **−0.0132**（16→14/152；上一批是 −0.0744，两批不同不可直接比），对 `ai-v0` 整梯子
     **+0.0483**、CI `[0.0161, 0.0792]`。验收 32 种子批按仓纪律第三次重选种（判据不放宽；
     M5 / M6 DoD 绑死的 12 个种子一个不动、其余 20 个换 `168..187`，合批 21/32 vs 15/32，
     128 局整批相对优势 0.219）。用户 2026-11-20 **接受**这两条。

- **`ai-view` 票 07（2026-11-24，HEAD，未打 tag）**：`_identity_relation` 的未知座位分支
  从配比均匀后验换成**行为后验边缘**（`sgs.agents.identity`；表 = 234 局
  `ai-v0/ai-v5/ai-v10` 多版本混合，57,050 条窗口观测 + 7,818 条压力事件）⇒ HEAD 的身份局
  决策已变。**尚未打新 tag**：下一版 tag 要先跑 `quick` / `promote`（改动落在
  `PLAY_PHASE` / `PEACH` / `RESPOND` / `SELECT_OPTION` 等关系读取面）并在本表追加一行；
  在那之前 serving = HEAD ≠ `ai-v11`（历史读数；2026-11-25 起 `ai-v12` 已建，读数见
  `ai-v12` 口径说明），版本对照请按 commit 取 HEAD。
  概率读数（不是胜率）：判决批 40 局 / 35,674 座位步上对数损失 0.7967 → **0.7437**
  （−0.0530 nats/座位步）、ECE 0.0402；票面 `## Answer`。

- **`ai-view` 票 11（2026-11-24，提交 `8ef1095`，未打 tag）**：内奸护主**硬 veto**——
  `_renegade_lord_veto_applies` / `_renegade_lord_off_limits`：本人是内奸、存活人数 > 2、
  敌意牌、目标是挑出来的（`ALL_ALIVE*` 不算）、目标含主公 ⇒ `_score_play_phase` 给
  `_LORD_VETO_PENALTY`（与票 01 同一常量）；1v1（只剩主公与内奸）放开，响应窗口不动。
  座位层 `_lord_is_vetoed_target` 同口径，故【酒】/ 装备先手的计划分也不为被 veto 的主公
  那一刀铺垫。**`quick`（baseline = 父提交 `1f1e802`，128 副 commit 派生批
  `8ec7d8c6…`）**：`deals_differing=**13/128**`（`PLAY_PHASE` 12 / `SELECT_CARDS` 1）、
  `errors=0`、`gaps=0`、`cases=78/78`、`pass_with_options=0.0739`，
  **`diff_attributed=false`**（预注册 `PLAY_PHASE`；那条 `SELECT_CARDS` 是下游平分漂移）。
  **逐条归因**（`.scratch/ai-view/attribute_t11_final.py`）：12 条**直接命中**（座位 0 =
  内奸、存活 3–5、基线动作是"敌意牌 × 目标含主公" ⇒ 换目标 / 换牌 / 结束阶段）；1 条
  **下游漂移**（seed `3864777351393203901`：更早的出牌阶段 seq=308 里【决斗】打主公与打
  别家同分，veto 摘掉主公那一路后决胜集合 2 → 1、选中动作未变 ⇒ `randbelow` 位数变化 ⇒
  后续平分抽签错位，第一个动作分叉落在 `SELECT_CARDS`；探针
  `.scratch/ai-view/probe_t11_final_shift.py`）。**parity 按行为改动重录**（5404 → 5529、
  分项自洽 `violations=0`）。**无 `promote` / 无新 tag**：行为面只动内奸的出牌阶段目标取舍，
  `quick` 的 13 条已逐条归因；下一版 tag 由票 07 + 本票一起跑 `quick` / `promote` 后
  追加台账行——**2026-11-25 已完成**（`ai-v12`，`5af9504`，读数见 `ai-v12` 口径说明）。

- **`ai-v12` 的口径说明（2026-11-25；胜率护栏 / 票 13）**：
  1. **两级读数分开读**：票级 = `cbc8eb0`（票 07 提交）对父 `6277c44`，只归因票 07；
     版本级 = `HEAD`（`5af9504`，行为 = `8ef1095`）对上一版台账 `ai-v11` 行所指提交
     `f5d23c8…`（仓内无 tag），是「下一版」的整段读数（覆盖 ai-view 票 01–07、10–12
     的改动；08/09 未开工）。票 13 票面字面写版本级候选 `cbc8eb0`；开工窗口按用户裁定
     改用 `HEAD`——否则票 11 的行为不进下一版 tag，与票 11 台账的「下一版 tag 由
     票 07 + 本票一起」冲突。
  2. **`diff_attributed=false` 的逐条归因**（探针 `.scratch/ai-view/t13_attrib.py`）：
     版本级 11 条越界 = **4 条 `SELECT_OPTIONS` 直读**（`_score_seat_option` 的座位多选
     形态；`_score_select_options` 经 `_option_choice_value` 读同一份 `(P敌, P友)`，
     预注册只列了单选的 `SELECT_OPTION`）+ **7 条下游平分漂移**（`SELECT_CARDS` 4 /
     `DODGE` 2 / `DISCARD` 1：首分叉之前某问的最高分候选数从 2 变 1、选中动作未变 ⇒
     `randbelow` 位数变化）。票级 11 条 = 2 条 `SELECT_OPTIONS` 直读 + 1 条
     `SELECT_OPTIONS` 下游 + 7 条 `SELECT_CARDS` 下游 + 1 条 `DISCARD` 下游。没有未归因
     的行为。**预注册缺口**（`SELECT_OPTIONS`）与「漂移」分开登记，不事后扩样。
  3. **为什么仍建 tag**：票 13 的判据是「非劣」护栏，两级 `non_inferior` /
     `anchor_non_inferior` 都为 true，`errors=0` / `cases=78/78`；`diff_attributed=false`
     只来自预注册漏项与已知平分漂移。用户 2026-11-25 在开工窗口裁定「接受归因例外，建
     `ai-v12` + 台账行」——不是 agent 自行放宽：读数、越界与探针都在票 13 的 `## Answer`。
  4. **版本留存**：`git tag -a ai-v12 5af9504`（annotated）；`git show
     ai-v12:src/sgs/agents/heuristic.py` 的 sha256 = `bf66d6fc…`（台账行一致）；
     `load_version("ai-v12")` 可从 tag 复制到 `runs/ai-versions/ai-v12.py` 并加载
     （三条硬断言见 §5）。**serving = `ai-v12`（`5af9504`）**；台账提交的启发式字节与
     tag 相同（`bf66d6fc…`）。
  5. **能力缺口**：`gaps=729`（票级）/ `724`（版本级）全是 `ai-v0` 的 `SELECT_OPTIONS`
     合法放弃（兼容层）；`incompatible_deals` 是 `ai-v0` 的旧动作形状（预发动清单）导致
     的对局退出。两者都不进 `errors`，也不影响 `vs_baseline` 的 768 对配对。

- **`ai-v1` 的两条口径说明**（读 JSON 前先看这两条；它们也是 §2.3 五条件里两条的**待裁定项**）：
  1. `cases` = **8/9**：工具口径要求"模块里无 failed、无 strict xfail"（§2.3 ① / §2.8），
     而 `tests/test_ai_cases.py` 里仍有 D3【遗计】的 `xfail(strict=True)`（票 24，本票未
     开工）⇒ `verdict.cases_green` 记 `false`。D1 自己的 6 条用例全绿；"本项 D 用例全绿"
     是否算满足 ① 由**人类裁定**，台账不代填。
  2. 结果 JSON 由**带应答上限的同一套库**跑出（`.scratch/ai-light/promote_capped_t18.py`；
     该上限**不写进 JSON**——JSON 只有 `errors=4`）：768 副里恰有 1 颗种子
     （`5667218070898781`）命中一个**既有**的界孙尚香【结姻】空转（`ai-v0` 下同样复现），
     不设上限时 stock 的 `python -m ai_eval promote --deals 768` 永远等这一副。上限触发后
     按工具既有口径记成"该副对局错误、整对退出配对" ⇒ `errors = 4`、**767 对有效配对**
     （768 − 1）。被接受前请按"767/768"读 `non_inferior` / `anchor_non_inferior`。

【人类裁定结果：满足】
- `ai-v1` 的 tag 是为**版本留存**先建的（之后所有票的父版本都能被版本加载器复现）；它不是
  人类签认。人类裁定为"拒绝"时按停手线回退（tag 只增不删，台账追加拒绝理由）。
- **`ai-v2` 的三条口径说明**（**人类裁定通过（2026-10-30）**：三条都按下面的读法接受，记录如下）：
  1. `cases` = **13/14**：同样红在票 24 的 D3【遗计】`xfail(strict=True)`（本票未开工），
     不是 D2；D2 自己的 4 条用例全绿。工具口径（模块里无 xfail）⇒ `cases_green=false`。
     **人类裁定**：按"本项 D 用例全绿"解释 ①，即满足。
  2. `diff_attributed = false`：`quick` 38/128 里 37 条落 `PLAY_PHASE`、1 条落
     `SELECT_CARDS`；`promote` 192/768 里 183 条落 `PLAY_PHASE`、9 条落
     `SELECT_CARDS` / `DISCARD` / `ARRANGE` / `DODGE` / `PEACH` / `RESPOND`。**书面说明（spec
     §2.3）**：这 10 条都是**下游平分抽签漂移**——D2 只改 `_score_attack` 与
     `_wine_enables_kill`（都只在 `PLAY_PHASE` 用），但某个 `PLAY_PHASE` 应答的"平分候选数"
     从 n 变成 1 时，`randbelow(1)` **不取随机数**而 `randbelow(n>1)` 会取（`RandomSource.randbelow`
     的 `bits == 0` 早退）⇒ 该座位后续的平分抽签整体错位；分叉点的动作都是**同一打分器里的同分
     候选**（如两张【杀】/两张【闪】/两个摸闪技）。探针证据：`.scratch/ai-light/probe19_tie2.py`
     （`SELECT_CARDS` 那副：第 88 次 `randbelow` 上界 2 vs 4、第 97 次 1 vs 2、第 115 次
     同界不同值）与 `probe19_promote.py`（9 条逐条列出）。**人类裁定**：按书面说明接受 ④。
  3. 本版还**重取了缓存命中率下限**（`tests/test_engine_cache.py` ⑤，12832/12961 →
     12686/12818，即 0.99005 → 0.98970）：⑤ 读的是真实 AI 对局，命中率随行为面漂；缓存
     实现与键函数未改（键覆盖 ①–④ 绿、miss 129 → 132），判据形态不变（实测值、零余量、
     少 1 命中即红）。**数值确实变低了 0.035 pp**——这是本票唯一一条"数值变差"的判据改动，
     理由与影响面写进票 19 的 `## Answer`。**人类裁定**：接受这次按新行为面的重取。
- `ai-v2` 的 `promote` 是 **stock CLI** 跑的（`errors=0`、768/768 有效配对）：票 18 的
  767/768 那颗【结姻】空转种子已由 `.scratch/jieyin-seat-pool/issues/01-jieyin-seat-pool.md`
  （commit `d2de162`）修掉，本批不再需要应答上限。
- 票 19 的**评审修订**只改了两轴评审点出的注释口径（白银狮子的伤害说法）、把两个 6.5 绑成
  一个名字（`_LETHAL_STRIKE_VALUE = _WINE_LETHAL_VALUE`，行为仍是 6.5）并补了两条测试
  （② 的后半步、0 手牌口径的护栏）：**行为不变**，`ai-v2` 的 heuristic 字节仍按 `c01cbf2`
  读（评估的就是那版）；再往后的票不要把 HEAD 的 sha 与台账行混着读。

【人类裁定结果：满足（ai-v2，2026-10-30）】
- 用户原话「三条我都接受，通过」——点名的三条 = ① `cases_green` 按"本项 D 用例全绿"解释 /
  ④ 10 条下游漂移按书面说明接受 / ③ 缓存下限按新行为面重取。另两条随"通过"一并关闭：
  **tag 先建**（保留、不回退；tag 只增不删）与**"目标 0 手牌"不做硬门**（按 spec §6.1 D2
  的"改什么"实现，第 5 条用例钉住；将来要改硬门另开修正）。
- 结论指针：`.scratch/ai-light/acceptance.md` §四（实机 seed=7002，4 项必验通过、D2 局面未
  遇上）+ `runs/ai-eval-c01cbf2.json`（五条件读数）。
- 封印批名字与摘要也记在这张表下方的说明里（`sealed-1` = `0d9cc40a450f208ddf0711555279104b72498b6581d97d4e6ca0847d324d5127`，1024 副）。

**`ai-v3` 的口径说明（agent 只记读数；①–④ 已由人类签认，见文末裁定块）**：
1. `cases` = **17/18**：红在票 24 的 D3【遗计】`xfail(strict=True)`（本票未开工），不是 C1；
   C1 自己的 2 条 D 用例全绿。工具口径（模块里无 xfail）⇒ `cases_green=false`。与 `ai-v1` /
   `ai-v2` 同一条待裁定项：**按"本项 D 用例全绿"解释五条件①**是否满足，由人类签认。
2. `diff_attributed = false`：`quick` 45/128 里 43 条落 `PLAY_PHASE`、2 条落 `DODGE` /
   `RESPOND`；`promote` 283/768 里 277 条落 `PLAY_PHASE`、6 条落 `SELECT_CARDS` ×2 /
   `SELECT_OPTION` ×2 / `DODGE` / `RESPOND`。**书面说明（spec §2.3）**：这 8 条都是**下游平分
   抽签漂移**——首分叉之前该座位有一个 `PLAY_PHASE` 的平分候选数从 2 变成 1，
   `RandomSource.randbelow(1)` 不取随机数、`randbelow(n>1)` 会取 ⇒ 后续平分抽签整体错位；
   分叉点的动作都是同一打分器里的同价候选（两张同价【杀】/【闪】/响应牌、同一选项面）。探针：
   `.scratch/ai-light/probe20_promote.py`（逐副重算，6 条种子全列）与
   `.scratch/ai-light/probe20_attrib.py`（逐种子核出首分叉前的平分候选数变化）。
3. **预注册「中后期更明显」不成立**：`.scratch/ai-light/probe20_where.py` 对候选侧 128 副的
   每个焦点 `PLAY_PHASE` 同算新 / 旧最高分集合：2123 个决策里 60 个（2.8%）变了偏好；按手牌数
   0–1 张 0%、2–4 张 1%、5 张 5%、6 张 15%、7 张 16%、8 张 18%；按可见【闪】占比 <20% 6%、
   20–40% / 40–60% / ≥60% 各 2%；首分叉 `deck>=70` 33/45。**效果跟手牌厚度走、峰值在早期**，
   不是 spec §6.3 预期的"中后期牌族耗尽 / 手牌变薄"。两种收口（保留 / 调
   `_DODGE_CONSUMED_VALUE` 让开局增益≈0）见票 20 的 Answer——后者是照着预注册调参，未做。
4. **武将牌上的牌**：票面"算进未知池"与 spec §6.3 / D2 的"对不上就关闭（不猜）"不可兼得；本版
   按 spec 落地（有牌上武将牌 ⇒ 守恒量少几张 ⇒ 关闭记牌），影响面与改法见票 20 的 Answer。
5. **D2 的"档位表被改动"只覆盖表自身不自洽**：一致地改表（total 与逐项一起改）运行期看不出
   来，由反向对齐测试兜；登记在票 20 的 Answer「偏差 2」。
6. **评审修正（第二轮）**：本版是 `e2e4753`（不是首版 `7d88b73`）。首版把"躲掉也消耗一张牌"
   的收益写成 1.0 **伤害点**，导致 1 点伤害的期望恒为 1、P(闪) 不进普通【杀】；两轴评审都
   点出这一点后改成**分数**单位（`_DODGE_CONSUMED_VALUE = 1.0` 分/张）并重跑 quick / promote。
   台账的 commit / `heuristic_sha256` / 种子批都按 `e2e4753` 读。
7. **tag 先于人类签认**（票 18 / 19 同先例）；`verdict.human_decision` 仍是 `null`，人签在台账。
   被拒绝时按停手线回退（tag 只增不删，台账追加拒绝理由）。
8. 票 20 还改了 `tests/support/web_client.py` 的火攻 tape 种子（68 → 63，判据未放宽）：C1 改了
   AI 出牌打分后 seed 68 的目标不再被别家拆掉【无懈】、自己把人类火攻无懈掉；按同一判据重扫的
   探针是 `.scratch/ai-light/probe20_fire_seed.py`，理由写在该文件的注释里。

9. **实机（批次末一局，seed 7003，用户驱动）**：4 项必验通过、`崩溃=0 非法=0`、
   `人类超时=0`；读数与报账住 `.scratch/ai-light/acceptance.md` §五。**新增 2 条 D 报账**
   （同一手）：忠臣对已明主公出【决斗】，随后在自己那张【决斗】的 NULLIFY 窗口宣【无懈可击】。
   归因：有目标的牌对已明盟友没有负分 + D1 的 `_nullify_declares` 没有"我是使用者"的判据
   （`RespondQuery` 不带 `source`，属读点缺口）。按 spec §6.8 进 **v2 候选第 7 / 8 条**，
   不在本图开票；实机层不否决本票。

【人类裁定结果（ai-v3，2026-10-30）：满足（①–④ 全部通过）】
- 用户原话「1~3签字我都确认没问题」（2026-10-30）。① `cases_green=false` 按"本项 D 用例
  全绿"解释；② 8 条非 `PLAY_PHASE` 首分叉按**下游平分抽签漂移**的书面说明接受；
  ③ 预注册「中后期更明显」被实测否定后**保留本实现**（不按预注册反向调参）。
- **④ 由人类确认通过**（2026-10-30，用户原话「票 20 第④点我确认通过，截至本票没有问题，
  因为以后票 27 会完善的」）：① 武将牌上的牌走 fail-closed（关闭记牌）而不是票面"算进未知池"
  ——**接受现状**，读取面由 **票 27**（`Blocked by: 21`；张数公开 + 本人牌面，见
  `.scratch/ai-light/issues/27-hero-zone-count-in-view.md`）补齐；② D2 的"档位表被改动"
  运行期只覆盖表自身不自洽——**接受**，一致漂移由反向对齐测试兜。
- tag `ai-v3` 已建（版本留存）；结论指针：票 20 的 `## Answer` + `runs/ai-eval-e2e4753.json`
  + `.scratch/ai-light/acceptance.md` §五（实机 seed=7003）。

- **`ai-v3` 的评审收尾**（`src/sgs/agents/heuristic.py` 的 `_score_attack` docstring 里一处旧
  函数名 `_expected_attack_points` → `_expected_attack_score`）：**行为不变**（纯注释），
  `ai-v3` 的 heuristic 字节仍按 `e2e4753` 读（`7768049d…`），版本加载器加载的也是那版；
  再往后的票不要把 HEAD 的 sha 与台账行混着读。

**`ai-v4` 的口径说明（agent 只记读数；四条已由人类签认，见文末裁定块）**：
1. `cases` = **20/21**：红在票 24 的 D3【遗计】`xfail(strict=True)`（本票未开工），不是 I1；
   I1 自己的 2 条 D 用例（`test_i1_a_dead_loyalist_leaves_the_lord_facing_an_all_enemy_field` /
   `test_i1_the_renegade_keeps_the_lord_off_the_priority_list`）全绿。工具口径（模块里无
   xfail）⇒ `cases_green=false`，与 `ai-v1` / `ai-v2` / `ai-v3` 同一条待裁定项。
2. `diff_attributed = false`：`quick` 61/128 里 1 条落 `DISCARD`、`promote` 352/768 里
   2 条 `DISCARD` + 3 条 `SELECT_CARDS` 不在预注册集合（`SELECT_OPTION` / `PLAY_PHASE` /
   `PEACH` / `RESPOND`）。**书面说明（spec §2.3 ④）**：5 条都是**下游平分抽签漂移**——首分叉
   之前该座位有一条询问的"最高分候选数"变了、**选中的动作没变**（`RandomSource.randbelow(1)`
   不取随机数、`randbelow(n>1)` 会取 ⇒ 后续平分抽签整体错位）。逐条（`probe21_promote.py`
   找种子，`probe21_attrib.py` 逐种子核）：

   | seed | 首分叉 | 首分叉**之前**改变的平分候选数（new/old） | 选中的动作（两边相同） |
   |---|---|---|---|
   | `3314977869622878074` | `SELECT_CARDS@10` | `PLAY_PHASE#5` 1/2 | `card_id 55 → 座位 4` |
   | `4514200405074212640` | `SELECT_CARDS@13` | `SELECT_OPTION#7` 2/1、`#9` 1/4 | `seat:0` / `Pass` |
   | `5114203757752737980` | `DISCARD@83` | `PLAY_PHASE#79` 1/2 | `card_id 88 → 座位 3` |
   | `7913102898836559292` | `SELECT_CARDS@13` | `PLAY_PHASE#10` 1/2 | `card_id 83 → 座位 1` |
   | `11949779806123291935` | `DISCARD@105` | `PLAY_PHASE#65` 1/2 | `card_id 43 → 座位 3` |

   两条 `DISCARD` 的分叉动作本身同价：一条都是"弃两张【闪】"、另一条都是"弃一张【闪】"
   （只是**具体哪张**不同）；三条 `SELECT_CARDS` 是同一批同分牌里 `picks` 的位置不同。
3. **缓存命中率下限按新行为面重取**（`tests/test_engine_cache.py` ⑤，同票 19 的口径）：
   `12643 / 12788 = 0.98866`（上一版 `12686 / 12818 = 0.98970`；缓存实现与键函数一字未动，
   键覆盖 ①–④ 全绿）。数值再降 0.104 pp，理由写进该文件的 docstring 与票 21 的 `## Answer`。
4. **8 人局 32 局 sanity（spec §6.4，只作 sanity、不作晋升主判据）**：32/32 跑完、终局与身份
   胜负一致 32/32、零非法应答、32/32 可回放。唯一的负面读数是**误伤结构变了**：
   `lord → loyalist` 53 次（`ai-v3` 38）、`loyalist → lord` 17 次（`ai-v3` 32）、
   `loyalist → loyalist` 34（32）、`rebel → rebel` 94（92）；总同阵营伤害 198/703 = 28.2%
   （`ai-v3` 194/640 = 30.3%）。这正是 spec §6.4 预判的风险（8 人局主公眼里 5/7 是敌人），
   幅度约 **+0.6 次/局**，交人类裁定（读数住 `.scratch/ai-light/acceptance.md` §六，
   探针 `.scratch/ai-light/probe21_8p.py`）。
5. **夹具随行为面重取（判据未放宽）**：火攻 tape 的"对 AI"那一段 seed 63 → **93**（同一份
   固定脚本、同一组判据，重扫 1–259 的首个命中；探针 `probe20_fire_seed.py`，理由写进
   `tests/support/web_client.py` 的注释）；`tests/support/ui_smoke.mjs` 的 U1-05o2 从
   "固定五个颜色类名"改成**从载荷派生**（申报的类都落到 span 上）——原判据把前端烟测绑在
   **这一局出现了谁发动技能**上，I1 换了走向就抖红；类名闭集与生成仍由 `test_web.py` 的
   叙事契约钉住。
6. **tag 先于人类签认**（票 18 / 19 / 20 同先例）；`verdict.human_decision` 仍是 `null`，
   人签在台账。被拒绝时按停手线回退（tag 只增不删，台账追加拒绝理由）。

- **`ai-v4` 的评审收尾**（`src/sgs/agents/heuristic.py` 的**两处 docstring**：
  `_AI_READ_POINTS["PlayerPublic"]["alive"]` 补上"身份后验的分母"这条新读法；
  `_identity_relation` / `_ally_identities` 把"已亮明档"的口径写准——敌人一侧与票 21 之前
  逐项一致、**盟友一侧按阵营宽一档**（旧 `_is_revealed_ally` 只认主公，今天只有
  `identity_visible` 露牌时才走到））：**行为不变**（纯注释），`ai-v4` 的 heuristic 字节仍按
  `d00badb` 读（`e85629b7…`），版本加载器加载的也是那版；再往后的票不要把 HEAD 的 sha 与
  台账行混着读。同一次评审还补了 `test_the_identity_relation_counts_a_revealed_teammate_as_an_ally`
  与真对局的 `skill` 色断言（`tests/`，不进启发式字节）。

**`ai-v6` 的口径说明（agent 只记读数；待人类签认后回填裁定块）**：

1. **`cases_green=false` 只因票 24 的 D3 xfail**（`test_yiji_gives_to_the_revealed_lord_not_self_or_enemy`）：
   与 `ai-v1`–`ai-v5` 同一条待裁定项——按"本项 D 用例全绿"解释五条件①（35/36：唯一 xfail 是票 24；
   本项 3 条先红后绿 + 7 条护栏 + 1 条夹具自检全绿）。
2. **贯石斧的两条判据**：① **斩杀恒发动**（不扣牌价）——票面验收写的是「目标 1 体力 ⇒ 发动」，
   没有给斩杀加成本条件，与 D2 斩杀项同口径；② **可能目标集合**（`_salvage_targets`）=
   存活的非自己座位里 `P(友) < 1` 的那些（**不是已亮明盟友**）：未知 / 中立都算，已亮明盟友不算。
   `SkillActivationQuery` 不带目标，故任一"可能的目标"是 1 体力就按斩杀计价——比"永不发动"
   接近牌面（这一刀已经打出去了）、比"任意局面都发动"保守；不补历史字段（ADR-011 的读点纪律）。
   **补记（`ai-view` 票 06/07，2026-11-24）**：这句话只记 `ai-v6` 当时的读法，**不得**据它论证
   "行为推断不可能"——历史已经经 `PlayerView.public_history`（`exclude=True` 的预登记字段）
   授予，仍在本读点之内；票 07 的身份行为后验就是它的第一个读方（`06:269-273`）。
   20 条 promote 首分叉里 9 条是这条（父版本「弃两张发动」→ 候选「Pass」）。
3. **据守「已翻面」格用构造询问**：引擎里唯一的翻面来源就是据守自己，而背面朝上的角色在
   回合开始前必被翻回正面并跳过整个回合（规则集 13.2 / `Engine._turn_before_start`）⇒ 真实对局
   走不到"自己回合的结束阶段还翻着面"。用例用真投影（`project`）+ 真询问模型 + 真打分器构造；
   这是**防御性分支**，留给日后的第二个翻面来源。
4. **谦逊的续命牌闭集含【桃】/【酒】**（票面只点名【闪】）：同一条语义的成员——1 体力时扣上
   武将牌就用不出来；杀 / 无懈不算（救不了 1 体力时的命）。已有用例钉【桃】那一格。
5. **频率列的口径**：spec 附录 A 的 48 局诊断按候选重读（同协议、不同 AI 版本）；票 10 的旧数
   （据守 23 / 贯石斧 5 / 谦逊 10）只作"当时排序"的留档。`0/0` 的读法见附录 A 的口径段
   （候选注入 / 转化 / 改判类没有"是否发动"询问）。
6. **未实机**：按 spec §6.9「实机按批次末」，本票是第二批中间项（I1 → **S1** → C2），故台账
   写"未实机（批末补）"——排程，不是跳过判据。
7. **两轴评审的行为修正（绿提交重做过一次）**：`code-review` 的 Standards / Spec 两轴发现
   3 处行为偏差（斧子斩杀被成本条件收紧、可能目标集合比文档窄、谦逊闭集无测试）与 6 处记账面
   问题；修正后**重做绿提交**（首轮绿提交被替换，最终绿提交 `f6c677f`，`tag ai-v6` 指向它），
   quick / promote / 频率 / 归因全部按新提交重跑。修正清单见票 22 的 `## Answer`
   「两轴评审的处置」。

【人类裁定结果（ai-v6，2026-10-30）：通过（7 条口径全部签认 + 实机 4 项必验全过）】

- 用户原话：「必验4项全部通过没有问题」（能开局 / AI 应答 / 零非法 / 到终局），
  「7 条口径我全部签任，没有问题」——①`cases_green` 的解释、②斧子的「可能目标集合」读法、
  ③击杀不扣牌价、④据守「已翻面」格用构造询问、⑤谦逊续命牌闭集含【桃】/【酒】、
  ⑥频率列按候选重读、⑦未实机（本局补上）——**全部签认**。
- **实机读数**（`ai_eval live --run 7032-5p-20261030-172231 --runs-dir .scratch/ai-light/runs`）：

  ```text
  实机 seed=7032 5p identity 160 人类=seat0(反贼) 终局=反贼胜 获胜者=[0,1]
  询问=393 AI漏动作 pass=16/158(10.1%) composite=13/15(86.7%) 人类超时=0
  ```

- **本票语义的观察**：谦逊（座位 3 界陆逊）在 1 体力且手里有【闪】时 **Pass**、其余情况正常
  发动——与 3 条 D 用例同向；【贯石斧】本局没遇到（座位 1 起始手牌有斧子，但她的【杀】没被
  【闪】抵消过），按用户裁定不算失败。
- **报账 1（已知 AI 蠢点，spec v2 候选第 7 条，不阻塞）**：忠臣（座位 4）对主公（座位 3）
  出【杀】三次（seq 1395 / 2680 / 3005）。三次都是**主公为唯一合法【杀】目标**（座位 0 有
  【的卢】+【赤兔】、座位 1/2 超出范围）；根因是 I1 的既有口径「打盟友没有额外惩罚」。
  正好落在 v2 候选第 7 条已写的 D 谓词上，本局把证据从 seed=7003 扩到 7032。
- **报账 2（引擎缺口，另开 bug 票 `m2-standard-identity/33`，不阻塞）**：主公杀死忠臣后弃置
  所有牌，但主公是界陆逊时**没有触发【连营】**（seq 3245/3246 搬走手牌与装备，之后无
  `lianying` 询问；同一局其余九次"失去最后手牌"都正常发问）。根因：
  `_lord_discards_everything` / `discard_dead_cards` 直接调 `move_card`、不派发 `MOVE_AFTER`
  ——`Engine.move_card` 的 docstring 已登记为票 07 §范围外的**已知缺口**。与票 22 的三条技能
  语义无关，已按实机报账开票。
- 结论指针：票 22 的 `## Answer` + `runs/ai-eval-f6c677f.json` + `.scratch/ai-light/acceptance.md`
  §十（实机读数与两条报账的逐条归因）。

**`ai-v7` 的口径说明（agent 只记读数；待人类签认后回填裁定块）**：

1. **`cases_green=false` 只因票 24 的 D3 xfail**（`test_yiji_gives_to_the_revealed_lord_not_self_or_enemy`）：
   与 `ai-v1`–`ai-v6` 同一条待裁定项——按"本项 D 用例全绿"解释五条件①（35/36：唯一 xfail 是票 24；
   C2 本项 8 条单元用例 + 1 条牌价覆盖门全绿）。
2. **三条判据的落地与读法**（本票最需要签认的一条）：
   - **未知牌**：`_unknown_card_expectation` = 未知池**逐牌名剩余张数 × 牌价**的加权平均；
     牌价 = 明写价 → 【杀】族价 → **装备槽位价**（`_POOL_EQUIPMENT_SLOTS` 字面表）→ 未登记的
     锦囊价。落点 = `_card_value(None, view=...)`（没有牌面的选牌槽）+ 四处"未知牌 × 1.0"的
     技能打分器（苦肉 / 界苦肉 / 克己 / 势斩）。**空池 ⇒ 0.0**（票面明写不许回魔数 1.0）；
     **记牌关闭 ⇒ 1.0**（回到票 23 之前）。
   - **【无懈可击】（锦囊目标）**：`_nullification_probability`（目标手里至少一张的超几何）+
     `_expected_trick_score` = `value × (1 − p) + 1.0 × p`（被取消也消耗对方一张牌）；
     **零 / 负收益的锦囊不打折**（给零收益的【铁索】一个正的补偿价，等于教 AI 为钓无懈白打
     一张牌）。**只数目标本人**：宽口径（盟友 × 关系权重）整版试过并**回退**（见第 9 条）。
     只对**单目标、当回合结算**的锦囊生效；多目标与延时锦囊保持常量分。
   - **【桃】（濒死 / 救援）**：`_rescue_probability` = 濒死者**自己**的【桃】/【酒】＋
     **它那一侧其他座位**的【桃】× **关系权重**（`_side_willingness`：用我对两席的
     `(P(敌), P(友))` 推"它那一侧"；**我自己不算**——我不会去救我刚要杀的人）。落点 =
     `_score_attack` 的斩杀项（`_expected_lethal_score`）。
3. **关系权重落在哪一侧**：票面写「无懈：锦囊目标的期望。关系权重用 `P(敌)` / `P(友)`」——
   本版的关系权重落在**救援**一侧；无懈一侧按目标本人收窄（第 9 条记录了宽口径的实测与回退）。
   这一条（无懈侧收窄）是**需要签认的读法**，不是漏做。
4. **边界（不是漏做）**：① **贯石斧的斩杀判据不折桃**（`_AXE_KILL_VALUE`；ai-v6 的裁定是
   "击杀恒发动、不扣牌价"，本票"一次只改一个量"）；② 【桃】top-off / 给濒死盟友留牌不在本票
   （spec 的 v2 候选）；③ 多目标 / 延时锦囊的无懈期望不打折。
5. **`diff_attributed = false` 的书面说明（spec §2.3 ④）**：预注册集合 = spec §6.1 C2 的四个
   （`PLAY_PHASE` / `DISCARD` / `SELECT_CARDS` / `PEACH`）**＋ `SKILL_ACTIVATION`**。越界 16 条
   （`quick` 2 + `promote` 14）**全部**是票 19–22 记过的**下游平分抽签漂移**——首分叉**之前**
   该座位有一条询问的"最高分候选数"变了、**选中的动作没变**（`randbelow(1)` 不取随机数、
   `randbelow(n>1)` 会取 ⇒ 后续平分抽签整体错位）。探针
   `.scratch/ai-light/probe23_drift.py` 对 14 条 promote 种子逐条核（`unexplained=0`；
   `quick` 那 2 条是同一批种子的子集）：逐条形态见下表（"首分叉之前改变的平分候选数"）。

   | seed | 首分叉 | 首分叉之前改变的平分候选数（new/old） |
   |---|---|---|
   | `1993754648812739176` | `DODGE@54` | `PLAY_PHASE#42` 1/4 |
   | `2669738819577465331` | `DODGE@49` | `PLAY_PHASE#24` 2/3 |
   | `3026004556264303857` | `ARRANGE@40` | `PLAY_PHASE#3` 3/4、`#27` 4/5、`SELECT_CARDS#30` 1/2 |
   | `3705237532806593554` | `SELECT_OPTION@9`（`jie_jizhi:limit`） | `PLAY_PHASE#7` 1/4 |
   | `5457887703985276578` | `DODGE@26` | `PLAY_PHASE#18` 1/2、`#21` 2/3 |
   | `7893805329013966869` | `ARRANGE@44` | `PLAY_PHASE#32` 2/4、`SELECT_CARDS#34` 1/2 |
   | `8957941052003042385` | `SELECT_OPTION@24`（`fanjian:choice`） | `PLAY_PHASE#16` 1/4 |
   | `11808867467746528712` | `SELECT_OPTION@54`（`yijue:heal`） | `PLAY_PHASE#28` 1/4 |
   | `12555397892655255475` | `SELECT_OPTION@53`（`lianying:seat:0`） | `PLAY_PHASE#33` 2/4、`SELECT_CARDS#37` 1/2 |
   | `12901108034294625984` | `RESPOND@13` | `PLAY_PHASE#3` 1/2 |
   | `13728138323678028576` | `ARRANGE@85` | `PLAY_PHASE#74` 1/2 |
   | `15363649856517724370` | `SELECT_OPTION@29`（`fenwei:0`） | `PLAY_PHASE#16` 1/3 |
   | `17385976979338922382` | `RESPOND@45` | `PLAY_PHASE#35` 1/2 |
   | `17975530960331571698` | `DODGE@80` | `SELECT_CARDS#56` 1/2 |

   两条 `SELECT_OPTION` 的分叉动作本身同价（`jie_jizhi:limit` = 弃 / 不弃判定牌；`fanjian:choice`
   = 花色四选一，四条分支期望相同）；`ARRANGE` 是同一组牌的排列（置顶 / 置底的分割点相同）。
   `.scratch/ai-light/probe23_attrib.py --deals 768` 的 `by_kind` / 越界数 / 种子批 sha256 与
   promote 的结果 JSON **逐项相等**（504 副、14 条越界、批 `45eee43b4466`）。
6. **缓存命中率下限按新行为面重取**（`tests/test_engine_cache.py` ⑤，同票 19 / 21 的口径）：
   `14540 / 14734 = 0.98683`（上一条 `12643 / 12788 = 0.98866`；缓存实现与键函数一字未动，
   键覆盖 ①–④ 全绿）。调用数 12788 → **14734**（同种子下对局走向不同、更长），命中率再降
   **0.183 pp**；判据形态不变（实测值、零余量、少 1 次命中即红）。
7. **夹具重取（判据未放宽）**：`tests/test_all_ai_games.py` 的界魏 B 覆盖种子 `ACCEPTANCE_SEEDS[2]`
   （138）→ `ACCEPTANCE_SEEDS[3]`（139）——138 这一局不再发动界【天妒】。扫描器
   `.scratch/ai-light/seed_scan_t23.py` 逐局核"四条技能都真的发动"，判据仍是**四条都要发动**。
8. **未实机**：C2 是第二批的**末项**（spec §6.2：I1 → S1 → C2），按 §5.6「按批次末跑一局」本版
   应补一局实机；由用户驱动（配方 `docs/agents/acceptance-ai.md`，实机带 7001–7099 轮换到
   **7033**），结论回填 `.scratch/ai-light/acceptance.md` §十一 与本节裁定块。**不阻塞**本行的
   读数与五条件，但**阻塞**"本版已验收"的结论。
9. **第二轮（宽口径无懈）试过并回退——按 spec §6.7 的停手线**：宽口径把"目标那一侧"整版接进
   无懈期望（盟友 × 关系权重，与救援同一台机器），提交 `4eaa439` 上 `promote` 768 副对父版本
   **−0.0143**、CI `[-0.0456, 0.0143]`（CI 下界低于 δ=0.0319）⇒ `non_inferior=false`，
   **按停手线回退到"只数目标本人"**（`runs/ai-eval-4eaa439.json` 留档）。同期保留的修正：
   ① **零 / 负收益锦囊不打折**（评审自纠：别教 AI 为钓无懈白打一张牌）；
   ② **`_side_willingness` 排除我自己**（我不会救我刚要杀的人——这一条同时修掉了宽口径下
   "我的【桃】把自己算成救援者"的错账）；③ 装备按**槽位价**计价 + 每个档位牌名必须有登记价的
   覆盖门。**`heuristic_sha256` 与所有读数按 `b098a77` 读**，`4eaa439` 不是本版。
10. **tag 先于人类签认**（票 18–22 同先例）；`verdict.human_decision` 仍是 `null`，人签在台账。
   被拒绝时按停手线回退（tag 只增不删，台账追加拒绝理由）。

【人类裁定结果（ai-v7，2026-10-30）：通过（10 条口径全部签认 + 实机 4 项必验全过）】

- 用户原话：「必验4项没有问题，全部通过」「实机感受没有问题」「10条口径全部验收」——
  ①`cases_green=false` 的解释（口径 1）、②三条判据的落地与读法（口径 2）、
  ③关系权重落在救援一侧、无懈侧收窄（口径 3）、④边界：斧子不折桃 / 多目标与延时锦囊不打折
  （口径 4）、⑤16 条越界首分叉 = 下游平分抽签漂移（口径 5）、⑥缓存下限重取
  （口径 6）、⑦界魏 B 覆盖种子 138 → 139（口径 7）、⑧未实机（本局已补，口径 8）、
  ⑨**第二轮宽口径无懈试过并回退**（口径 9）、⑩tag 先于签认（口径 10）——**全部签认**。
- **实机读数**（`ai_eval live --run 7033-5p-20261030-204425 --runs-dir .scratch/ai-light/runs`）：

  ```text
  实机 seed=7033 5p identity 160 人类=seat0(反贼) 终局=内奸胜 获胜者=[3]
  询问=330 AI漏动作 pass=3/149(2.0%) composite=24/36(66.7%) 人类超时=0
  ```

- **报账 1（AI 蠢点，spec v2 候选 #10，不阻塞）**：终局单挑时大乔把【铁索连环】只指向界吕布
  一人（没有第二个横置角色 ⇒ 这次使用只花掉一张牌）。已登记 v2 候选 #10（附"真判据 = 横置链上
  的其他存活座位数 == 0"的重裁提醒）。
- **报账 2（UI bug，另开票，不阻塞）**：排列面（界李典【恂恂】固定 2+2）上下两行锁死、不能拖动
  交换；根因 = `tools/sgs_web/static/arrange.js:arrangeMoveTo` 对固定切分拒绝跨行移动。
  新票：`.scratch/arrange-swap/issues/01-arrange-cross-row-swap.md`（用户手动启用）。
- 结论指针：票 23 的 `## Answer` + `runs/ai-eval-b098a77.json` + `.scratch/ai-light/acceptance.md`
  §十一（实机读数与两条报账的逐条归因）。
- `tag ai-v7` 已建；`verdict.human_decision` 仍是 `null`（工具恒写 null，人签在本块）。

**`ai-v8` 的口径说明（已签认；裁定块见下）**：

1. **`cases_green=true`（38/38）**：票 14 的 D3 strict xfail 已转绿并摘标记——ai-v1–ai-v7
   口径里那条"唯一 xfail 是票 24"到此消失；D1 / D2 / C1 / C1b 各条仍全绿。
2. **`diff_attributed=true`（预注册 `SELECT_OPTION`）**：`quick` 3/128、`promote` 11/768，
   **全部**首分叉是 `SELECT_OPTION`；归因探针 `.scratch/ai-light/probe24_attrib.py` 逐条核
   `skill_id = yiji:give:0:0 / 0:1`（`outside_predicted=0`、`errors=0`）。promote 的 5 条
   examples 全是"基线给自己 `seat:0` → 候选给队友 `seat:N`"；Spec 轴预写的"下游平分抽签
   漂移"风险本批**没有发生**（同分候选数的变化没有外溢到别的询问类型）。
3. **胜率**：对父版本 **0.0**（CI `[-0.0052, 0.0052]`）、对 `ai-v0` **+0.0286**（CI
   `[-0.0026, 0.0612]`）；四个身份的 `diff` 全 0.0。低频窄面（11/768）符合预期，
   **不宣称变强**。
4. **不是空 diff**：spec §6.7 ④ 对低频率项要求看 768 副的逐项命中——本版 11 副命中
   【遗计】收牌人步，`quick` 3 副也全是这一步；不在 128 副上判空。
5. **实机已补（定向，2026-10-31）**：seed=7796 / 5p / 160 / 人类座位 0（内奸，实际沿用
   缺省；原配方写座位 3 主公）；四必验全过，3 次【遗计】的 6 次 `yiji:give` 全给已亮明主公
   `seat:3`（没有一次给自己 / 反贼）；读数见下裁定块。批末标准实机（7001–7099 带）仍按
   spec §5.6 在票 25 之后补。
6. **评审修订**（commit `6464463`，只动 `tests/test_ai_cases.py`）：夹具复用收口
   （`_yiji_engine` / `_yiji_pending`）、过期 docstring、选牌步措辞按 Spec 轴纠成"结果口径"；
   **`heuristic_sha256` 与所有读数仍按 `0c20bdf` 读**（字节未变）。
7. **tag 先于人类签认**（票 18–23 同先例）：`tag ai-v8` 在本行签认前已建（版本留存，
   不是签认）；2026-10-31 已签认，tag 不回退。被拒绝时按停手线回退（tag 只增不删，台账
   追加拒绝理由）。

【人类裁定结果（ai-v8，2026-10-31）：通过（7 条口径 + 四必验全过）】

- 用户原话：「四必验全通过，所有需要签认的全部通过，没有问题，收口本票」——四必验 = 能开局 /
  AI 应答 / 零非法 / 到终局；口径 1–7 全部签认。
- **实机读数**（`ai_eval live --run 7796-5p-20261031-004735 --runs-dir .scratch/ai-light/runs`）：

  ```text
  实机 seed=7796 5p identity 160 人类=seat0(内奸) 终局=内奸胜 获胜者=[0]
  询问=502 AI漏动作 pass=21/189(11.1%) composite=30/33(90.9%) 人类超时=0
  ```

- **D3 语义在真局被覆盖**：3 次【遗计】（`SkillActivation` seq 474 / 678 / 1337），6 次
  `yiji:give`（seq 478 / 484 / 682 / 688 / 1341 / 1347）**全部 `seat:3`（已亮明主公）**；
  没有一次给自己 `seat:4` 或反贼。6 张牌都是 `deck → 座位 3 手牌`（火杀♥10、杀♠10、
  爪黄飞电♥13、青釭剑♠6、雌雄双股剑♠2、杀♠8），郭嘉手牌不涨。
- **偏差登记**：定向配方原写人类座位 3（主公）；实际沿用缺省座位 0（内奸）。不影响 D3
  判定——郭嘉的收牌人打分只读"主公已亮明"，真局 3 次触发全给主公；赛前同种子的
  "人=主公"探针里 ai-v7 两次给自己、HEAD 两次给主公，作为反面对照。
- 结论指针：`.scratch/ai-light/acceptance.md` §十二 + 票 24 的 `## Answer`。
- 批末标准实机（7001–7099 带）仍待票 25 之后补；本局是 D3 的定向实机。

**`ai-v9` 的口径说明（⑉ 已被 `ai-v10` 取代，只作历史留存）**：

> **作废说明（2026-10-31，评审后）**：两轴评审在本版上抓到 B2（换短射程的武器会白装一手）
> 与 B1（160 档 32 副 0/32；事后把 N 扩到 512 的 1/512 不算预注册证据）⇒ 修好的候选是
> `ai-v10`（`11ac943`）。下面 1–6 条只描述本版当时的读数与口径，**不再作候选依据**。

1. **`cases_green=true`（42/42）**：票 25 先红的 `test_d4_equips_the_scimitar_before_the_
   lethal_slash_it_unlocks` 已转绿并摘标记（先红提交 `0d21280`、绿提交 `8fcd35d`）。
   本版不再有 xfail（逐票条数是脆的口径，这里只记总数与「无 xfail」这个事实）。
2. **`diff_attributed=true`（预注册 `PLAY_PHASE`），108 档的 diff 是空的**：
   本项的三件相关装备**都不在 108 档**（古锭刀 / 藤甲 / 白银狮子是军争牌）——`_damage_to`
   在 108 里读不到任何"D4 武器 → 伤害"的效果，故装备分逐值不变。`quick` **0/128**、
   `promote` **0/768** 是**结构性**结果，不是"没到决策面"：108 档的频率探针
   （`.scratch/ai-light/probe25_quick_freq.py --deck standard_108 --deals 128`）数到
   2178 个出牌阶段窗口 / 849 个含装备候选 / 判据命中 **0** 次。
3. **160 档是本项唯一的可见面**（spec §6.9「160 档另跑 32 副 quick」）：32 副 **0/32**；
   诊断扩到 **512 副 = 1/512**（`.scratch/ai-light/probe25_diff.py --deck standard_ex_160
   --deals 512`），首分叉 `PLAY_PHASE`、候选=**古锭刀**、基线=**雷杀**，
   `outside_predicted=0`、`errors=0`，批 `3838d910e242…`。频率同批：
   9580 个出牌阶段窗口 / 2969 个含装备候选 / 判据命中 **1** 次、**那一次就是最高分**
   （`decided=1`）——"判据到达即改变选择"，只是这个局面在 160 档里约 **1/3000 个装备窗口**。
   这个 1/512 与 1/3000 的密度写在这里，**不宣称变强**（spec §6.7 ④ 的低频口径）。
4. **胜率（护栏）**：对父版本 **0.0**（CI `[0.0, 0.0]`，逐副完全等值——108 档不可能分叉）、
   对 `ai-v0` **+0.0234**（CI `[-0.0052, 0.0521]`，与 `ai-v8` 的 +0.0286 同带）；四个身份的
   `diff` 全 0.0。`non_inferior` / `anchor_non_inferior` / `errors=0`。
5. **批末标准实机（7001–7099 带）仍待用户驱动**（spec §5.6：按批次末一局，票 24 的定向
   实机已补、这一局才是本批的标准局）。D4 的判据在 n=1 的实机上**基本看不到**（1/512 的
   密度，且古锭刀还要落在人类局的 AI 手里），故本局的作用是**护栏**（崩溃 / 非法动作 /
   漏动作），不是"看到先装后杀"。配方见 `.scratch/ai-light/acceptance.md` §十三。
6. **tag 先于人类签认**（票 18–24 同先例）：`tag ai-v9` 在签认前已建（版本留存，不是签认）；
   被拒绝时按停手线回退（tag 只增不删，台账追加拒绝理由）。

**`ai-v10` 的口径说明（已签认；裁定块见下）**：

1. **`cases_green=true`（43/43）**：票 25 的先红用例 `0d21280` → 绿 `8fcd35d`；第 2 轮补
   **B2 的回归** `test_d4_does_not_swap_to_a_shorter_weapon_for_a_target_it_would_lose`
   （修复前红、修复后绿）⇒ 43 条、**无 xfail**。
2. **`diff_attributed=true`（预注册 `PLAY_PHASE`），108 档的 diff 是空的**：本项相关的三件
   装备（古锭刀 / 藤甲 / 白银狮子）**都不在 108 档**，青釭剑在 108 里也没有可无视的防具 ⇒
   `_damage_to` 读不到任何 D4 效果、装备分逐值不变。`quick` **0/128**、`promote` **0/768**
   是**结构性**结果：108 档频率探针（`.scratch/ai-light/probe25_quick_freq.py --deck
   standard_108 --deals 128`）数到 2142 个出牌阶段窗口 / 808 个含装备候选 / 判据命中 **0**。
3. **160 档用的是预注册批（第 2 轮的核心）**：spec §6.7 ④ 要求「diff 为空 ⇒ 拒」，而 §6.9
   指定的诊断面只有 32 副（本版 **0/32**，批 `32ba8b24`）——32 副对 1/500 量级的局面没有
   判空力。故第 2 轮在**跑之前**把判空批写死：候选 `11ac943` / `standard_ex_160` /
   **N=2048** / 批 `875cf60787b7cc6bb33ed8a5e97e7754a07fce23ecc715e83d2ca8a1e4b9c80d`
   （全文见 `.scratch/ai-light/t25-preregistration.md`，含「0 命中 ⇒ 拒」的判据与 N 的依据：
   密度 ≈1/512 副 ⇒ 2048 副里 0 次的概率 < 2%）。结果 **3/2048**，全部 `PLAY_PHASE`、
   候选=**古锭刀**、基线=**杀**，`outside_predicted=0`、`errors=0`。**只跑这一次、不因结果
   加 N。** 这是本版与 `ai-v9` 的区别：同一套判据，但 N 与批在跑之前就定了，且种子由本提交
   派生（§2.4 A：我看不到这批）。
4. **胜率（护栏）**：对父版本 **0.0**（CI `[0.0, 0.0]`，逐副完全等值）、对 `ai-v0`
   **+0.0964**（CI `[0.0638, 0.1276]`，下界远高于 −δ）；四个身份的 `diff` 全 0.0；
   `non_inferior` / `anchor_non_inferior` / `errors=0`。
5. **批末标准实机已补（2026-10-31 用户驱动，seed=7007，5p / 160）**：四必验全过
   （能开局 / 407 询问对 407 行动 / `accepted=false` **0** 条 / `game_end` 落盘）；读数
   `询问=407 / pass=13/193(6.7%) / composite=18/23(78.3%) / 超时 0`，终局内奸胜。
   **D4 局面未遇上**：整局 AI 只把【古锭刀】用出去 1 次（query seq 112 / 座位 3 曹操），
   当时它手里是【雷杀】+【铁索连环】+【古锭刀】而候选面里没有任何【杀】目标 ⇒ 纯装备投放，
   不是"先装后杀"。与本版 3/2048 的密度一致，**如实登记、不硬造观察**；本项判据的直接
   证据仍是 `tests/test_ai_cases.py -k d4` 的四条构造局面。读数与逐条核在
   `.scratch/ai-light/acceptance.md` §13.1。
6. **评审处置（两轴，2026-10-31）**：
   - Spec 轴 **B2**（判据洞）⇒ 已修：`_keeps_reach`（新射程更短 ⇒ 不追加分）+ 回归用例；
   - **B1**（空 diff / 事后扩样）⇒ 已修：第 3 条的预注册批（`ai-v9` 的 1/512 读数此后只作
     密度参考，不作判据）；
   - **B3**（五条件引用写反）⇒ 已修：⑤ = 台账「一句话理由」（见上 4 条与台账行），
     **人类裁定按 §2.3 末句另计**（2026-10-31 已签认 = 通过），不占 ①–⑤ 的位置；
   - Standards 轴：扫描收口 `_slash_target_pairs`（与 `_wine_enables_kill` 共用一份、过滤
     一致）、过时次序 docstring、两条两步链用例收成共用断言、窄面用例补**分数级**断言、
     删掉只做 `[1]` 转发的夹具包装、修掉指向不存在用例名的 docstring；
   - **保留的判断项（交人类裁定）**：① 青釭剑用例仍留着——票面说「若现有打分已会先装，就
     只留古锭刀用例」，这里以「两步链护栏」为理由保留；② `_slash_target_pairs` 收成 list
     而不引 `collections.abc.Iterator`（那要把 `tests/test_source_discipline.py` 的白名单
     放宽，为一个内部 helper 动纪律测试不划算）；③ 本判据只看 `legal_actions`，**转化技的
     【杀】产物看不到**（住 `transform_preactivations`）——登记为已知边界。
7. **tag 先于人类签认**（票 18–24 同先例）：`tag ai-v10` 在签认前已建；被拒绝时按停手线
   回退（tag 只增不删，台账追加拒绝理由）。

【人类裁定结果（ai-v10，2026-10-31）：通过（四必验全过 + 口径 1–7 全部签认）】

- 用户原话：「**四必验全通过，所有需要签认的全部通过，没有问题，收口本票**」——四必验 =
  能开局 / AI 应答 / 零非法 / 到终局；口径 1–7 与两条保留判断项（青釭剑用例保留、
  `ai-v9` 留库标 superseded）全部签认。
- **实机读数**（`ai_eval live --run 7007-5p-20261031-030219 --runs-dir .scratch/ai-light/runs`）：

  ```text
  实机 seed=7007 5p identity 160 人类=seat0(忠臣) 终局=内奸胜 获胜者=[4]
  询问=407 AI漏动作 pass=13/193(6.7%) composite=18/23(78.3%) 人类超时=0
  ```

- **四必验的机械面**：`header` 在（seed 7007 / 160 档 / 5 人）；询问 407 条 ↔ 行动 407 条；
  整局 `accepted=false` **0** 条；`game_end`（`reason=lord_dead_sole_renegade_survives`、
  `winners=[4]`）且 `runs/` 里落了完整 `.jsonl` + `.meta.json`。
- **D4 语义本局未遇上（登记，不算失败）**：整局 AI 只用出去 1 次【古锭刀】
  （query seq 112 / 座位 3 曹操，穿藤甲 5 体力），而当时**候选面里没有任何【杀】目标** ⇒
  纯装备投放。与本版 3/2048（≈1/680）的密度一致；本项判据的直接证据是
  `tests/test_ai_cases.py -k d4` 的四条构造局面（含评审 B2 的射程回归）。
- 将面（`meta.heroes` 逐座位）：seat0 = 黄忠（人 / 忠臣）、seat1 = 界周瑜、seat2 = 界关羽、
  seat3 = 曹操、seat4 = 界吕布。
- 结论指针：`.scratch/ai-light/acceptance.md` §十三 / §13.1 + 票 25 的 `## Answer`。

【人类裁定结果（ai-v4，2026-10-30）：满足（全部签认，无遗留待签项）】
- 用户原话「四条口径均通过」（指台账行的 ①–④：`cases_green` 解释 / 5 条越界首分叉的下游
  漂移归因 / 缓存下限重取 / 8 人局误伤结构），并「必验4条没有问题，全部通过」——实机
  seed=7004 的能开局 / AI 应答 / 无非法 / 到终局四项。
- **收口时的兜底签认**（2026-10-30，用户原话）：「本票 21 全部通过……**没签认的地方我全部
  签认通过**」⇒ 两轴评审里"留"的两条判断项（阵营→敌/友 的两张 if 级联、`(P(敌), P(友))`
  位置元组）与其余所有未签项**一并签认**；本行不再有遗留待签项。
- 人类可观察到的本票效果：**忠臣会保护主公**（实机 7004 里座位 1 的忠臣对座位 3 的主公
  用过河拆桥拆掉反贼贴的【乐不思蜀】）。
- **观察到的局限（不是本票的缺陷）**：主公**不能从"谁保护过我"反推暗置身份**——同一局
  seq=511 主公仍对忠臣出【决斗】。这条属 spec §6.4 的**档 2（行为 / 历史推断）**，本票明写
  出 scope（`PlayerView` 无历史）；已按 §6.8 登记为 **v2 候选第 9 条**，与票 27 同类：
  先开协议票（把公开行动摘要 / 关系计数放进 `PlayerView`），再谈实现。
- 结论指针：票 21 的 `## Answer` + `runs/ai-eval-d00badb.json` +
  `.scratch/ai-light/acceptance.md` §六 / §七（8 人 sanity 与实机 seed=7004）。
- tag `ai-v4` 已建（版本留存）；`verdict.human_decision` 仍是 `null`（工具恒写 null，人签在
  台账）。

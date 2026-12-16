# Q 尺子台账（ai-qeval）

**何时读**：要回答"这批 Q 读数来自哪批种子 / 哪个 `q-eval-vN`、谁签的"的时候。本文件是
`ai-qeval` effort（`.scratch/ai-qeval/spec.md`）的**稳定台账**：命名批次（种子登记）与
`q-eval-vN` 版本行（commit / 权重 sha / 数据批 / 读数 / 报告路径 / 用户审批 / tag）。

> 本文件由票 02 开：现登记 §1 的五个命名批次与 §1.1 的共享发牌器落点。版本行由票 04–07
> 追加（**未到就写空，不预填**）；种子带的全局口径仍是 `docs/agents/ai-versions.md` §3
> （本文件的批次也抄进那一张表）。

## 1 · Q 尺子命名批次（种子登记，2026-12-16 票 02）

五个批次都是**斗地主 3 人**（`Mode.PVE`、`PveConfig.variant == "doudizhu"`）的批，
**名字派生、副数写死、可复现**（spec §2.3 / §8.1）：

| 名称 | 副数 | 用途 | 种子批 sha256 |
|---|---|---|---|
| `qeval-train-1` | 500 | 拟合行为 Q（全 AI 自弈；约 20% 随机席位，票 04） | `071f2ae1969fc0e46ec4048b6024b43563c365e3442c53becbea0d6eee40fd1c` |
| `qeval-dev-1` | 128 | 校准 / 模型选择（留出，不参与拟合） | `5da6c7e15e9d52a40b80f6043631ee312201d1010ed9121373610c72b4752e25` |
| `qeval-gold-1` | 25 | 抽 50 个金标决定点（票 05） | `d05546586cd8cfd92a6ea01a3f092372e0e9dd9f432b397b1a2ae2627043a0f9` |
| `qeval-sealed-1` | 768 | sealed 考卷 / 胜率护栏（票 06）；**已用（2026-12-17）并退役** | `aaa310fd59a712fd2bed11baf6895a0f294e7cf306ca34577f1560c314b64f8b` |
| `qeval-sealed-2` | 768 | sealed 考卷 / 胜率护栏（票 06 换卷，修完两处 bug 后的重考）；**一次用后退役** | `26570714dd9072eb67a6cfc1c03eac56da3c12c340845c8ffaf3546d4c166273` |

- **派生**（`tools/ai_eval/seeds.py` 的 `derive_qeval_batch(name)`）：`name` 必须已在
  `QEVAL_BATCHES` 登记（未知名字 fail-closed）；输入串 `named:<name>` 取 sha256 前 16 字节
  作 LCG 初态（与 `docs/agents/ai-versions.md` §3 的判决批同一套常量：乘数
  `6364136223846793005` / 加数 `1442695040888963407` / 模 `2**64`），丢弃 `< 97`、与批内
  已选种子相距 `< 97`、以及落进**任一已登记种子带**（`REGISTERED_SEED_BANDS`，镜像
  `ai-versions.md` §3：趋势带 / 实机带 / PvE 基准 / PvE 批测带 / 斗地主批测带）的候选。
  斗地主批没有身份配比（`NamedBatch` 不带 `allocation`）。
- **sha256** = 排序后逐行 `"<seed>\n"` 的 SHA-256（与判决批同一口径，`ai_eval.seeds._seed_digest`）。
- **复算**：
  `PYTHONPATH=tools .venv/bin/python -c "from ai_eval import derive_qeval_batch; print(derive_qeval_batch('qeval-gold-1').sha256)"`。
- **互斥**：五批两两不交，且与 `ai-versions.md` §3 的每条登记带不交；断言在
  `tests/test_doudizhu_shared.py`（含上面的四行 sha256 与 `docs/agents/ai-versions.md` §3 的指针）。
- **纪律**：`qeval-dev-1` 不参与拟合；sealed 批不参与拟合 / 调参、看后不拿来换参重考
  （否决即换新 sealed 批，新名字要登记进 `QEVAL_BATCHES` 与本表）；`qeval-gold-1` 只用于金标
  rollout 验证，不作 sealed 考卷。`qeval-sealed-1` 已用后退役（票 06 首考撞引擎 / 工具两处 bug），
  `qeval-sealed-2` 是票 06 的换卷重考批。

## 1.1 · 共享发牌器（票 02 落地）

- **落点**：`tools/sgs_doudizhu/__init__.py` —— 一份无网页依赖的产品发牌 / 建局纯函数；
  `tools/sgs_web/serve.py` 只 re-export 同一对象（不再定义第二份）；网页两拍、训练采集、
  考卷 / 观战共用这一份（spec §2.2 / §2.9）。
- **公开面**：`doudizhu_draw(seed=..., my_hero=..., banned_heroes=...)`、
  `doudizhu_rule_config(draw=..., chosen_hero=..., human_seat=...)`、
  `doudizhu_all_ai_config(seed)`（全 AI 抽签席 = `ALL_AI_SEAT` = seat 0：`chosen_hero =
  candidates[0]`，`ai_heroes` 按座位升序给 seat 1 / 2；spec §2.2 / §8.3）；牌堆档位常量
  `DOUDIZHU_DECK_PROFILE = "standard_ex_160"`。
- **采集 / 考卷 / 观战建局**：`doudizhu_all_ai_config(seed)` 给每种子一份 `RuleConfig`
  （`Mode.PVE`、`variant == "doudizhu"`；`sgs_batch.run_one` 走 `hero_pool=None`，
  `sgs_batch` 不替调用方编 PvE 阵型）。
- **落点在 `tools/` 下的理由**：网页 / 采集 / 考卷三处都是 tools；放 `src/sgs/` 会把
  评估口径带进发行包。断言：同一份（AST 扫描 tools/ 只有一处定义）、无网页依赖（子进程
  屏蔽 `sgs_web` 后仍能 import / 跑）、同种子网页两拍与共享函数逐字段相等
  （`tests/test_doudizhu_shared.py`）。

## 1.2 · Q 读数与斗地主 profile（票 03 落地）

- **Q 读数**（`tools/ai_eval/qreadout.py`）：`Q(s,a) = sigmoid((b + Σ_f w_f·f(s,a)) / T)`，
  `T` 锚 5.0、`b` 锚 0（manifest v1）。公开面：`q_features(query, action)`（键按字典序、
  只留非零）、`q_value(query, action, model=ANCHOR_MODEL)`、`q_anchor(key)`、`QModel`、
  `ANCHOR_MODEL`。
  - **特征**：B / A / C 三族只从 `sgs.agents.features.frame` 取（同一次提取，不另算第二份）；
    `s|` 局面项 / `q|` 上下文 / `k|action|` / `o|option|` / `x|` 身份交叉按 manifest v1 键语法
    派生（`.scratch/ai-qeval/manifest-v1.json`，票 01 签收）。
  - **权重**：本票不拟合——`ANCHOR_MODEL` 空表 ⇒ 每个键读 manifest v1 的**锚**（B 1.0 /
    C 关系系数 / A 技能手写值 / 状态项 position.py 因子 × 关系符号 / 自己手牌牌价 /
    选项 `_OPTION_VALUES` / 其余 0）。`QModel(weights=...)` 是票 04 拟合权重的读口（表里有
    读表值、没有回落锚）；**`q-eval-v1` 权重与报告仍待票 04 / 07**。
  - **边界**：纯函数，无 IO / 时钟 / 随机 / numpy；不 import `sgs.engine`、不读 `GameState`；
    `src/sgs/agents/heuristic.py` 不 import 它（测试机械扫）。**不进决策路径**。
- **斗地主 profile**（`tools/ai_eval/doudizhu.py`）：`doudizhu_deal(seed)`（产品发牌 =
  `sgs_doudizhu.doudizhu_all_ai_config`，两侧标签 `ally` / `enemy` 取
  `PveConfig.identities` 原值）、`doudizhu_spec(seed)`（`GameSpec(mode=PVE, players=3,
  hero_pool=None, deck_profile=standard_ex_160)`）、`seat_side` / `seat_won`（终局标签读
  `GameResult.seats[].won`）、`VersionParticipants`（复用 `load_version`）。身份局
  `quick` / `promote` / `seal` 路径未改。
- **Q 考卷骨架**：`PYTHONPATH=tools .venv/bin/python -m ai_eval qexam --batch <名字>
  [--versions ...]`。现在是**命名批 + 产品建局表摘要 + 版本元数据**：`seed_batch` 走
  `derive_qeval_batch`；`exam = {deals, sha256, landlord_seats}`（sha256 = 逐副
  `seed/landlord_seat/sides/rule_config` 的 canonical JSON 行摘要）；`versions[]` 只记
  `ref / commit / heuristic_sha256 / weights_sha256 / weights_frozen`，**不跑对局**。考试点、
  所选 Q / 悔值、胜率护栏与 top-N 由票 06 接入；金标由票 05 接入。
- **测试**：`tests/test_ai_qeval.py` 登记在 `web` 票档（`tests/run_all.sh`）；含同种子斗地主
  「带 Q / 不带 Q 决策逐条相等」、跨 `PYTHONHASHSEED` 子进程、锚与 manifest v1 规则、
  `qexam` CLI、47 条金录像零字节（调用 `tools/check_goldens.sh`）。

## 1.3 · Q 训练：采集 / 行为 Q 拟合 / `q-eval-v1` 草稿（票 04 落地）

- **采集**：`PYTHONPATH=tools .venv/bin/python -m sgs_train.qeval collect --batch <名字>
  --out runs/ai-q-eval/<名字>.samples.jsonl.gz [--workers 4]`（`--limit N` 只给小步验证，
  header 标 `partial`）。只开放 `qeval-train-1` / `qeval-dev-1`（sealed / gold 在 collect
  与 fit 两侧都 fail-closed）。样本文件 `sgs.qeval.samples.v1`：首行 header（批 / 种子
  sha / **参照 commit + heuristic / weights_data / features / weights 的 sha** / 牌堆档位），
  每局 `game` 行 + 若干 `samp` 行 + 末行 `end`；`samp.f` = `q_features(query, 被选中的
  action)` 的 `[键, 值, …]`（**只记被选动作**；不记未选候选、不读隐藏信息）。
  - `qeval-train-1` 按种子确定性混约 20% 随机席位（`RandomPlayer`；专用子流
    `qeval_policy`，不消耗 `identity` / `hero` / `ai:<seat>`）；`qeval-dev-1` 全参照启发式。
  - gzip `mtime=0`、种子升序 ⇒ 同批同树重跑**逐字节同文件**（workers=1 与 >1 也同字节）。
- **拟合**：`PYTHONPATH=src:tools ../.venv-train/bin/python -m sgs_train.qeval fit
  --train <train.jsonl.gz> --dev <dev.jsonl.gz> --report runs/ai-q-eval/q-eval-v1-draft.report.json
  --emit tools/ai_eval/qweights_data.py --summary ...md --coverage ...coverage.md`。
  行为 Q = logistic（只喂 `qeval-train-1` 的被选动作样本），`Q = sigmoid((b + Σ w·f)/5)`；
  锚 = :func:`ai_eval.qreadout.q_anchor`，目标 = 和式 NLL + `λ·Σ(w − anchor)²`（λ 网格
  `0.1 … 100000`，`qeval-dev-1` 上按 log loss 选；截距弱先验 `λ_b = 1`）；整数刻度 1000。
  优化是带**对角 Hessian 预条件**的 L-BFGS（6,427 个键里罕见键 / 高价特征差几个数量级，
  裸 L-BFGS 300 步不收敛；预条件只换变量尺度，不改公式）。
  校准读数：log loss / Brier / ECE（10 等宽分箱）+ 恒先验基线，按全体 / 地主 / 农民分报。
  权重写成 `tools/ai_eval/qweights_data.py`（整数字面量 + 数据 / 参照自证）；
  `tools/ai_eval/qmodels.py` 的 `Q_EVAL_V1` 只读它，`Q_MODELS` / `q_model(name)` 名字取版本。
- **报告**：`runs/ai-q-eval/q-eval-v1-draft.report.json`（全量：λ 选择 / 校准 / 覆盖 / 泄漏 /
  权重）；`q-eval-v1-draft.md` / `.coverage.md` 是阅读稿。**报告与样本文件在 `runs/`
  （gitignored、可重生成）；权重在 git（tool 侧 data 模块）**。
- **测试**：`tests/test_ai_qeval.py`（`web` 票档）新增采集 / 拟合 / 校准口径 / 权重模块 /
  泄漏 / 参照 sha 的断言；1 局小样本，不跑 500 局。

## 1.4 · 金标 rollout 与导演（票 05 落地）

- **导演**（`tools/ai_eval/director.py`；**不改引擎**，只用 `Engine.new_game` / `engine.run` /
  `engine.state` 与参与者包装）：
  - `reference_game(seed)` —— 产品发牌 + 参照策略（`HeuristicPlayer` + `ai_stream(seed, seat)`）
    打完一局，收下每次询问的决定点（`seq` / 座位 / 询问类型 / **全部合法候选**
    ——`legal_actions` 原序的 canonical JSON / 参照策略选中的候选）与终局 `winners`；
  - `directed_game(seed, seq=, seat=, answer=, continuation_seed=None)` —— 从种子重放到
    `seq` 那一问，把该座位的应答换成注入的引擎 `Action`（`answers_seq` 对齐、复合动作原样；
    不在那一问的 `legal_actions` 里 ⇒ fail-closed）；其余座位继续参照策略，打到终局；
    `point_query(seed, seq=, seat=)` 是重放到那一问停住（读 Q / 复核候选用）；
  - **续播**（金标 R=16 的「共同续播种子」）：引擎没有状态克隆、也不能中途换种子，故
    「续播」= 分叉那一刻重采样**还没摸到的未来**——剩余牌堆顺序用续播种子洗一遍
    （`director.CONTINUATION_DECK_STREAM` 子流），三个座位的平分抽签流换成
    `ai_stream(continuation_seed, seat)`；同一询问的 R 颗种子对所有候选相同（共同随机数，
    候选之间配对可比）。引擎其余子流（中局重洗 / 隐藏槽乱序 / 随机技能）仍按原种子走。
- **金标**（`tools/ai_eval/gold.py` + `python -m ai_eval qgold`）：
  - **选点**：`qeval-gold-1` 25 副参照对局的**全部询问**（含单候选的强制应答）按
    **角色 × 询问类型**分层抽 **50** 点（规模比例最大余数法 + 非空层至少 1；层内按
    `(seed, seq)` 升序均匀间隔）；每个点取全部合法候选；排序读数只在 ≥2 候选的点上算；
  - **rollout**：候选 × **R=16** 分支，续播种子
    `RandomSource(seed).substream("qeval_gold:<seq>:<r>").randbelow(2**64)`；标签 = 终局
    `winners` / 胜方一侧（两处不一致 fail-closed；分支失败单列 `errors`，不静默当输）；
  - **读数**（Q = `q-eval-v1` 草稿）：top-1 一致率、候选对方向一致率（Concordant）、平均
    |Q − rollout 胜率|（MAE，按候选）、|Q 差 − 胜率差|、按地主 / 农民分报、分支级
    log loss / Brier（同一候选的 R 条不独立，只作描述量）；
  - **用法**：
    `PYTHONPATH=tools .venv/bin/python -m ai_eval qgold --out runs/ai-q-eval/qeval-gold-1.rollouts.jsonl.gz --report runs/ai-q-eval/qeval-gold-1.report.json --summary runs/ai-q-eval/qeval-gold-1.md --workers 4`；
    `--from <样本>` 只重算报告（不重跑 rollout；成本记 `null`）；`--points` / `--rollouts`
    只给小步验证（≠ 50 / 16 ⇒ header 标 `partial`）；
  - **落点**：样本 `runs/ai-q-eval/qeval-gold-1.rollouts.jsonl.gz`（`sgs.qeval.gold.v1`：
    header + point 行 + end；gzip `mtime=0`，同批同树重跑逐字节同文件）；读数
    `qeval-gold-1.report.json`（`sgs.qeval.gold.report.v1`）+ `qeval-gold-1.md`
    （都在 `runs/`，gitignored、可重生成）；
  - **纪律**：入口只开 `qeval-gold-1`（并再断言与 train / dev / sealed 互斥）；金标**只验证
    不拟合**；若据金标改 Q ⇒ 另立新 `q-eval` 版本（门 1）。
- **测试**：`tests/test_ai_qeval.py`（`web` 票档）新增 6 项：选点分层 / 确定 / 只开金标批、
  导演重放 + 注入 + 参照自己那一手复现参照终局 + 非法答案 fail-closed、续播种子确定 /
  重采样只换序 / 换种子改未来 + 分支复现、报告读数手算例子、标签两处不一致 fail-closed
  与分支 error 计数、样本往返与 `--from` 重建。

## 1.5 · sealed 考卷 / 胜率护栏 / canary（票 06 落地）

- **canary**（`tools/ai_eval/qcanary.py` + CLI `qcanary`）：留出批 `qeval-dev-1`（128 副 /
  23,455 询问，其中有得选 13,217）上，现行启发式 vs 随机 / 合法放弃的 Q 方向读数——
  现行 − 随机 **0.0416**（95% CI [0.0390, 0.0443]）、现行 − 合法放弃 **0.0373**
  （CI [0.0346, 0.0399]）；按角色（地主 / 农民）同向。落点
  `runs/ai-q-eval/qeval-canary-1.report.json` + `.md`（gitignored）。
- **δ pilot**（`qgpilot`，同批留出 dev 128 副，HEAD vs ai-v14 换座配对完整对局）：逐副配对差
  方差 0.12574 ⇒ variance factor **0.25148**（**不是**身份局 0.408），N=768 ⇒ **δ = 0.0251**。
  落点 `runs/ai-q-eval/qeval-dev-1.guardrail-pilot.json`。
- **冻结阈值**（`tools/ai_eval/qthresholds.py`，开卷前写死，sha `3d36697c…`）：校准（dev 留出
  三组严格优于恒先验 + ECE ≤ 0.08 overall / 0.10 role）、金标（方向 ≥ 0.55、MAE ≤ 0.30、
  top-1 分得开 ≥ 0.30、分支 logloss ≤ 恒先验）、canary（两项均值 ≥ 0.02 且 CI 下界 > 0、角色
  同向）、sealed（所选 Q CI 下界 > 0、悔值 CI 上界 < 0、errors=0、768 副全打分）、胜率护栏
  （CI 下界 ≥ −0.0251）。
- **sealed 入口**（`qsealed`）：`qeval-sealed-2`（768 副，种子 sha `26570714…`，一次用后退役；
  `qeval-sealed-1` 已用后退役）。考卷 = 参照局全部询问（含强制应答）；参战版本用只读 observer
  在同一询问上各答一次；Q 读数按副取均值再配对 bootstrap，按地主 / 农民分报；胜率护栏 = 换座
  配对（抽签席 0：A 局 candidate、B 局 baseline，其余两席 baseline）；`qsealed` 只开当前 sealed
  批，跑完写 `runs/ai-q-eval/qeval-sealed-2.used.json`，之后不得重考同一批。
  候选 / 基线默认 `HEAD` vs `ai-v14`；空 `legal_actions` 的强制转化窗口回落 `transform_actions`
  （票 12）；报告 `reactions` 给 top-N 反应点（票 08 用）。
- **旧批作废说明**：`qeval-sealed-1` 首考（票 06）撞两处 bug——引擎【雌雄双股剑】弃牌挂起后
  重入重复询问（票 11，`src/sgs/skills/catalog.py:_double_sword`）与 Q 考卷空候选窗口
  `max()` 空序列（票 12）——3 副 error，阈值判定未过；该批已退役，换 `qeval-sealed-2` 重考。
- **用法**：
  `PYTHONPATH=tools .venv/bin/python -m ai_eval qcanary --workers 4`；
  `PYTHONPATH=tools .venv/bin/python -m ai_eval qgpilot --workers 4`；
  `PYTHONPATH=tools .venv/bin/python -m ai_eval qsealed --candidate-ref HEAD --baseline ai-v14 --workers 4`。
- **测试**：`tests/test_ai_qeval.py`（`web` 票档）新增 sealed / canary / 阈值 / 反应点 / 样本往返 /
  空候选窗口回归；`tests/test_skills.py` 新增【雌雄双股剑】挂起重入回归（票 11）。

## 2 · 版本与读数（待票 07 登记）

正式版本行、`q-eval-v1` tag、金标一致 / canary 读数与用户审批由票 07 登记；下表是票 04 的
**草稿读数**（`tools/ai_eval/qweights_data.py` 的 `Q_EVAL_V1_STATUS = "draft"`）：

| 版本 | 状态 | 参照 commit | 权重 sha256 | 数据批 | dev 校准（overall） | 覆盖 | 报告 |
|---|---|---|---|---|---|---|---|
| `q-eval-v1` | draft（门 1 未签） | `1176e6a` | `8e20aaf46b0e`… | train 500/500 局 / 89,794 询问（0 失败）；dev 128 局 / 23,455 询问 | log loss **0.4997** / Brier **0.1673** / ECE **0.0400**（恒先验 0.6887 / 0.2478 / 0） | 键 6,427；技能版本 181/181；技能 323/423 | `runs/ai-q-eval/q-eval-v1-draft.report.json` |

- 拟合参数：`T = 5.0`、`b = -1.362`、`λ = 1.0`（dev 上按 log loss 从
  `0.1 … 100000` 网格选；最优拟合收敛，迭代 284）；模型只用 `qeval-train-1` 的被选动作
  样本（89,794 条，随机席位 311 / 1,500 = 20.7%），`qeval-dev-1` 不参与拟合。
  dev 按角色：地主 log loss 0.4958（Δ +0.1873）、农民 0.5024（Δ +0.1565）。
- 数据批 sha：`qeval-train-1` `071f2ae1…`、`qeval-dev-1` `5da6c7e1…`；sealed / gold 交集
  0（见报告 `leakage`）；报告 `complete: true`、失败种子 0。样本文件 sha256：
  train `3569d522…`、dev `ffcad903…`。权重模块文件 sha256 =
  `8e20aaf46b0e329280507f1f7a5f6c5009ebf4aea4cca8499ff695841f15e5d8`（= 报告
  `weights_source_sha256`）。
- **未做 / 待票 07**：canary、sealed 考卷 / 胜率护栏已由票 06 落（见 §1.5 / §2.2）；
  feature manifest 进 git 与 HTML 报告由票 07 收口；Q 不进决策路径。

### 2.1 · 金标读数（票 05；`qeval-gold-1` 50 点 × 全候选 × R=16）

`qeval-gold-1` 的 25 副参照对局共 5,119 个询问 → 按 **角色 × 询问类型** 分层抽 **50 个决定点**
（19 个层全覆盖；144 个合法候选，其中 ≥2 候选的 31 个）→ 每候选 **R=16** 条分支 =
**2,304 条分支**（失败 0；参照 commit `bf5f8e2`、heuristic sha `261d38f2…`、`q-eval-v1` 权重
sha `8e20aaf4…`）。**成本**：参照对局 12.6 s + rollout 894.3 s（4 进程；388.1 ms / 分支；
约 1.55 核·秒 / 分支），合计 926.5 s。

| Q 读数（`q-eval-v1` draft） vs rollout 胜率 | 值 |
|---|---|
| top-1 一致（按定义，含 rollout 全并列的点） | 20 / 31 = 0.645 |
| top-1 一致（只看 rollout 分得开的点） | 7 / 18 = 0.389 |
| 候选对方向一致（Concordant） | 70 / 115 = 0.609（discordant 45、并列 284） |
| 平均 \|Q − 胜率\|（按候选，n=144） | 0.2452 |
| 平均 \|Q 差 − 胜率差\|（31 个有得选的点） | 0.1660 |
| 分支级 log loss / Brier（描述量） | 0.6127 / 0.2082（恒先验 0.6798 / 0.2433；base rate 0.5816） |
| 按角色：top-1 / 方向一致 / MAE | 地主 10/15 · 59/92（0.641）· 0.2460；农民 10/16 · 11/23（0.478）· 0.2440 |

- 报告：`runs/ai-q-eval/qeval-gold-1.report.json` + `qeval-gold-1.md`；样本
  `runs/ai-q-eval/qeval-gold-1.rollouts.jsonl.gz`（都在 `runs/`，gitignored、可重生成）。
- 读法：**这是 pilot 读数，门槛尚未写死**（spec §2.6：金标一致的门槛在 pilot 后、开卷前
  写死）。31 个有得选的点里 13 个所有候选胜率相同（局面已定）——「top-1 一致」按定义会把
  它们算成一致，故单列「只看 rollout 分得开的点」那一行（7 / 18）。
- **未改 Q**：金标只验证不拟合（spec §6）；若要据金标纠偏 ⇒ 新 `q-eval` 版本（门 1）。

> 票 04 采集期发现的引擎 bug（`qeval-train-1` seed `1066137739158200645`，马良【自书】
> 时点派发）已按票 10 修复（`1176e6a`）；该批已按修复后的参照 commit 重采并重拟合，
> 上表是 500/500 的完整草稿读数（`complete: true`）。该 seed 修复前的那版 499/500 草稿
> 作废，不引用。

### 2.2 · sealed 考卷读数（票 06；`qeval-sealed-2`）

- 批次 `qeval-sealed-2` 768 副（种子 sha `26570714dd90…`）；参照 commit `d980849`（wip；
  heuristic sha `261d38f2…`、weights_data sha `71bd4d7c…`）；参战 `HEAD`（`d980849`）vs
  `ai-v14`（`38e5c4c`）；考卷 **148,843** 个考试点、考卷 sha `98db7883dcef…`、errors **0**；
  Q 尺子 `q-eval-v1` draft；阈值 sha `3d36697cd6a170f2…`（与 §1.5 同一份、开卷前冻结）。
- **所选 Q**（候选 − 基线；每副均值 → 配对 bootstrap）：overall **+0.002421**，
  95% CI **[0.002231, 0.002625]**；地主 +0.003072 CI [0.002750, 0.003415]；
  农民 +0.001918 CI [0.001704, 0.002139]。**悔值**（候选 − 基线）：overall **−0.002421**，
  CI [−0.002625, −0.002231]；按角色同号。
- **胜率护栏**（换座配对：A 局 candidate 坐抽签席 0、其余两席 baseline；B 局三席全 baseline）：
  配对 **768** 副；候选 **0.5703** / 基线 **0.5391**；差 **+0.0312**，CI **[0.0039, 0.0573]**；
  δ = **0.0251**；overall **非劣过**。按角色：地主 243 副 差 +0.0329 CI [−0.0288, 0.0988]
  （**CI 下界 −0.0288 < −δ −0.0251，分角色标「未过」**，按整体判据不阻断、留门 2 判）；
  农民 525 副 差 +0.0305 CI [0.0038, 0.0571]（过）。
- **质量三件**：校准（dev 留出）/ 金标 / canary 全过；总判定 `all_passed=true`
  （`q_selected` / `q_regret` / `winrate_guardrail` / `errors_zero` 全过）。
- 落点：`runs/ai-q-eval/qeval-sealed-2.report.json` + `qeval-sealed-2.md` +
  `qeval-sealed-2.exam.jsonl.gz`；退役标记 `runs/ai-q-eval/qeval-sealed-2.used.json`
  （全部 gitignored、可重生成；sealed-2 **一次用后退役**）。
- **门 2**：用户 2026-12-17 签「签,过，收」（sealed-2 reaction + 胜率护栏；分角色地主 CI 下界
  −0.0288 低于 −δ 已报出，按整体判据过）。报告 / 样本可重生成；不拿 sealed 调参。
- **旧批**：`qeval-sealed-1` 首考（3 副 error：票 11 引擎【雌雄双股剑】挂起重入 + 票 12 考卷空候选
  窗口）已作废退役，不引用其读数。

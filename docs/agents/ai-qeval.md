# Q 尺子台账（ai-qeval）

**何时读**：要回答"这批 Q 读数来自哪批种子 / 哪个 `q-eval-vN`、谁签的"的时候。本文件是
`ai-qeval` effort（`.scratch/ai-qeval/spec.md`）的**稳定台账**：命名批次（种子登记）与
`q-eval-vN` 版本行（commit / 权重 sha / 数据批 / 读数 / 报告路径 / 用户审批 / tag）。

> 本文件由票 02 开：现登记 §1 的五个命名批次与 §1.1 的共享发牌器落点。各节落地与版本行由
> 票 04–08 追加（**未到就写空，不预填**）；票 09 的收口检查见 §3。种子带的全局口径仍是
> `docs/agents/ai-versions.md` §3（本文件的批次也抄进那一张表）。

> **V 读数（局势打分 `v-eval-v1`）见 `docs/agents/ai-value.md`**：它由 `q-eval-v1` 的 `s|`
> 局面项派生（只读、不进决策、不改 `q-eval-v1`）；本文件的 Q 读数 / 决策质量 / 局势打分条目
> 与既有 AI 版本行不变。

## 1 · Q 尺子命名批次（种子登记，2026-12-16 票 02）

五个批次都是**斗地主 3 人**（`Mode.PVE`、`PveConfig.variant == "doudizhu"`）的批，
**名字派生、副数写死、可复现**（spec §2.3 / §8.1）：

| 名称 | 副数 | 用途 | 种子批 sha256 |
|---|---|---|---|
| `qeval-train-1` | 500 | 拟合行为 Q（全 AI 自弈；约 20% 随机席位，票 04） | `071f2ae1969fc0e46ec4048b6024b43563c365e3442c53becbea0d6eee40fd1c` |
| `qeval-dev-1` | 128 | 校准 / 模型选择（留出，不参与拟合） | `5da6c7e15e9d52a40b80f6043631ee312201d1010ed9121373610c72b4752e25` |
| `qeval-gold-1` | 25 | 抽 50 个金标决定点（票 05） | `d05546586cd8cfd92a6ea01a3f092372e0e9dd9f432b397b1a2ae2627043a0f9` |
| `qeval-sealed-1` | 768 | sealed 考卷 / 胜率护栏（票 06）；**已用（2026-12-17）并退役** | `aaa310fd59a712fd2bed11baf6895a0f294e7cf306ca34577f1560c314b64f8b` |
| `qeval-sealed-2` | 768 | sealed 考卷 / 胜率护栏（票 06 换卷，修完两处 bug 后的重考）；**已用（2026-12-17）并退役** | `26570714dd9072eb67a6cfc1c03eac56da3c12c340845c8ffaf3546d4c166273` |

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
  `tests/test_doudizhu_shared.py`（含上面的五行 sha256 与 `docs/agents/ai-versions.md` §3 的指针）。
- **纪律**：`qeval-dev-1` 不参与拟合；sealed 批不参与拟合 / 调参、看后不拿来换参重考
  （否决即换新 sealed 批，新名字要登记进 `QEVAL_BATCHES` 与本表）；`qeval-gold-1` 只用于金标
  rollout 验证，不作 sealed 考卷。`qeval-sealed-1` 已用后退役（票 06 首考撞引擎 / 工具两处 bug），
  `qeval-sealed-2` 是票 06 的换卷重考批，已用（2026-12-17 门 2 签）并退役。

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
    读表值、没有回落锚）；**`q-eval-v1` 权重与报告已由票 04 / 07 落地（§1.3 / §1.6）**。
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
    候选之间配对可比）。**已暴露的牌堆顶不进重采样**（`continuation_keep_prefix(state, query)`：
    普通局面 0 张 = 整副重采样；【舌剑】公开顶牌 / 询问依赖顶牌合法性时保 1 张；各座位
    `SkillDef.deck_top` 的可见张数照算；多条取最大、夹在张数内）——顶牌是当前状态的事实，
    有的技能现算它做候选合法性（【舌剑】）、有的顶牌就是候选来源（【鹰视】），洗了会让当前
    询问的候选 / 清单失效（2026-12-19）。引擎其余子流（中局重洗 / 隐藏槽乱序 / 随机技能）
    仍按原种子走。
  - **未覆盖（已知限制）**：`continuation_keep_prefix` 只认 `SkillDef.deck_top` 的可见张数
    与【舌剑】公开顶牌 / 舌剑之杀（主动与跨座位出闪窗口）；**已知置顶 / 观看后排列**
    （【观星】等 `deck_arrange`）、`RejudgeSource.DECK_TOP` 的改判（【缓释】等）、询问
    `revealed` 授予的顶牌情报与其它未登记的「候选合法性依赖牌堆顶」技能都**不在内**。
    教师评估遇到这些依赖：看胜负前**整询问暂停并登记原因**；已冻结清单才发现 ⇒ 按数据
    无效处理（不单独剔被拒动作、不换 r、不改门）。导演知道的牌序不进 AI 特征 / 选择器。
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
- **sealed 入口**（`qsealed`）：`qeval-sealed-2`（768 副，种子 sha `26570714…`，**已用
  （2026-12-17 门 2 签）并退役**；`qeval-sealed-1` 已用后退役）。考卷 = 参照局全部询问（含强制应答）；参战版本用只读 observer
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

## 1.6 · 版本报告与 review 字段（票 07 落地）

- **报告入口**：`PYTHONPATH=tools .venv/bin/python -m ai_eval qreport` → 写
  `runs/ai-q-eval/q-eval-v1.report.json`（全量 JSON）+ `runs/ai-q-eval/q-eval-v1.html`
  （**单文件**、内联 CSS/JS、无外链、不起服务；只读）。`--json` 把全量 JSON 打到 stdout；
  `--report` / `--html` 换输出路径；`--calibration-report` / `--gold-report` /
  `--canary-report` / `--sealed-report` / `--manifest` / `--review` / `--train-samples`
  换输入路径（`--train-samples` 是 train 样本 `.jsonl.gz`，用于恒定 / 共线键扫描；缺文件跳过）。
  实现：`tools/ai_eval/qreport.py`；报告**不跑对局 / 不拟合 / 不重算读数**，同输入重生成逐字节相同
  （不写时间戳）。
- **报告内容**（spec §2.7）：元数据（版本 / 参照 commit / 权重与清单 sha / 数据批与样本量 /
  锚表来源 / T / b / λ / 冻结阈值 sha）；怎么读分（公式 / logit / 锚 / 拟合 / Δ / 覆盖 / 状态）；
  **因素总表**（全部出现的键 ∪ manifest 静态键 ∪ dev-only ∪ review 引用的键，不藏 0 样本键：
  分组 / 单位 / 锚 / 拟合 / Δ / 覆盖 / 状态）；**技能表**（423 条：A 锚 / 样本加权 A 拟合 /
  Δ / 覆盖 / 状态，学不动的列「仍在锚上」）；质量三件（校准 / 金标 / canary，按冻结阈值判
  是否过线）；可疑项 / 要你判断的几条；考试反应（sealed-2 的 top-N，含 `seed:seq:seat`
  入口键）；review 字段与门 1 / 门 2 审批记录。
- **状态口径**：`学到` = 权重表有拟合值且非下面两类；`保持锚` = 权重表没这个键（回落锚）
  或拟合值恰等于锚；`可疑` = **方向与锚相反**（锚非零且 `fitted × anchor < 0`，**恒定 /
  共线键除外**）或 **低覆盖但偏离大**（train 样本 ≤ 10 且 |Δ（分）| ≥ 1.0）。另有
  「变动大」（|Δ| ≥ 2.0）只进「要你判断的几条」、不单独改状态。**低覆盖 / 方向 / 变动大**的
  判据写在报告 JSON `factor_summary.criteria`，全量键在 `factors[].reasons` / `suspicious.all`。
- **恒定 / 共线键**：`qreport` 扫 train 样本（`--train-samples`，缺文件跳过）找**全部 `t=samp`
  行取同一个非零值**的键——与截距共线，单独权重的符号由岭先验对 b+w 的分摊决定，不可辨识。
  `q-eval-v1` 唯一一条是 `s|alive|self`（恒 1，89,794 / 89,794 样本；b=−1.362 + w=−0.364
  正好是 K=−1.726 的岭分摊），报告 `collinearity` 列出、`factors[].constant=true`，状态仍
  「学到」但标「共线」，不判方向、也不进 `suspicious`。
- **review 约束判法（票 07 口径修正，2026-12-17）**：`pair_order` 比较**总效应** =
  `(b 项拟合 + x 交互拟合) × 该侧 B 值`——无符号 B 项两侧都 = +1；关系带符号的 B 项按实际值
  （`救人` 友 +6 / 敌 −6 = `_SAVE_VALUE`；`帮助座位` 友 +2 / 敌 −2 = `_SEAT_TARGET_VALUE`）。
  **覆盖太薄不判**：任一侧 `games < 10` 或 `samples < 20` ⇒ 标「低覆盖不判」（不算违反）。
  **恒定键不判方向**（见上）。旧版只比 `x|target` 权重、没乘 B 值，`救人` / `帮助座位`
  两个假阳性（实际总效应方向是对的）；`s|alive|self` 被当「方向相反」也是共线假阳性。
  `--train-samples` 扫描、阈值写在 `qreport.THIN_COVERAGE_GAMES / THIN_COVERAGE_SAMPLES` 与
  `review.coverage_gate`。
- **feature manifest 进 git**：`tools/ai_eval/qmanifest_v1.json`（= 票 01 签收的
  `.scratch/ai-qeval/manifest-v1.json`，字节不变；sha256
  `8fc4d587faa1296d22b8382c55a2263a69e36bc6f8100f2b976e45d7b40ba5e8` = 权重模块
  `Q_EVAL_V1_MANIFEST_V1_SHA256`）。报告把它当锚表来源（分组 / 单位 / 读法 / 来源）。
- **review 字段**（git 跟踪）：`tools/ai_eval/qreview.json`（schema
  `sgs.qeval.review.v1`）——用户可改锚（`anchor_overrides`，**不静默应用**；改锚 = 新
  `q-eval` 版本、门 1 重签）、可改/增约束（`constraints`：`kind` = `sign` 要求方向与锚同号
  或 `pair_order` 要求左 ≥ 右；报告把违反项标红，不静默强制成硬约束）、门 1 / 门 2 审批记录。
  默认写死 3 条约束（局面关系项方向、打敌 ≥ 打友、帮友 ≥ 帮敌）。按上面的总效应 + 覆盖门槛
  判法，`q-eval-v1` 上**违反项只剩打敌 2 条**：期望伤害（左总效 0.969 vs 1.007，差 −0.038）、
  伤害牌底价（0.389 vs 0.501，差 −0.112）——覆盖都足（期望伤害 5,469/495 局 vs 251/175 局；
  伤害牌底价 8,094/500 vs 549/308），是小而真实的拟合差，交用户判；**不改**拟合权重/锚。
  其余标为「不判」：局面方向 4（`s|alive|self` 共线；`s|armor|self`/`known_ally`/`known_enemy`
  只出现 5–6 副）、打敌 3（伤害点数 1/0 样本；拆掉对手若干张 28/7 样本·7/5 局；让两人决斗
  19/16 样本·9/8 局）、帮友 2（救人敌侧 15 样本；回复 6/12 样本·2/4 局）；`帮助座位` 按总效应
  通过（+0.404 vs −1.082）。HTML 的 review 面板可编辑并导出 review JSON（报告本身不改数值）。
- **HTML 的 review 面板**与**JSON 的 `review`** 都来自同一份 `qreview.json`；报告
  `status` 由 `review.gate1.status` 派生（`passed` → `signed`，`rejected` → `rejected`，
  否则 `draft`）。权重模块里的 `Q_EVAL_V1_STATUS` 保留拟合产物字面量 `'draft'`：它不承载
  签收状态，且改这个字节会改权重 sha，已落盘读数的证据（校准 / 金标 / canary / sealed）就对不上。
- **证据校验 fail-closed**：校准报告 `weights_source_sha256`、金标 / sealed 报告
  `q_model.weights_sha256` 必须等于当前 `tools/ai_eval/qweights_data.py` 的字节 sha；
  manifest sha 必须等于 `Q_EVAL_V1_MANIFEST_V1_SHA256`；sealed 阈值 sha 必须等于
  `qthresholds.thresholds_digest()`；权重行 / 覆盖键 / 锚与当前 `q-eval-v1` 对不上就点名失败。
  报告 `meta.evidence` 记下全部输入 sha（可回溯）。
- **测试**：`tests/test_ai_qeval.py`（`web` 票档）新增因素覆盖 / 状态分类 / 约束违反与改锚
  不静默应用 / HTML 单文件与转义 / CLI 重生成 `--json` 全量 / 证据对不上 fail-closed /
  manifest 与 review 进 git 的钉住；报告主 JSON 与 HTML 在 `runs/`（gitignored，可重生成）。

## 1.7 · 牌桌只读观战（票 08 落地）

- **导演（tool 侧）**：`tools/ai_eval/watch.py` + CLI `qwatch`：
  `PYTHONPATH=tools .venv/bin/python -m ai_eval qwatch --seed <seed> --seq <seq> --seat <seat> --version HEAD [--out-dir runs]`（stdout 给 `{run, journal, meta, revisit, watch}`；stderr 两行摘要）。
  - `plan_watch(seed, seq=, seat=, version=)` —— 照参照对局（`HeuristicPlayer` + `ai_stream(seed, seat)`）
    把该版本在**每个询问**上叫一次（与 sealed 旁路同一条随机流：平分抽签的消费逐点对齐），
    收下考试 `seq` 的版本答案；`q-eval-v1` 读 Q / 最优 / 悔值 / 次优，生成题注
    `考卷作答：<版本> 选了 <动作>` + 详情（`座位 N · Q … · 最优 … · 悔值 … · 次优 Q …`）+
    日志行 `【考卷作答】<动作>`。答案必须能经引擎的接受路径注入（`director.match_injected_answer`：
    `legal_actions` / `transform_actions` / 复合预发动 / 借刀附带指定 / 不枚举档，**复合动作原样**），
    否则 fail-closed。
  - `watch_run(...)` —— `director.directed_engine`（**不改引擎**；`journal=True` 保留记录流）从种子
    重放到考试 `seq`、注入版本答案，其余座位继续参照策略打到终局；落成**普通 run** 一对文件
    `<runs_dir>/qwatch-<seed>-<seq>-<seat>-<version>.{jsonl,meta.json}`：`.jsonl` =
    `dump_journal(engine.records)`；`.meta.json` = `replay.build_meta` 的普通 run 侧车 +
    `watch` 块（schema `sgs.qeval.watch.v1` / 动作 / 答案 seq / Q / 最优 / 悔值 / 次优 / 题注 /
    详情 / 日志行 / 版本 commit 与 heuristic/weights sha）。同 `(seed, seq, seat, version)` 已落盘
    **且版本身份（commit / heuristic sha / weights sha）一致** ⇒ 复用（`reused=true`、`plan=null`）；
    版本身份变了 ⇒ 换 `-2` 后缀的新名字、**绝不覆盖**。`meta.human_seat` = 作答座位；
    `ask_policy` = `{"auto_skip": false}`（与导演缺省引擎同一条口径，`replay_journal` 还原时逐字节同流）。
- **牌桌入口（接入层）**：`POST /api/watch`（`serve.py:GameRegistry.create_watch`）——
  body = `{seed, seq, seat, version}` 或 `{key: "seed:seq:seat", version}`；先由导演备好 / 复用检查点 run
  （写进本服务的 `runs_dir`，与录像同一目录），再建 `sgs_web.watch.WatchSession`：
  三个座位都是参照策略，**作答座位**在考试 `seq` 抛 `Halt` 让出（`engine.pending` 就是那一问
  = **到考试 seq 暂停**）；`human_seat` = 作答座位（`visible_record` / `visible_snapshot` /
  `build_skills` / 叙事都按该座位过滤 = **作答座位视角**，看得到它当时的手牌 / 装备 / 判定区 /
  公开面；上帝视角不进牌桌）；`timeout_seconds=None`（不自动代答）；终局**不落第二份 run**。
  视图载荷多一格 `watch`：`active` / `paused` / `finished` / `run` / `seed` / `seq` / `seat` /
  `version` / `action` / `caption` / `detail` / `log_line` / `q` / `best_q` / `regret` / `runner_up`
  （普通会话没有这一格）。
- **「继续」**：普通 `POST /api/sessions/<id>/answer` 提交 `watch.action`（引擎 `Action` 的 JSON；
  网页走 `parse_action`，不另造语言）；提交后同一批参照参与者继续打到终局（五谷逐目标暂停照常
  逐拍推进）。**日志行** `【考卷作答】<动作>` 由 `serve._watch_narrative_entry` 挂在**被接受的那条
  应答记录**的 seq 上（只有「继续」执行之后才出现；颜色类只用叙事闭集 `act`，不新增 `cls`）。
- **前端**：开局页工具行「观战」→ `#watch-panel`（seed / seq / seat / version）→ `POST /api/watch`；
  查询串 `?watch=<seed>:<seq>:<seat>&version=<ref>` 直接开观战（报告链接的落点）。
  牌桌提示区的题注条 `#t-watch`（`syncWatchBar`）：暂停 = 题注 + 详情 +「继续」；平时只显示观战
  读数；终局「观战结束」。只读三处：`pending.js:renderPending` 在只读观战里让位给
  `renderWatchPaused`（不铺可点控件）、`modal.js:selectionEnabled` 关掉全部选择入口、
  `modal.js:syncDialog` 不弹询问窗；`preview` 接口对观战会话 400。**不做上帝视角、不加新的
  舞台 / 动效**（走牌桌既有的记录回放）。
- **报告入口**：`qreport` 的「考试反应」每行给两条链接（**看候选 / 看基线**）：
  `{watch_base}?watch=<seed>:<seq>:<seat>&version=<ref>`（`--watch-base` 换基址，缺省
  `http://127.0.0.1:8100/`）；`reactions.watch` 记 `locator / base / url_template / note`。
  top-N 仍是每组 20 条（票 06 的 `SEALED_TOP_N`）；全量 JSON 可查，可按 seed / seq / seat +
  version 再点播。旧 `reactions.watch.note` 的「票 08 生成观战局用」现在是入口链接本身。
- **测试**（`web` 票档）：`tests/test_ai_qeval.py` —— 版本答案与 sealed 旁路的随机流一致（逐询问
  叫同一个玩家）/ 题注与 Q 读数 / fail-closed / `watch_run` 的普通 run 往返（`read_run_meta` +
  `replay_journal` 字节等于记录流）/ 考试点（含）之前与参照局逐字节相同 / 复用与版本身份变化换
  后缀 / `qwatch` CLI / 报告 reaction 链接；`tests/test_web.py` —— `/api/watch` 建局与暂停
  （`pending.seq` = 考试 seq、`watch.paused`）/ 题注文本 / 作答座位视角（`self_hand` 与别人只有
  张数）/ 日志行只在继续执行后出现且挂在应答记录的 seq 上 / 只读 preview 400 / 终局不写第二份
  run / 坏输入 400；`tests/test_web_static.py`（`ui` 票档）—— 入口 / 题注条 / 只读门 / 脚本清单的静态锚。
- **不做**：不改引擎 / 不改记录流 / 不写记录流；不跑全 AI 长跑；不把 Q 接进决策；上帝视角不进
  牌桌；不做 AI 辅助高亮；不新增舞台 / 动效。

## 1.8 · 教师训练专用命名批（ai-v18-pilot2 票 02 / ai-v18-v-teacher 票 03）

`ai-v18-pilot2` 的 S2 只做新训练批登记 + 零续播选点（**不跑任何续播 / 筛选 / 复核**）；
`ai-v18-v-teacher` 票 03 另登记一批 600 副，只供其 192 点配对试点（**不训练 / 不写权重**）。
训练批是**单独闭集** `TEACHER_BATCHES`（不并入 `QEVAL_BATCHES` / `VEVAL_BATCHES` / 判决批
清单；Q 尺子的批次清单保持独立）：

| 名称 | 副数 | 用途 | 种子批 sha256 |
|---|---|---|---|
| `ddz-teacher-pilot-2` | 600 | `ai-v18-pilot2` 的零续播选点（600 → 384 个一副一点名额，216 副余量；只供本轮） | `db4e3298e247a831c1824ac6cb0c3fbcf49d4caf1b0f595d8525fb3a72181eac` |
| `ddz-teacher-pilot-3` | 600 | `ai-v18-v-teacher` 票 03 的 192 点配对试点（600 → 192 个一副一点名额，408 副余量；只供本轮） | `3e96e9babcfbd11d28394e3a33c1922c32966eff28d3db6a91712f9bf5c2deb3` |

- **派生**：`tools/ai_eval/seeds.py` 的 `derive_teacher_batch(name)`——与 Q / V 命名批同一套
  方法（输入串 `named:<name>` 取 sha256 前 16 字节作 LCG 初态；下界 97、批内间距 ≥ 97、
  主动跳过 `REGISTERED_SEED_BANDS` 全部已登记带、无身份配额、排序后 sha256）；未知名字
  fail-closed。
- **复算**：`PYTHONPATH=tools .venv/bin/python -c "from ai_eval import derive_teacher_batch;
  print(derive_teacher_batch('ddz-teacher-pilot-2').sha256);
  print(derive_teacher_batch('ddz-teacher-pilot-3').sha256)"`。
- **互斥**：与 Q 五批、`vval-1`、`ai-versions.md` §3 的全部已登记种子带以及彼此之间两两不交
  （断言在 `tests/test_doudizhu_shared.py`）；只做种子集合互斥检查，不运行任何保留批。
- **纪律**：两批各自只供本轮选点，互不借用点 / 缓存 / 标签；旧 `qeval-train-1` 的 400 副只作
  历史诊断、已看过结果的 177 副不能当新实验；不能用旧标签 / 旧缓存填新样本缺口。

## 2 · 版本与读数（票 07 登记）

正式版本行、`q-eval-v1` tag、金标一致 / canary 读数与用户审批由票 07 登记（2026-12-17：
报告 / manifest / review 字段与台账已落；**门 1 用户已签「过」**，tag `q-eval-v1`）：

| 版本 | 状态 | tag | 参照 commit | 权重 sha256 | 数据批 | dev 校准（overall） | 覆盖 | 报告 | 审批 |
|---|---|---|---|---|---|---|---|---|---|
| `q-eval-v1` | 已签（门 1 冻结） | `q-eval-v1` | `1176e6a` | `8e20aaf46b0e329280507f1f7a5f6c5009ebf4aea4cca8499ff695841f15e5d8` | train 500/500 局 / 89,794 询问（0 失败）；dev 128 局 / 23,455 询问 | log loss **0.4997** / Brier **0.1673** / ECE **0.0400**（恒先验 0.6887 / 0.2478 / 0） | 键 6,427（因素总表 7,945 键）；技能版本 181/181；技能 323/423 | `runs/ai-q-eval/q-eval-v1.html` + `q-eval-v1.report.json`（gitignored，可重生成） | 门 1 用户 2026-12-17 签「过」；门 2 已签（§2.2） |

- 拟合参数：`T = 5.0`、`b = -1.362`、`λ = 1.0`（dev 上按 log loss 从
  `0.1 … 100000` 网格选；最优拟合收敛，迭代 284）；模型只用 `qeval-train-1` 的被选动作
  样本（89,794 条，随机席位 311 / 1,500 = 20.7%），`qeval-dev-1` 不参与拟合。
  dev 按角色：地主 log loss 0.4958（Δ +0.1873）、农民 0.5024（Δ +0.1565）。
- 数据批 sha：`qeval-train-1` `071f2ae1…`、`qeval-dev-1` `5da6c7e1…`；sealed / gold 交集
  0（见报告 `leakage`）；报告 `complete: true`、失败种子 0。样本文件 sha256：
  train `3569d522…`、dev `ffcad903…`。权重模块文件 sha256 =
  `8e20aaf46b0e329280507f1f7a5f6c5009ebf4aea4cca8499ff695841f15e5d8`（= 报告
  `weights_source_sha256`）；feature manifest sha256 =
  `8fc4d587faa1296d22b8382c55a2263a69e36bc6f8100f2b976e45d7b40ba5e8`
  （`tools/ai_eval/qmanifest_v1.json`）；冻结阈值 sha256 =
  `3d36697cd6a170f22fde7004e4641a2344289fe4e0d47f8ab2977516286447e0`。
- 质量三件（`q-eval-v1`，阈值见 §1.5）：校准（dev log loss / Brier / ECE 全过）、金标
  （方向 0.609 / MAE 0.2452 / top-1 分得开 0.389 / 分支 log loss 0.6127，全过）、canary
  （两项均值 ≥ 0.02 且 CI 下界 > 0、角色同向，全过）⇒ 报告 `quality.verdict.all_passed=true`。
- 报告（票 07）：`runs/ai-q-eval/q-eval-v1.html`（单文件只读）+ `q-eval-v1.report.json`
  （全量：因素 7,945 键 / 技能 423 / 质量三件 / 可疑项 / sealed-2 的 top-N reaction / review）
  ——gitignored、可重生成；复算：
  `PYTHONPATH=tools .venv/bin/python -m ai_eval qreport`（`--json` 打印全量）。
  可疑项（口径见 §1.6）：方向与锚相反 **125**（126 减去共线的 `s|alive|self`）、低覆盖但
  偏离大 **10**、变动大 **283**；状态：学到 6,255 / 保持锚 1,555 / 可疑 135；恒定 / 共线 1
  （`s|alive|self`）；技能：学到 220 / 仍在锚上 137 / 可疑 66。
  review 约束违反项（总效应 + 覆盖门槛判法，见 §1.6）：打敌 2（期望伤害 / 伤害牌底价，都是
  覆盖足的微小差）；其余 9 项为「不判」（低覆盖 8 + 共线 1），另有 12 项通过；`help-target-order`
  与 `state-relation-sign` 均通过（`帮助座位` 总效应 +0.404 vs −1.082）。不改拟合权重 / 锚。
- **门 1**：用户 2026-12-17 审报告后签「过」（签收写进 `tools/ai_eval/qreview.json` 的 `gate1`
  = `passed`、本表 + 报告 `review.gate1`；已打 tag `q-eval-v1`）。判据修正后的报告上标红只剩
  打敌 2 条微小差（期望伤害 −0.038、伤害牌底价 −0.112 分），用户按噪声接受；未改锚 / 权重。
  `q-eval-v1` 冻结后跨 `ai-vN` 共用；Q 不进决策路径。
- **不做**：不改身份局路径、不写记录流、不拿 sealed 调参；权重模块里的
  `Q_EVAL_V1_STATUS = 'draft'` 保持拟合产物字面量（理由见 §1.6 末）。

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

## 3 · 收口（票 09）

### 3.1 · 三处回写（spec §9）

| 落点 | 内容 | 钉住它的断言 |
|---|---|---|
| 本文件（§1 / §2） | 五个命名批次的副数 / 种子批 sha256 / 派生与纪律（§1）；`q-eval-v1` 版本行：tag `q-eval-v1`、权重 sha256 `8e20aaf4…`、数据批、校准 / 金标 / canary、报告路径、门 1 / 门 2 签认（§2） | `tests/test_doudizhu_shared.py::test_the_qeval_ledger_and_seed_band_registry_record_every_batch` |
| `docs/agents/ai-versions.md` §3 | `Q 尺子命名批` 一行（五个名字 + 副数 + 指向本文件 §1）；同表的 `PvE 基准带 6101..6106` 补行（与 `REGISTERED_SEED_BANDS` 镜像）；非重叠断言 = 五批两两不交 + 与每条已登记带不交 | `tests/test_doudizhu_shared.py::test_qeval_batches_miss_every_registered_seed_band_and_each_other` |
| `GLOSSARY.md` | **Q 尺子** / **考卷** / **考试点** / **K 步考试** 四条（「AI 档位与判据」）；`Q 读数` / `决策质量` / `局势打分` 既有条目不重写 | 词条正文；`tests/test_dev_docs.sh` 的「GLOSSARY.md 词条只写定义与 `_Avoid_`」守卫 |

- 指针只加必要的：`docs/agents/ai-versions.md` §3 已指向本文件；`docs/agents/frontend-map.md`
  的 `watch.js` 行指向考卷只读观战（票 08）；`docs/agents/ai-adaptation.md` **不加**（Q 尺子
  不进决策路径、不改 AI 适配契约）。
- AI 版本台账（`docs/agents/ai-versions.md` §6）的既有行**不改**；`ai-v15` 是票 13（D4 公开身份
  约束）的版本行，不是 Q 尺子读数的晋级。

### 3.2 · 测试登记（票档 / 全量分流）

| 文件 | 票档 | 内容 |
|---|---|---|
| `tests/test_ai_qeval.py` | `web` | Q 读数 / 斗地主 profile / qexam / 采集与拟合 / 金标 / sealed / canary / 报告 / 观战 / D4 考试点回归 |
| `tests/test_doudizhu_shared.py` | `web` | 共享发牌器 / 五批派生与互斥 / 台账与种子带登记 |
| `tests/test_web.py`（观战段） / `tests/test_web_static.py`（观战段） | `engine` + `web` / `ui` | 票 08：`/api/watch`、暂停 / 题注 / 继续、只读门与静态锚 |
| `tests/test_ai_train_fit.py` / `tests/test_ai_weights_parity.py` / `tests/test_ai_cases.py` | 仅全量档 | 票 13：D4 约束 / 配分 parity / D 类用例 |

- 重活（500 局采集 / 拟合 / 金标 / sealed / canary）**不进票档**；门禁只跑小夹具 / 结构断言
  （spec §3 注）。
- `bash tests/test_gate_tiers.sh` 覆盖自检：新测试文件必须登记票档或 `FULL_ONLY`（未登记即红）。

### 3.3 · 收口检查

- **无新读点 / 无决策改动**：本票只改文档（本文件、`ai-versions.md`、`GLOSSARY.md`、票面），
  `src/sgs/` 与 `tools/` 未动；Q 不进决策路径由 `tests/test_ai_qeval.py` 的以下断言继续钉住：
  `test_the_heuristic_never_imports_the_q_readout`、
  `test_the_q_readout_never_imports_the_engine_or_hidden_state`、
  `test_q_readout_does_not_move_a_same_seed_doudizhu_game`、
  `test_the_golden_replays_are_byte_identical_after_the_q_readout_lands`。
- **无残留临时脚本**：仓库树里没有未跟踪脚本（探针 / 生成器在 gitignored `.scratch/ai-qeval/`，
  票面引用保留：`gen_manifest_v1.py`、`d4_rollout.py`）。
- **门禁 / 窗口**：文档-only 的提交按 `tools/gate-staged.sh` 跳过门禁；窗口记录见票 06 / 07 / 08
  的 `Human: 过`、票 13（ai-v15）的 `Human: 过` 与 §2 的门 1 / 门 2 签认；本票
  `Human: 不适用:文档/登记，无人工档`。

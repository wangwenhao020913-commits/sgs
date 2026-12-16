# Q 尺子台账（ai-qeval）

**何时读**：要回答"这批 Q 读数来自哪批种子 / 哪个 `q-eval-vN`、谁签的"的时候。本文件是
`ai-qeval` effort（`.scratch/ai-qeval/spec.md`）的**稳定台账**：命名批次（种子登记）与
`q-eval-vN` 版本行（commit / 权重 sha / 数据批 / 读数 / 报告路径 / 用户审批 / tag）。

> 本文件由票 02 开：现登记 §1 的四个命名批次与 §1.1 的共享发牌器落点。版本行由票 04–07
> 追加（**未到就写空，不预填**）；种子带的全局口径仍是 `docs/agents/ai-versions.md` §3
> （本文件的批次也抄进那一张表）。

## 1 · Q 尺子命名批次（种子登记，2026-12-16 票 02）

四个批次都是**斗地主 3 人**（`Mode.PVE`、`PveConfig.variant == "doudizhu"`）的批，
**名字派生、副数写死、可复现**（spec §2.3 / §8.1）：

| 名称 | 副数 | 用途 | 种子批 sha256 |
|---|---|---|---|
| `qeval-train-1` | 500 | 拟合行为 Q（全 AI 自弈；约 20% 随机席位，票 04） | `071f2ae1969fc0e46ec4048b6024b43563c365e3442c53becbea0d6eee40fd1c` |
| `qeval-dev-1` | 128 | 校准 / 模型选择（留出，不参与拟合） | `5da6c7e15e9d52a40b80f6043631ee312201d1010ed9121373610c72b4752e25` |
| `qeval-gold-1` | 25 | 抽 50 个金标决定点（票 05） | `d05546586cd8cfd92a6ea01a3f092372e0e9dd9f432b397b1a2ae2627043a0f9` |
| `qeval-sealed-1` | 768 | sealed 考卷 / 胜率护栏（票 06）；**一次用后退役** | `aaa310fd59a712fd2bed11baf6895a0f294e7cf306ca34577f1560c314b64f8b` |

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
- **互斥**：四批两两不交，且与 `ai-versions.md` §3 的每条登记带不交；断言在
  `tests/test_doudizhu_shared.py`（含上面的四行 sha256 与 `docs/agents/ai-versions.md` §3 的指针）。
- **纪律**：`qeval-dev-1` 不参与拟合；`qeval-sealed-1` 不参与拟合 / 调参、看后不拿来换参重考
  （否决即换新 sealed 批，新名字要登记进 `QEVAL_BATCHES` 与本表）；`qeval-gold-1` 只用于金标
  rollout 验证，不作 sealed 考卷。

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

## 2 · 版本与读数（待票 04–07 追加）

现尚无 `q-eval-vN` 版本行（权重与 feature manifest 进 git，报告落 `runs/ai-q-eval/`，tag 与
报告、校准 / 金标 / canary 读数、用户审批由票 07 登记）。

# 票 08：历史快照混入的单变量消融（已收口）

Type: research
Status: resolved
Blocked by: 07
Human: 过

> **这是方案，不是执行授权。** 不启动新训练、不启动新确认评测、不改模型 / 超参 / 门槛。
> 原定 **2 个百分点目标**保持不变，不得事后降低。只有用户签收本方案并另行授权后，才进入
> 实现票；实现完成并再次授权前，不跑训练。

## 0. 推荐摘要

| 项 | 推荐 |
|---|---|
| 对照组 | **复用**原 `neural-ppo-1` / `neural-ppo-2` 的 4k→24k 混合快照线（条件见 §2） |
| 实验组 | 两条新分支 `ppo-1-nosnap` / `ppo-2-nosnap`，从各自 4k checkpoint 分叉到 24k |
| 唯一变量 | 4k 后对手混合 `p=0`，两个非学习座位全程 v16；其余训练规则不变 |
| 起点 | 原 4k checkpoint 的权重 + AdamW 状态 + 原 batch seed + 原 line RNG 标识 |
| 选模 | 复用 `neural-dev-1` 512 副；BC/BC+/原 control 行与 4k 行复用，新分支 8k–24k 新评测 |
| 确认 | 新 `neural-final-2` 4,096 副，六臂：BC、BC+、两条 control、两条 no-snapshot |
| 主判据 | 原定 2pp 门槛原样保留：no-snapshot PPO−BC ≥2pp 且 95% 下界 >0；−BC+ 下界 >0；两线各为正 |
| 附加读出 | no-snapshot − mixed control（按副配对，作为单变量机制读数，不替代 / 不降低 2pp 门槛） |
| 预算 | 推荐方案约 **45,477s**（含 1 块对照等价预检与 3,600s 预留），在原 24h 余额 66,531s 内；建议 cap 50,000s |
| 现在能做 | 只做方案审阅；**不实现 fork、不登记新 seed batch、不跑任何对局** |

## 1. 要回答的问题

在相同 4k 起点、相同训练种子、对等预算和相同其余训练规则下，从 4k 起关闭历史快照
混入（所有非学习座位固定 v16）会不会改变最终强度？

预期判读：
- 若 no-snapshot 明显优于 mixed control，且仍达到原 2pp 门槛 → 支持“历史快照混入是拖累”，
  仍只是下一轮候选，不等于可上线。
- 若 no-snapshot 不比 control 好 → 本实验不支持“关快照能解决问题”，不应继续用此变量解释
  负结果。
- 若两线条方向相反或确认覆盖不足 → 写“暂不能定位”，不推机制。

## 2. 可复用性核实

### 2.1 资产层：4k 状态完整

| 项 | PPO-1 | PPO-2 |
|---|---|---|
| 4k checkpoint | `block-0003-inv-01` | `block-0003-inv-01` |
| 4k 权重 sha256 | `9fee0bc26e8b…` | `d195390d0a7a…` |
| 4k AdamW sha256 | `10124a5c4234…` | `8c68b9f75f99…` |
| optimizer_step | 2,072 | 2,040 |
| completed_blocks / 前缀摘要 | 4 / 有 | 4 / 有 |
| 训练 seed 批 | `neural-ppo-1` | `neural-ppo-2` |
| 4k 后 control 24 块 | 全部存在 | 全部存在 |
| 原 dev（6 个 4k 检查点） | 全 | 全 |

- `block-0004` 的 `weights_before` 分别等于上面的 4k 权重；旧 control 的 4k→24k 链完整。
- 动作采样 RNG 是每局 seed 派生子流；对手混合、PPO epoch 顺序分别由 seed / line / block /
  epoch 派生，没有需要保存的全局 RNG 状态。
- 因此“从 4k 完整分叉”所需的状态在**资产层**足够：4k 权重 + AdamW + seed 批 + 原 line RNG
  标识 + 块号。

### 2.2 当前代码层：不可直接分叉

- `run_ppo_line` 只支持两种起点：从 BC（block 0）新建，或 `resume=True` 续跑**同一条线**
  自己的最新 checkpoint；没有“从别的 run 的 4k checkpoint 新建分支”的接口。
- 快照混入表 `_OPPONENT_MIX_TABLE` 是写死的，当前没有关闭快照的配置项。
- 新分支若直接沿用原 line 但换 run 名，登记身份、环境摘要、line manifest / 前缀
  `block_digests`、dev 历史与最终资格都需要新的 fork 协议支持。
- 最终评测当前固定 4 臂、固定 `neural-final-1`；六臂新确认集也需要新的最终评测协议。

**结论**：原混合对照**有复用基础，但现在不能直接复跑/分叉**。复用前必须实现 fork 与
snapshot-off 支持，并通过下方的对照等价预检；不能只把 4k 权重塞进一个新 optimizer 就开始。

## 3. 推荐设计：两条配对分支

### 3.1 训练

- 从原 `ppo-1` / `ppo-2` 的 4k checkpoint 分别建立 `ppo-1-nosnap` / `ppo-2-nosnap`。
- 每条新分支：
  - block 4–23，共 20 个 1,000 局块、20,000 新训练局；
  - 同一 batch seed（`neural-ppo-1` / `neural-ppo-2`）、同一原 line RNG 标识、同一 block /
    epoch / batch 顺序；
  - 4k 后辅助模仿为 0；
  - 对手混合 `p=0`，两个非学习座位均为 v16；
  - 其余冻结项不变：1,000 局/块、4 epoch、batch 256、AdamW lr/wd/betas/eps、clip 0.2、
    grad clip 0.5、value coef 0.5、无 GAE / entropy。
- 快照 S1…S5 的**创建**可以保留为谱系（不参与动作选择）；真正关闭的是快照座位的参与。
  这不是训练规则变化；若实现选择不保存快照，也不影响对手行为。
- 仍需保留原 8k / 12k / 16k / 20k / 24k 检查点和原早停规则；训练到 24k 还是提前早停，
  由原冻结规则决定。

### 3.2 为什么复用旧 dev

- 原 `neural-dev-1`（512 副）是**开发/选模集**，不是确认集。本方案建议继续用它：BC/BC+
  基线、原 control 六个检查点与原 4k 结果均可复用；新分支只需新评测 8k–24k 五个检查点
  （4k 模型与 control 完全相同，其 4k 开发结果可继承）。
- 这样保持原开发选模/早停/平分规则不变，且新确认集保持未读。若用户要求全新开发集，
  需另立新 seed batch、重跑 BC/BC+ 与 control 的开发臂，预算另算。
- 原控制组的选择结果是 4k（PPO-1）/ 24k（PPO-2）；新分支按同一规则选自己的最佳。
  若新分支最佳仍为 4k，那么它与 4k 起点等价，这也是实验结果的一部分。
- **不得为了让 no-snapshot 达到 2pp 而改选 24k 或其它检查点**；选模只按原冻结规则，否则
  2pp 门槛与“单变量”同时失效。

### 3.3 新确认集

- 建议注册新命名批 **`neural-final-2`**：4,096 副，作为唯一确认集。按现有 seed 派生顺序
  追加，不改变已登记批；**提案 sha256**：
  `4c80db3dae9c743083b31e9ab2eb98b5d3dcf1243c45b1cef3c7a5618f352f4e`。
  该批的注册代码、seed 清单、固定 sha 在实现票中落地；本方案阶段未写入 `seeds.py`。
- 六臂：BC、BC+、原 mixed control 的两线最佳、no-snapshot 两线最佳。
- 每副六臂同 seed、同白板属性、同身份、同座位变化，焦点席 0、另两席固定 v16；
  4,096 副只读一次。不使用原 `neural-final-1`。
- 该确认集不得参与选模、早停、参数选择或任何中间观察。

## 4. 判据

### 4.1 保留的原 2pp 门槛（主判据不变）

在 `neural-final-2` 上，以 no-snapshot 两线合并的 PPO（逐副两线均值）：
1. PPO−BC 点估计 ≥ **+2pp**，且双侧 95% 配对 bootstrap 下界 > 0；
2. PPO−BC+ 的 95% 下界 > 0；
3. 两条 no-snapshot 线各自相对 BC 的点估计为正。

沿用原口径：逐副配对、10,000 次、seed `20261220`、六臂共用同一组重采样、线性插值；
不做多重性校正，1–3 同时成立才算达到原门槛。**不降低到 1pp。**

### 4.2 单变量机制读数（附加，不替代）

在同一确认集的同副六臂行上，报告：
- 两线合并的 `no-snapshot − mixed control` 逐副配对均值与 95% 区间；
- 两条线各自的 same contrast。

它是“关闭快照混入”的直接读数；若区间跨 0 不写“关快照有用”；若为负也不能用原 2pp
门槛通过来掩盖。原 2pp 门槛仍是扩展门槛和产品方向的唯一硬门。

## 5. 对照复用条件：先做一个块的等价预检

因为原 control 在旧 commit 上训练，而新分支需要新代码，直接混用会把“代码版本差异”与
“关快照”混在一起。**复用不是默认成立，必须过预检**：

1. 实现 fork + snapshot-off 支持；在**快照仍开启**的配置下，用原 4k 权重 + AdamW + 原
   seed + 原 line RNG 标识，从 block 4 跑 1 个块（每线 1,000 局）。
2. 与旧 control 的 block-0004 逐项比对，**缺一不可**：块后模型权重 sha、块后 AdamW 状态
   sha、optimizer_step、`block_digest` / 块摘要链、块报告、逐局账本与最终哈希、B/C 分派和
   实际 1,000 局结果；以可复算的冻结值冻结比对。只比块后权重不足以证明后续优化器轨迹等价。
3. 通过：旧 control 的 4k→24k 原样作为 mixed control；不重跑 20k control，不重复计旧局。
4. 不通过：旧 control 只能算历史参照，不能作配对对照；必须停止，重新申请预算重跑
   两条 control 分支（与 treatment 同代码、同起点、同种子）。该回退不是本方案的默认可执行项。

预检按新增训练计 2,000 局、约 1,408s，已含在总预算内，结果不进正式确认集。

## 6. 预算（保守规划）

口径沿用票 04/短测：worker 每局秒数、无并发折扣；本方案的新训练 / 新 dev / 新 final
均为单神经席 B 组，control 预检按旧 block 4 的实际 B/C 组。`tB=0.500151519s/局`。

| 项目 | 新局数 | 规划秒 |
|---|---:|---:|
| no-snapshot 训练（2 条 ×20k，B 组） | 40,000 | 25,616 |
| 新 dev 检查点（2×5×512；4k 行继承） | 5,120 | 2,561 |
| 新最终确认（6 臂×4,096） | 24,576 | 12,292 |
| control 等价预检（2×1,000，旧 B/C） | 2,000 | 1,408 |
| 预留 / 重试余量 | — | 3,600 |
| **合计** | **71,696** | **45,477** |

- 原 24h 账本在票 05 结束后余额 **66,531s**；推荐方案含预留后仍有约 **21,055s** 余量。
  建议票 08 的 cap 预注册为 **50,000s**（仍低于余额）；若用户要单独另设 24h 上限，另签。
- 不跑 control 20k 是方案能放入余额的关键；若等价预检失败而重跑两线 control，预计再加
  约 **30,106s**；连同已花预检与预留，累计约 **75,583s**（不重跑 control 的基线方案为
  45,477s），超过剩余 66,531s，必须另申报预算，不得先跑。
- 失败尝试 / 重试仍计账，不自动重跑；新训练、新确认评测各自有独立 guard / ledger。
- 新确认集 seed 推导、注册与检查的算力可忽略，不另计大项。

## 7. 实现前置（只有签收后才做）

1. `ppo.py`：4k fork 模式（源权重 + AdamW + 前缀摘要 / seed 批 / line RNG 标识）；
   snapshot-off 对手表；新 fork 登记与环境；不得改变旧 control 和原训练数学。
2. `registry.py` / line manifest：新分支协议、来源绑定、前缀不计新局、续跑 / 防重。
3. `seeds.py`：登记 `neural-final-2` 4,096 并冻结 sha；不得改变已有批。
4. `eval.py`：六臂新最终确认、原两共同主判据与新增 direct 读出的报告 / 核验。
5. 测试：4k 状态完整性、line RNG 等价、p=0、无快照座位、六臂同副、旧 control 行复用、
   预算 / 账本 / 不重复计局。
6. 实现完成后另交窗口卡；训练和确认评测仍要再次授权。

## 8. 停止与不做

- **本方案阶段**：不实现 fork、不登记新 seed batch、不跑训练、不跑确认、不改模型 / 门槛。
- 若实现后对照等价预检失败，停报，不把旧 control 当配对对照。
- 若预算 / 账本 / 数据绑定失败，停报，不补样、不改判据、不静默重试。
- 不新增复杂武将；不改 hyperparameters / optimizer / value / aux / selection；不使用原
  `neural-final-1` 确认集；不把开发读数写成确认结论；不把相关性写成因果。

## 9. 待用户签收的 4 个决定

1. 复用原 mixed control（先做 1 块对照等价预检；失败即停，不自动重跑两线 control）。
2. 复用 `neural-dev-1` 做开发选模（新分支只新评 8k–24k 检查点；4k 行继承）。
3. 新确认集 `neural-final-2` 4,096 副、六臂、原 2pp 门槛不变；direct contrast 作为附加读数。
4. 预算采用剩余 24h 余额内的 45,477s 规划 / 50,000s cap；任何回退重跑需另授权。

## Comments

- 2026-12-22 审批意见（有条件通过，**未授权实现/训练**）：四项可签收：复用原 mixed control
  并做一块等价预检、复用 `neural-dev-1`、新建 `neural-final-2` 六臂并保留原 2pp、45,477s
  规划 / 50,000s cap。按审批意见已补入 §5 预检验收口径：除块后权重外，必须同时比对块后
  AdamW 状态、`optimizer_step`、block digest / 块报告、逐局账本、B/C 分派与实际 1,000 局
  结果；只比权重不足以覆盖优化器轨迹。预检 2,000 局已含在 45,477s 内；失败即停，不自动
  重跑 20k control。本票仍未实现、未启动；票 07 最终签收后再另开实现票。
- 2026-12-22 用户授权开实现票；实现票为 [`08a-snapshot-ablation-implementation.md`](08a-snapshot-ablation-implementation.md)。
  08a 完成代码 / 测试实现（见其 Comments），用户已签收并提交 `c2ead399`；**未跑全量、未
  启动训练 / 预检 / 开发 / 最终评测**。§5 的对照等价预检执行、block-0004 逐项比对与冻结
  报告留给下一授权窗口；正式六臂最终确认前必须先补齐并通过该预检。
- 2026-12-22 用户授权开 08b 并实现 snapshot-on 预检路径、语义等价投影、冻结基准与
  final-2 强制门禁（见 [`08b-preflight-equivalence.md`](08b-preflight-equivalence.md)）。
  **仍不启动预检 / 训练 / 评测**；实际两线各 1 块预检留待下一授权窗口。
- 2026-12-22 授权 2,000 局预检并启动后，预检在 **0 局**时因 08a 来源前缀校验遗漏
  `bc_weights_sha256` 失败并停报（失败登记留在 `runs/neural-ppo-1-preflight`，无对局 / 账本）；
  未自动重试、未跑 final，等待修复与重跑授权。详见 08b Comments。
- 2026-12-22 用户选择修复来源前缀校验：补齐 `bc_weights_sha256` 并加回归测试；仍未提交、
  未重跑预检；失败登记保留。
- 2026-12-22 修复 `e68de6c7` 后用新 run 名重跑预检成功：两线各 1,000 局、语义摘要匹配旧 control 冻结基准；0 局失败登记保留。未启动 final-2 / 训练。
- 2026-12-22 用户授权两条 no-snapshot treatment 训练线（ppo-1-nosnap / ppo-2-nosnap）：
  从旧 control 4k fork、snapshot-off、跑到 24k 或早停，8/12/16/20/24 新开发检查点并选模；
  不启动 final-2。训练脚本以票 08 §6 的 25,616s 训练 + 2,561s 新 dev 预算拆分、50,000s cap
  预检，代码保持 `e68de6c7` 清洁。
- 2026-12-22 两条 no-snapshot treatment 训练完成：均 `completed_blocks=24`，各 20,000 新局，
  最佳检查点均为 4k（ppo-1 `9fee0bc2...` / ppo-2 `d195390d...`）；ticket08 实入账
  10,800.54s。final-2 就绪检查通过，实际未启动；已准备桌面快捷方式与命令行入口，等待用户
  自行启动。
- 2026-12-22 final-2 首次启动失败：682/24,576 局后，阶段 guard 预计 13,527.2s 超过
  final cap 13,521.2s；`neural-final-2` 一次性消费标记已落盘，失败 run 无 report。
  未自动重试、未改代码/判据；按仓规停报，等待用户决定。详见
  [`ticket08c-final2-failure.md`](ticket08c-final2-failure.md)。
- 2026-12-22 用户决定：先停，682 局不作结果；选择路径 2（仅对 neural-final-2 一次例外重读，
  不批准直接提高 cap 重跑），要求先交最小方案卡，签收后才实施。方案卡：
  [`ticket08c-final2-retry-plan-card.md`](ticket08c-final2-retry-plan-card.md)；本轮未修代码、
  未启动 final-2/预检/训练。
- 2026-12-22 按用户签收方案完成技术重试实现：guard warmup/单位修复、final-2 技术重试入口、
  runtime commit-scope 约束、双 commit 预算、旧失败证据检查、新 marker/run 与新例外记录
  生成器；目标测试通过。**未提交、未生成正式例外记录、未启动 final-2 / 预检 / 训练**；
  实现窗口卡见 `ticket08c-final2-retry-window-card.md`，待用户验收。
- 2026-12-22 用户验收实现窗口卡后，按要求提交 evaluation-only commit `d96f36b5`，生成例外记录并仅启动一次 `neural-final-2-eval-retry-1`；完整重跑 24,576 局完成（0 错误 / 0 重试），用户验收结果并指示本票收口。详见下方 Answer 与结果报告。

## Answer

2026-12-22 本票验收通过并收口。研究问题“4k 后关闭历史快照混入是否会改变最终强度”已完成六臂只读确认，结果为**未达到原 2pp 门槛**（`criteria_not_met`），未满足扩展门槛，不进入扩展方向。

- 代码提交：`c2ead399`（08a）、`20132d62`（08b）、`e68de6c7`（preflight 来源修复）、`d96f36b5`（warmup / 单位口径修复与一次技术重试入口）。
- 数据：训练 commit `e68de6c7`、评测 commit `d96f36b5`；`neural-final-2` 4,096 副 × 6 臂 = 24,576 局；`neural-final-2-eval-retry-1` 完整重跑 `complete`，0 errors / 0 retries，wall 1,814.930s；首次失败尝试的 682 局未进入结果或分母，旧失败证据保留。
- 主判据：两线合并 PPO−BC **+0.342pp**（95% CI [−0.403, +1.111]），未达 ≥+2pp 且下界 >0；PPO−BC+ **+0.146pp**（95% CI [−0.830, +1.086]），下界未大于 0；两条线相对 BC 点估计为正（+0.171 / +0.513）。整体 `criteria_not_met`。
- 附加机制读数：`no-snapshot − mixed control` **−0.293pp**（95% CI [−0.793, +0.208]），区间跨 0；不支持“关快照能提升 / 解决问题”，也不能写成“关快照有害”。
- Guardrail 未触发；角色风险 / 位置风险未触发；两条 no-snapshot 线按开发选模均取 4k。
- 审计：ticket08 实际入账 **12,673.750s / 50,000s cap**；24h 累计已入账 **32,211.414s**。完整结果报告见 [ticket08c-final2-result-report.md](../ticket08c-final2-result-report.md)。

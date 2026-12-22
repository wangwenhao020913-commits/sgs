# 票 08 final-2 结果报告（retry-1）

- **日期**：2026-12-22
- **运行**：`neural-final-2-eval-retry-1`
- **样本**：4,096 副 × 6 臂 = **24,576 局**（完整重跑）
- **状态**：`complete`；`errors=0`；`retries=0`
- **主决定**：`criteria_not_met`（未通过预注册的原 2pp 门槛）

## 结论摘要

- 相对 BC 的共同主判据未通过：两线合并 PPO 相对 BC **+0.342pp**，95% CI
  **[−0.403, +1.111]pp**；点估计未达到 **+2pp**，下界也未大于 0。
- 相对 BC+ 的共同主判据未通过：两线合并 PPO 相对 BC+ **+0.146pp**，95% CI
  **[−0.830, +1.086]pp**；下界未大于 0。
- 两线方向条件通过：`ppo-1-nosnap` 相对 BC **+0.171pp**、`ppo-2-nosnap`
  相对 BC **+0.513pp**，均为正；但两条线各自的区间均包含 0。
- 附加单变量机制读数未显示正向作用：两线合并 `no-snapshot − mixed control`
  **−0.293pp**，95% CI **[−0.793, +0.208]pp**，区间跨 0。按预注册口径，不能写成
  “关快照有用”，也不能据此写成“关快照有害”；机制定位证据不足。
- 预注册 guardrail 未触发；BC+ 未判为 control_weak。但这**不等于** BC+ 与 BC 等价。
- 角色分层风险、位置分层风险均未触发。
- 两条 no-snapshot 线的开发选模最佳检查点均为 4k；最终 `ppo-1-nosnap` 与
  `ppo-1` 使用同一个 4k 权重，因此该线的 direct contrast 为机械性的 0，不能作为
  独立的正向证据。

**判读边界**：按票 08 预注册规则，本次结果不支持“关闭历史快照混入能提升最终强度”，
也不满足扩展门槛；不能事后降低 2pp、改选检查点或以 direct 读数替代主判据。

## 执行与审计

| 项 | 值 |
|---|---|
| 运行 / 协议 | `neural-final-2-eval-retry-1` / `ticket08-six-arm-final-v1` |
| 开始 / 结束（UTC） | 2026-12-22 09:44:53 / 10:12:33 |
| 壁钟耗时 | 1,814.930s（约 30 分 15 秒） |
| 错误 / 重试 | 0 / 0 |
| 训练代码 commit | `e68de6c74d7204bddedf46d266bef07a9f992a23` |
| 评测代码 commit | `d96f36b59bc80b2a79a1432545b4951eae247bba` |
| 对照等价预检 | `ticket08-control-equivalence-v1` / `passed` |
| 种子批 sha256 | `4c80db3dae9c743083b31e9ab2eb98b5d3dcf1243c45b1cef3c7a5618f352f4e` |
| 本次实际入账 | 1,814.930s |
| ticket08 累计已用 | 12,673.750s / 50,000s cap |
| 24h 累计已入账 | 32,211.414s |

- 本次评测是一次完整技术重试，未复用首次失败尝试的 682 局；该失败记录无 report、
  无结果行，未进入任何结果或分母。旧 marker、失败 run、旧 ledger attempt 保持原样。
- 技术重试例外记录：`/mnt/d/sgs-neural/ai-neural-pilot/authorizations/ticket08/final2-technical-retry-1.json`，sha256
  `855dbff8176937d20f194c9b15233440fb2647a5c011b793e174e95fc5712960`。
- 六臂逐副共用同一种子批与同一组重采样；方法为双侧 95% paired percentile bootstrap，
  10,000 次，seed `20261220`，线性插值，不做多重性校正。

## 六臂结果

胜率为该臂作为焦点席时的胜局 / 4,096；没有和局。

| 臂 | 角色 | 最终检查点 | 权重 sha 前缀 | 胜-负 | 胜率 |
|---|---|---|---:|---:|---:|
| `ppo-1` | mixed control | 4k | `9fee0bc2…` | 2,294-1,802 | 56.006% |
| `ppo-2` | mixed control | 24k | `33162c7c…` | 2,332-1,764 | 56.934% |
| `ppo-1-nosnap` | no-snapshot | 4k | `9fee0bc2…` | 2,294-1,802 | 56.006% |
| `ppo-2-nosnap` | no-snapshot | 4k | `d195390d…` | 2,308-1,788 | 56.348% |
| `bc` | 基线 | — | `78c44718…` | 2,287-1,809 | 55.835% |
| `bc_plus` | 基线 | — | `0dc0f88d…` | 2,295-1,801 | 56.030% |

补充：两条 no-snapshot 线均完成 24 个块（各新增 20,000 局训练），按原开发选模规则
选出的最佳检查点均为 4k。`ppo-1-nosnap` 与 `ppo-1` 最终权重相同；`ppo-2-nosnap`
使用 4k 权重，而 `ppo-2` 使用 24k 权重。

## 主判据

判定条件按票 08 原样执行：两线合并 PPO−BC 需 ≥ +2pp 且 95% 下界 >0；
PPO−BC+ 需 95% 下界 >0；两条 PPO 线各自相对 BC 点估计 >0。三者同时成立才通过。

| 条件 | 观测 | 判定 |
|---|---|---:|
| PPO−BC 点估计 ≥ +2pp | **+0.342pp** | 未通过 |
| PPO−BC 95% 下界 > 0 | **−0.403pp**（CI [−0.403, +1.111]） | 未通过 |
| PPO−BC+ 95% 下界 > 0 | **−0.830pp**（CI [−0.830, +1.086]） | 未通过 |
| `ppo-1-nosnap`−BC > 0 | **+0.171pp**（CI [−0.659, +1.025]） | 通过 |
| `ppo-2-nosnap`−BC > 0 | **+0.513pp**（CI [−0.366, +1.392]） | 通过 |
| 整体 | — | **未通过（`criteria_not_met`）** |

精度参照：观测均值 +0.342pp，SE 0.383pp，约 95% 半宽 0.751pp；预注册目标仍为 2pp。

## 附加机制读数

| 对比 | 均值（pp） | 95% CI（pp） | 读法 |
|---|---:|---:|---|
| no-snapshot 合并 − mixed control 合并 | −0.293 | [−0.793, +0.208] | 区间跨 0，未显示正向机制 |
| `ppo-1-nosnap` − `ppo-1` | 0.000 | [0.000, 0.000] | 两边使用同一 4k 权重，机械性 0 |
| `ppo-2-nosnap` − `ppo-2` | −0.586 | [−1.587, +0.415] | 区间跨 0，不能写成有害或有用 |
| mixed control 合并 − BC | +0.635 | [−0.183, +1.453] | 对照相对基线读数，非主判据 |

按方案：direct 读数只作单变量机制读数，不替代、不降低原 2pp 门槛；区间跨 0 不写
“关快照有用”；为负也不能用原门槛通过来掩盖。

## 辅助诊断与安全门

- **guardrail**：`not_triggered`；`control_weak=false`。报告同时声明不能声称 BC+ 与 BC
  等价。
- **角色风险**：`risk=false`（farmer / landlord 均未触发）。
- **位置风险**：`risk=false`（first_farmer / landlord / second_farmer 均未触发）。
- **票 03 参照敏感性**（只作参照，不进入本确认判据）：BC+−BC +0.7pp，
  CI [−1.2, +2.6]，1,000 副。
- **价值头诊断**：可用；总体 Brier 0.1976、ECE 0.0428，覆盖 24,576 行、799,031 个
  预测。只作辅助，不设门、不参与选模或主判定。

## 追溯

以下路径相对实验根 `/mnt/d/sgs-neural/ai-neural-pilot/`：

- 完整报告：`runs/neural-final-2-eval-retry-1/report.json`
  （sha256 `a85c1a5409edfd80d0f3b432cc5725b4126367d892e15702dcbd479a028fe7b8`）
- 逐局结果：`runs/neural-final-2-eval-retry-1/games.jsonl`
- 运行日志：`runs/ticket08-final2-retry-logs/final2-retry-1-20261222T094427Z.log`
- 技术重试例外记录：`authorizations/ticket08/final2-technical-retry-1.json`

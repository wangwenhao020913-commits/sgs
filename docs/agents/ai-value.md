# 局势打分台账（ai-value）

**何时读**：要回答"这个局势打分（V）读数来自哪个 `v-eval-vN` / 哪批验证种子 / 谁签的"的时候。
本文件是 `ai-value` effort（`.scratch/ai-value/spec.md`）的**稳定台账**：V 验证批的种子登记
（§1）与 `v-eval-vN` 版本行（§2：来源 Q 版本 / b / T / 权重 sha / 验证批 / 报告路径 / 读数 /
用户审批 / tag）。种子带的全局口径仍是 `docs/agents/ai-versions.md` §3（本文件的批次也抄进
那一张表）。**正式词仍是 `GLOSSARY.md` 的「局势打分」**；`V` 只是口头简称，本 effort 不新增
V 的正式词；`ai-v18-v-teacher` 的离线研究术语（可能局面 / 短推演观测点 / 教师选择规则 C /
隔离驱动 / 研究随机流）在 `GLOSSARY.md` 另立词条（spec §2.1 / Q20）。

> 本文件由票 03 开。`v-eval-v1` 是 `q-eval-v1` 的 `s|` 局面项派生读数：**只读、不进产品决策、
> 不训练、不改 Q**（唯一例外：`ai-v18-v-teacher` 的离线研究选择规则 C；见 §2 例外说明）。
> 侦察证据在 `.scratch/ai-value/summary.md` / `recon-1.md` / `recon-2.md`
> （dev-1 只作侦察；正式验证只认 `vval-1`）。

## 1 · V 验证批（种子登记，2026-12-17 票 02）

| 名称 | 副数 | 用途 | 种子批 sha256 |
|---|---|---|---|
| `vval-1` | 256 | 局势打分（V）的独立验证批（全参照启发式；`ai-value` spec §2.4）；**不是评估判决带** | `f8f6a6d0a9a89e02e8c379a1bb01388e5924236104a82983e447b4b26ff22d6a` |

- **派生**（`tools/ai_eval/seeds.py` 的 `derive_veval_batch(name)`）：名字必须已在
  `VEVAL_BATCHES`（`{"vval-1": 256}`）登记（未知名字 fail-closed）；与 Q 尺子命名批同一套
  `named:<name>` → sha256 前 16 字节作 LCG 初态（乘数 `6364136223846793005` / 加数
  `1442695040888963407` / 模 `2**64`），丢弃 `< 97`、与批内已选种子相距 `< 97`、以及落进
  **任一已登记种子带**（`REGISTERED_SEED_BANDS`，镜像 `ai-versions.md` §3）的候选。
- **采集**：`tools/sgs_train/qeval.py` 的 `collect_batch`（同一产品发牌 / `q_features` /
  `sgs.qeval.samples.v1` schema；**缺省全参照** `random_seats=False`，显式随机席位
  fail-closed）。样本 `runs/ai-value/vval-1.samples.jsonl.gz`（gitignored，可重生成）：
  256/256 副、256 局、47,971 询问、`errors=0`、`partial=false`；文件 sha256
  `02db46acb0be9c52e80ca966eb1b96c0ab5295e20235dd1db0b692ee4680dfbc`（同批重采逐字节一致）。
- **复算**：
  `PYTHONPATH=tools .venv/bin/python -c "from ai_eval import derive_veval_batch; print(derive_veval_batch('vval-1').sha256)"`。
- **互斥**：`vval-1` 与 Q 尺子五批（`qeval-train-1` / `qeval-dev-1` / `qeval-gold-1` /
  `qeval-sealed-1` / `qeval-sealed-2`）两两不交，且与 `ai-versions.md` §3 的每条登记带不交；
  断言在 `tests/test_doudizhu_shared.py`（`test_vval_batch_is_fixed_reproducible_and_pinned`、
  `test_vval_batch_misses_every_registered_seed_band_and_each_q_batch`、
  `test_unknown_vval_batch_names_fail_closed`）。
- **纪律**：`vval-1` 是**一次性验证批**（256 副采集 ≈1 分钟量级，不进票档）；正式验证只认它；
  `qeval-dev-1` 只作侦察（不拿它当正式证明）；sealed 批不拿来验证 / 调参；不新增除
  `vval-1` 之外的命名批。

## 2 · 版本与读数（票 03 登记）

正式版本行、`v-eval-v1` tag、校准读数与用户审批由票 03 登记（2026-12-17：报告 / V1 门
用户已签「过」、tag `v-eval-v1`）：

| 版本 | 状态 | tag | 来源 Q 版本 | 权重来源 sha256 | 验证批 | 校准（overall，V0a_s） | 报告 | 审批 |
|---|---|---|---|---|---|---|---|---|
| `v-eval-v1` | 已签（V1 门） | `v-eval-v1` | `q-eval-v1`（`s\|` 行 66 键） | `8e20aaf4…` | `vval-1` 256 副 / 256 局 / 47,971 询问（errors=0，partial=false） | log loss **0.5803** / Brier **0.1855** / ECE **0.0618**（恒先验 0.6909 / 0.2489 / 0；V0b 参考 0.5502 / 0.1788 / 0.0561） | `runs/ai-value/v-eval-v1.report.json` + `v-eval-v1.md`（gitignored，可重生成） | V1 门用户 2026-12-17 签「过，提交，打tag，不跑全量」 |

- **公式**：`V(s) = sigmoid((b + Σ_{f∈s|} w_f · f(s)) / T)`；`w_f` = `q-eval-v1` 的 `s|` 行
  （**不复制权重表**，读 `Q_EVAL_V1.weight(key)`；缺键回落 `q_anchor` 锚，同 `QModel.weight`
  语义）；`b = -1.362`、`T = 5.0`；**零训练**（不重拟合 λ / 权重 / 锚）。特征只 `s|`（66 键；
  `q|` / `k|` / `o|` / `x|` / B/A/C 不进 V），经 `qreadout` 的同一提取路径
  （`q_state_features`，不另算第二份）。
- **输出**：`VReading`——`p_actor_side`（行动者所在阵营胜率）+ `p_landlord` / `p_farmer`
  （和 = 1，按 `s|actor_landlord` 折算）；只定义斗地主 3 人（`ally` / `enemy` 两侧），人数不符 /
  身份局 / 行动者没有 PvE 两侧身份 ⇒ fail-closed（`ValueError`）。
- **权重来源 sha256**：
  `8e20aaf46b0e329280507f1f7a5f6c5009ebf4aea4cca8499ff695841f15e5d8`
  （= `tools/ai_eval/qweights_data.py` 的字节 sha；= 报告 `v_model.weights_source_sha256` /
  `q_model.weights_source_sha256`）。来源 Q 版本 `q-eval-v1`（`T = 5.0`、`b = -1.362`、
  `λ = 1.0`、tag `q-eval-v1`；见 `docs/agents/ai-qeval.md` §2）。**绑定 `q-eval-v1`：Q 换版
  不自动跟着变**。
- **两套参照 sha**（报告都列，spec §2.4 / §6；两套 weights_data **不是同一份**）：
  - **新批参照**（`vval-1` 采集时的 HEAD，报告 `reference`）：commit
    `2547edc5781557d2855b259007503b864c81272d`（含票 01 提交；src 未动）、heuristic sha256
    `261d38f199f47752f6f237b6cb12a91acfd2de9ddd6655d44f72c67a309286c9`、weights_data sha256
    `a398f489cdfbe328c76fe19ddc80e1efd54824496777074a3d7c211c22d93725`。
  - **Q 训练参照**（`q-eval-v1` 的训练数据，报告 `q_model.training_reference`）：commit
    `1176e6ae5ad9352052919bd8d0fb42be2fed089b`、heuristic sha256 `261d38f1…`、weights_data
    sha256 `71bd4d7c26d3228b0085f61636a3906e1e942eec85fd4e1ef1bf077e9d9ed31b`。
  - 新批验的是当前参照局；V 权重仍来自冻结的 `q-eval-v1`——别把「新批参照」误读成 Q 的原始参照。
- **校准读数**（`vval-1`；V0a_s = `v-eval-v1` 主读数，V0b = `Q(s, 被选动作)` **仅参考**）：

  | 切片 | n | 正例率 | log loss | Brier | ECE | 恒先验 log loss / Brier | V0b 参考 log loss / Brier / ECE |
  |---|---|---|---|---|---|---|---|
  | overall | 47,971 | 0.5337 | **0.5803** | **0.1855** | **0.0618** | 0.6909 / 0.2489 | 0.5502 / 0.1788 / 0.0561 |
  | 地主 | 20,444 | 0.4527 | 0.5491 | 0.1779 | 0.0521 | 0.6887 / 0.2478 | 0.5606 / 0.1820 / 0.0794 |
  | 农民 | 27,527 | 0.5939 | 0.6034 | 0.1912 | 0.0702 | 0.6754 / 0.2412 | 0.5424 / 0.1764 / 0.0641 |

- **V0b 在 `vval-1` 上反超 V0a_s**（overall log loss 0.5502 vs 0.5803）——与 dev 侦察
  （V0a_s 0.4135 < V0b 0.4997）**相反**；读数原样交用户，用户按 V0a_s 签 V1。V0b 是完整
  `Q(s, 被选动作)`、不是状态 V，只作参考、不作判据。
- **报告**：`runs/ai-value/v-eval-v1.report.json`（schema `sgs.v-eval.report.v1`）+
  `runs/ai-value/v-eval-v1.md`（gitignored，可重生成；不写时间戳，同输入重生成逐字节一致；缺
  文件 / 批名不符 / 非 V 验证批 fail-closed）。字段：批次 / 副数 / 种子批 sha / 样本文件 sha /
  两套参照 sha / V 版本 + 来源 Q 版本 + 权重来源 sha / 样本量 / 全体 + 地主 + 农民：log loss /
  Brier / ECE + 组内恒先验 + V0b 参考读数。**不跑对局 / 不重新采集**。复算：
  `PYTHONPATH=tools .venv/bin/python -m ai_eval vreadout --batch vval-1`（默认
  `--samples` / `--report` / `--summary` 就是上面三个路径）。报告代码在
  `tools/ai_eval/vreport.py`（`vreadout.py` 保持纯函数 / 无 IO 断言）。
- **V1 门**：用户 2026-12-17 看报告后签「过，提交，打tag，不跑全量」；票 02 记 `Human: 过` /
  `Status: resolved`，提交 `57773209e46268a92adac90d5563a300d0a83872`（7 文件）；已打
  annotated tag `v-eval-v1`（指到 `57773209`；**只记读数版本、不复制权重**：权重仍引用
  `q-eval-v1`）。没有门 2（不进决策）。
- **离线研究例外（`ai-v18-v-teacher`，2026-12-19 用户签收）**：冻结 `v-eval-v1` 只用于预注册的
  离线短推演选择规则 C：在**短推演观测点**读 `p_landlord` / `p_farmer`，未终局取边界值、终局
  取 1/0；`C0` 用根局面 V 作对照。该用途不写训练标签、不进产品 AI / `heuristic.py` / 记录流、
  不做候选打分器；教师不接收原局 seed / 真实隐藏分配 / 真实牌堆顺序 / 终局结果（原 seed 与真值
  只在隔离驱动）；可能局面由根视角 + 独立研究随机流构造。回合收尾是新分布，未由 `vval-1` 验证，
  也不据此重拟合 / 重验证 V；本轮不改 V 公式、权重、tag、Q 版本。见
  `开发文档/06-里程碑与风险.md` 的 ADR-045 变更说明与 `.scratch/ai-v18-v-teacher/spec.md`。
- **不做 / 不变量**：
  - **只读**（除上述离线研究例外）：不进产品决策路径 / 不写记录流 / 不改引擎 / 不接 UI /
    不做 HTML / 观战；
    `src/sgs/agents/heuristic.py` 不 import `ai_eval.vreadout`（`tests/test_ai_value.py` 源码
    扫描钉住）；`v_readout` 不 import `sgs.engine`、不读 `GameState` / 他人隐藏手牌 / 牌堆
    顺序；只读 `PlayerView` 的公开面 + 本人手牌。
  - **不改 `q-eval-v1`**（权重 / manifest / 阈值 / 报告 / tag 冻结）；不复制 Q 权重表；不新训练
    V（Stage 1 / Stage 2 均未做，侦察结论与失败点留档 `.scratch/ai-value/recon-1.md` /
    `recon-2.md`）。
  - **不拿 sealed 验证或调参**；`qeval-dev-1` 只作侦察；不新增除 `vval-1` 之外的命名批。
  - **本文件不新增 V 的正式词**（正式词仍「局势打分」）；`ai-v18-v-teacher` 新增的离线研究术语在
    `GLOSSARY.md` 另立条目；不改既有 Q 读数 / 决策质量 / 局势打分条目与既有 AI 版本行（只给
    「局势打分」加离线研究例外句）。
  - **范围**：斗地主 3 人 only；身份局 `position.py` / `ai-view` 票 09 不动。
- **测试登记**：`tests/test_ai_value.py` 与 `tests/test_doudizhu_shared.py` 在 `web` 票档
  （`tests/run_all.sh`）；重活（256 副采集 / 完整报告）不进票档，门禁只跑纯函数 / 结构 / 小
  夹具断言。覆盖自检：`bash tests/test_gate_tiers.sh`。
- **指针**：spec `.scratch/ai-value/spec.md`；侦察 `.scratch/ai-value/summary.md`、
  `recon-1.md`、`recon-2.md`（脚本 / 原始 JSON 同在 `.scratch/ai-value/`）；Q 尺子
  `docs/agents/ai-qeval.md`；种子带全局口径 `docs/agents/ai-versions.md` §3。

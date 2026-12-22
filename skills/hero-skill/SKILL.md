---
name: hero-skill
description: "给 SGS 仓新增或修改武将技能：先交「询问剧本」等用户签，再按读法 + 形状落形；命中歧义硬停。"
disable-model-invocation: true
---

# 武将技能：入口

**判据就在本仓**：`docs/agents/skill-authoring.md`。**第一件事**是读它，读完再开口：

```
docs/agents/skill-authoring.md
```

那是总入口：它的读单会把五份子文档（`readings.md` / `shapes.md` / `shapes-registry.md` / `edge-cases.md` /
`batch-ticket.md`）和另外四份非技能文档（`开发文档/04` §4、`开发文档/06` §5、
`GLOSSARY.md`、`docs/agents/ai-adaptation.md`）交给你。**不要凭本文件动工。**

开工前另读 `skill-authoring.md` §3.2 的**三条硬约束**（场上能直接点选时不在提示区画选项 /
素材默认接入、缺则口头说明 / 开工先同步仓内最新框架），细则与反例都在那一节，本文件不重抄。

**第 0 问（先问再动工）**：这条技能**是否复用已有技能**？读 **`skill-authoring.md` §3.4**——
A 档（复用）/ C 档（同文对）**不签、一批一窗**，别按六问铺票面；B 档（小改）只签差异行。
**主体 + 机制的多源写法也属 B 档**（`skill-authoring.md` §3.4 的「组合复用」）：每段一个
符号落点，别铺六问。

六条不可省（细则仍以文档为准）：

1. **开工 = 写 `src/` 或 `tests/` 的第一个字节。** 六问产出不是许可：把规范压成票面的
   `### 询问剧本` 交给我，**结束本轮等一句「同意」**（`skill-authoring.md` §2.1）。
   一将一票、整批一次签；一次给多个武将走 §3.1。
2. **命中 `skill-authoring.md` §4 的硬停判据 ⇒ 立即停**：不写实现、不写账本、不写测试，
   交一张八项裁定票（§5）；本票其余技能继续做，被摘出的记进「摘出记录」。
3. **账本、金录像、读法都由我签**，你只提案（E1：金录像红了先停，不许自行重录）。
4. **实现完一个武将 ⇒ 先停，交窗口卡。** 顺序固定：实现 → 交**窗口卡**（URL / 这票要看的面 /
   你要判什么）→ **结束本轮 turn**，由我自由玩。窗口内冻结被跟踪文件（只许写 `.scratch/`）。
   **验收通过之前不提交、不跑全量**；通过之后一次性提交，提交时 hook 跑引擎票档。
   不跑 `smoke-web` / `precommit-screen` / 截图当验收（用户 2026-12-02 裁定 R1 / R3 / R5）；
   需要具体局面时用 `tools/serve-position.py` 注入（我点名才用）。
5. **AI 打分是拟合出来的，别照老印象写。** 新技能的分 = `Score.add` 分项 × **版本化权重**
   （`src/sgs/agents/weights_data.py`；**版本以 `docs/agents/ai-versions.md` 台账最新行为准**）；0 样本的键读**锚**——常量档取
   `src/sgs/agents/heuristic.py:SKILL_VALUES` 的手写值，形状档落
   `src/sgs/agents/weights.py:unregistered_anchor`（常量档众数，今天 2.0）。三条硬约束：
   ① `SKILL_VALUES` 条目仍必填（它就是 A 族锚）；② 既有 `Score.add` 项名**只许新增、不许
   改名**（项名 = 冻结权重表的地址，改了静默丢拟合、没红灯）；③ `weights_data.py` 是
   `tools/sgs_train/fit.py` 生成的文件，重拟合要我签。口径在
   `docs/agents/ai-adaptation.md` §3.4。

6. **立绘 / 台词素材在 D 盘素材盘**（用户 2026-12-04 交代）：`D:\SGS_HEROS\` 下**每个武将
   一个目录**，形状 `<包>/<武将>√/`（目录名末尾的 `√` = 这个武将的素材已补完）：
   ``形象.jpg`` 是立绘，``台词/`` 里是技能 / 阵亡 / 胜利语音，文件名
   ``<技能>_<n>_<台词文本>.mp3``（``技能.txt`` 是牌面原文，也在同一目录）。
   两条落仓命令（都是**只读素材盘、只写 `pic/`**）：

   ```bash
   .venv/bin/python tools/build-portraits.py --pack /mnt/d/SGS_HEROS     # 立绘
   .venv/bin/python tools/build-skill-voices.py --check                  # 先核差集
   .venv/bin/python tools/build-skill-voices.py                          # 再搬语音
   ```

   语音工具读**两个来源**：``D:\SGS_HEROS\skill_audio\<武将>_<技能>_<n>.mp3``（旧盘，优先）
   与上面那个武将目录的 ``台词/``（只补空档，落点文件名统一成 ``<武将>_<技能>_<n>.mp3``）。
   **不要手抄 mp3 进 `pic/`**：`--check` 是提交前那道闸，手抄的会被记成"手动新增"。

   **缺素材要口头说明**（`skill-authoring.md` §3.2 ②）：立绘或某一句语音在盘上没有 ⇒
   票面与交付说明里写清"缺哪一样、为什么不接、盘上实际有什么"，不许静默省略、更不许拿
   别的技能 / 别的武将的 mp3 改名顶替。

自身体检与门禁节奏照 `skill-authoring.md` §6 / §3 跑，本文件不重抄。

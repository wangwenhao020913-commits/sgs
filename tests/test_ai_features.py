"""特征提取器与权重结构（`ai-view` 票 08a；spec §2.7 / §2.12）。

票面八条判据，逐条落在下面：

1. **parity（最强的一条）**：全部权重取手写占位值时，``features · weights`` 在固定询问批上
   **逐 float 等于**既有打分器的 ``Score`` 总分，且**逐项**对得上——"特征漏了一项"因此是红灯。
2. **B 族不许另算**：``features.py`` 里没有距离 / 斩杀 / 记牌的重新实现（源码扫描住
   ``tests/test_source_discipline.py`` 第十节）；本文件只钉"B 的值确实来自既有打分器"。
3. **A 族完备性**：``SkillFlow`` 的每条流水线（逐叶子步骤走一遍）与每个 ``Hook.timing``
   都产出一个键，且锚有值——漏一条即红。
4. **C 族只有 5 个关系类**：闭集、机械展开，无人工挑选的交互项。
5. **0 样本不归零**：新键读到 ``anchor``（手写值），不是 ``0``。
6. **尾部追加**：新增一行键不改任何既有键的数值。
7. **确定性**：同输入同输出；跨 ``PYTHONHASHSEED`` 逐字节。
8. **决策路径只读 ``features.bucket``**：B 族的权重接线（``weights``）在 `ai-view` 08b；
   `ai-train` 票 08a 起 ``heuristic`` 另读本模块的**桶 token**（`respond` 每询问算一次，
   交给权重读口做键选择）。``frame`` / A / C 提取仍在工具侧，不进决策路径；金录像零字节
   变化由 ``tests/test_goldens.sh`` 与全量档兜住。

**为什么用真实对局做 parity 批**：票面要的是"同一批询问上逐 float"，而特征的值来自**既有
打分器**——构造视图只能覆盖想得到的分支，真对局能撞出 `DISTRIBUTE` 之外的十类询问。4 个
种子 × 5 人局 ≈ 2 s（实测 0.5 s/局），故它留在票档而不进慢片。
"""

from __future__ import annotations

import ast
import hashlib
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sgs.agents import features, weights
from sgs.agents import heuristic as heuristic_scoring
from sgs.data import Identity, Mode, RuleConfig, load_content_pack
from sgs.effects import legal_actions_for
from sgs.engine import Engine
from sgs.engine.rng import ai_stream
from sgs.state import (
    ActivateSkill,
    CardRef,
    Cause,
    DistributeContext,
    DistributeQuery,
    DodgeQuery,
    EndPhase,
    FactKind,
    Pass,
    Phase,
    PlayCard,
    PlayPhaseQuery,
    PlayerPublic,
    PlayerView,
    PublicEvent,
    QueryKind,
    RespondQuery,
    SelectCards,
    SelectCardsQuery,
    SelectOption,
    SelectOptionQuery,
    SelectionSpec,
    Slot,
    SlotKind,
    UseCard,
    WindowCause,
    Zone,
    ZoneRef,
    project,
)
from sgs.timing import Timing

from sgs.agents import HeuristicPlayer

ROOT = Path(__file__).resolve().parent.parent
PACK = load_content_pack(deck_profile="standard_108")
SEEDS: tuple[int, ...] = (7008, 7009, 7010, 7011)
"""parity 批次：4 个 5 人全启发式种子（实测覆盖九类询问、A / C 三族都有货）。"""

# shanbao-jiangwei 票 01：神话再临-山包·姜维进启用池（默认配将的真名池 +1）⇒ 四个种子的
# 配将整盘换了人，轨迹随局面变；同一批还补了 `_HOSTILE_SEAT_STEPS` 的 `"taoxin:"`（夏侯霸
# 【挑衅】的座位步从"帮盟友"归位到"敌对"）⇒ 决策路径也变。B 族项名 / 累加次序与 A / C 的
# 键形状都没动（`test_the_batch_actually_reached_the_scorers` 的 30+ 项与逐项 parity 仍绿），
# 故按 sp1-xiahouba 批同一做法重录摘要。
# sp1-fuwan-dingfeng 票 01 / 02：SP武将组1 的伏完 / 丁奉进启用池（默认配将的真名池 +2）⇒
# 四个固定种子的配将整盘换了人、轨迹随局面变 ⇒ 重录摘要。B 族项名 / 累加次序与 A / C 的
# 键形状都没动（`test_the_batch_actually_reached_the_scorers` 的逐项 parity 仍绿），
# 故按 shanbao-jiangwei / sp1-xiahouba 批同一做法重录。
# mou-xiahoudun 票 01：谋夏侯惇进启用池（真名「夏侯惇」已在池 ⇒ 真名集合不变，
# 版本 +1）⇒ 固定种子的配将轨迹随局面变 ⇒ 按 sp1-fuwan-dingfeng 批同一做法重录。
# B 族项名 / 累加次序与 A / C 的键形状都没动（`test_the_breakdown_is_the_existing_breakdown_item_for_item`
# 与 parity 仍绿）。
# shan-shenzhaoyun 票 01（`card_event` 进记录流 + 登记为公开面事实类，spec D1）：① 行里的
# `query.seq` 与 `action!r` 的 `answers_seq` 是**记录坐标**，插入 delta 必然顺移；② 公开窗口
# 多了一类事实（`delta:card_event`），身份推断的证据面随之变 ⇒ 关系类 B 项（敌我关系 / 救人 /
# 无懈的期望…）在后几位有效数字上变。**B 族项名 / 累加次序一个都没动**（35 个 `b|` 键逐行
# 相同）、**决策也没变**：基线 worktree（HEAD 3867112）与新树的 3458 个候选逐条 action 相同
# （只特征值变；复核脚本 `.scratch/shan-shenzhaoyun/feature_rows.py`），故按 sp1-fuwan-dingfeng
# 批同一做法重录摘要。（票 09 起 `card_event` 不再进公开面，② 那一半被清回；见本 docstring
# 末尾的票 09 段。）
# shan-shenzhaoyun 票 03（一次操作 = 一次 `MOVE_AFTER` 派发，spec D3）：顶替的两次派发合成
# 一次 ⇒ 记录流少一条 `timing` 记录、新装备的 `PUT` 前移一位 ⇒ 行里的 `query.seq` /
# `answers_seq`（**记录坐标**）顺移。**决策与特征值一个字都没变**：基线 worktree（HEAD 20b74ee）
# 与新树的 3458 个候选**逐行完全相同**（去掉 `answers_seq` 后逐字段相等；35 个 `b|` 键逐行
# 相同；复核脚本同上），故按同一做法重录摘要。
# shan-shenzhaoyun 票 04a（失去判据 = 操作末态 + 整条使用链开成一条操作，spec D4）：
# 一次**应援**的座位步在旧形状里被问了两次（旧派发在"使用结算结束"的挂起 / 续跑里重入了那
# 一步），新形状只问一次 ⇒ 那个座位（seed 7009、actor 2）的随机流少消费一次，之后**决策
# 轨迹随之不同**。（时机派发期间的钩子搬牌仍按**独立操作**派发——见
# ``Engine.emit_frame_timing`` / ``dispatch_seam`` 的外层游标边界——它们不并入使用链操作，
# 故与"把钩子也并进去"的中间形状相比，本批的记录序又不同。）结构核对（基线 worktree
# HEAD db03f0d vs 新树）：**唯一**的询问计数差是 `SELECT_OPTION` 69→68；
# `PLAY_PHASE` / `RESPOND` / `SKILL_ACTIVATION` / `DISCARD` / `DODGE` / `PEACH` /
# `SELECT_CARDS` / `SELECT_OPTIONS` 逐类相同；35 个 `b|` 键与 A / C 键形状不变，
# `violations` / `linear_breaks` / `position_instability` 全零。故按 sp1-fuwan-dingfeng 批
# 同一做法重录摘要（特征提取未变，变的是那一局的询问流）。
# shan-shenzhaoyun 票 08a（神赵云进启用池：真名 +1、版本 +1）：固定种子的配将轨迹随局面变
# ⇒ 四局询问流不同 ⇒ 摘要按 sp1-fuwan-dingfeng 批同一做法重录。**B 族项名 / 累加次序与
# A / C 键形状都没动**（parity / 逐项 breakdown / linear / position 四条仍绿；本票没有改
# `features.py` 一行）。注意：票 08b 的 AI 登记（`SKILL_VALUES` 的 `longhun`）会再次移动
# 决策轨迹 ⇒ 那时还要按同一做法重录一次（这是提取层之外的正常变化）。
# shanbao-sunce 票 01（名录改动，不是特征层改动）：神话再临-山包·孙策进启用池 ⇒ 4 个固定
# 种子的配将轨迹变 ⇒ 询问流不同 ⇒ 摘要重录为 ``e0e9e381…``。特征提取一行未改
# （`violations` / `linear_breaks` / `position_instability` 全零，见
# `.scratch/shanbao-sunce-batch/frame_probe.py`）。
# shanbao-sunce 票 02（同批第二次名录改动）：界孙策进启用池 ⇒ 4 个固定种子的询问流再变 ⇒
# 摘要重录为 ``59406159…``；特征提取一行未改（violations / linear / position 全零）。
# bingshi-shi-lusu 票 04（交换手牌 = 一次原子交换，不是特征层改动）：【缔盟】的四步搬运
# 不再落 `card_move`，改落**一条** `hand_swap`（不亮牌面、载荷只有座位与张数）。对本批
# 的三个可观测面：
#   ① **记录坐标顺移**：一次交换的记录条数 4 → 1 ⇒ 之后所有 `query.seq` / `answers_seq`
#      **-3**（首处差异 seq 384 → 381）；
#   ② **读到的事实类变了**：那两条 `move:LOSE` 不再进 `public_counts`，而
#      `identity.pressure_observations` 只认 `move:LOSE` / `move:DISCARD` ⇒ 缔盟不再被读成
#      "鲁肃拿走 a / b 的牌"这种**敌意压力**（交换本来就是双向互惠，旧口径是对身份推断的
#      污染；`delta:hand_swap` 由 §3.4 自动进 C 键空间，**不**进压力表）；
#   ③ 关系类 B 项随之变：113 个候选的总分变，逐项只动 6 个**身份推断派生**的键
#      （`b|敌我关系` 100 / `b|斩杀` 14 / `b|无懈可击的期望` 12 / `b|救人` 7 /
#      `b|敌对座位` 6 / `b|目标装备价值` 6），项名 / 次序逐行相同。
# **决策与候选集合一字未变**：`kind|actor|action`（`answers_seq` 归一后）**逐行相等**
# ⇒ 1905 询问 / 4130 候选 / 10 类 / 34 个 B 族键一个不差；三条自洽判据
# （violations / linear_breaks / position_instability）与逐项对得上的那条仍全绿。
# 复核 = 基线 worktree（`git archive HEAD` 到仓外目录）与新树各跑一遍本批，逐行 diff
# （做法与 shan-shenzhaoyun 票 09 那条同形：都是"读到的证据面"变了，不是提取层漂移）。
# `59406159…` → `963801ec…`。
# shan-caiwenji 票 03（名录改动 + 一条 `SKILL_VALUES`）：神话再临-山包·蔡文姬进启用池
# （真名 107 → 108、版本 163 → 164）⇒ 8 个固定种子的配将面换人；另新增一条
# `SKILL_VALUES["hero.caiwenji.bange"]`（常量 2.5）⇒ 决策轨迹也跟着变。摘要按
# shanbao-sunce 批同一做法重录为 `ae356dd2…`。**特征提取一行未改**（`src/sgs/agents/features.py`
# 零 diff；`violations` / `linear_breaks` / `position_instability` 全零；逐项 breakdown 与
# A / C 键形状仍对得上）。
# **同票的补正（两段派发）不改变本摘要**：交换的「失去段 / 获得段各派发一次」（用户
# 2026-12-12 的连营口径）在这四局里没有 MOVE_AFTER 提供者参与那两次交换（7011 的两次
# 交换发生时场上没有 MOVE_AFTER 钩子）⇒ 记录条数与坐标不受影响，帧与上一条**逐字节相同**
# （`963801ec…` 不变）。复核：同一批逐行 diff，7008 / 7009 / 7010 三局记录流**逐字节相同**，
# 7011 只有两处 4×`card_move` → 1×`hand_swap`。
# yijiang-2015-caorui 票 01（名录改动 + 3 条 `SKILL_VALUES` + 1 条 `_OPTION_VALUES`）：
# 一将成名-2015·曹叡进启用池（真名 +1、版本 +1）⇒ 4 个固定种子的配将轨迹变；另新增
# `SKILL_VALUES["hero.caorui.huituo"]`（常量 2.5）/ `["hero.caorui.mingjian"]`（常量 1.5）/
# `["hero.caorui.xingshuai"]`（常量 2.0）与 `_OPTION_VALUES["xingshuai:yes"]`（1.0）——
# 这些只在曹叡在场时才有消费者，**不新增 B 族项名**（`b|` 键仍是 35 个）。摘要从
# `604824d2…` 到 `3f9137e4…`（1811 询问 / 3629 候选 / 9 类 / 35 个 B 族键）。
# **特征提取一行未改**（`src/sgs/agents/features.py` 零 diff、`weights.py` 零 diff）；
# `violations` / `linear_breaks` / `position_instability` 全零；逐项 breakdown 仍对得上。
# 一将成名-2012·荀攸（2026-12-23，同名录改动）：启用池加荀攸两条、AI 语义表加
# `hero.xunyou.qice` / `hero.xunyou.zhiyu` 两个常量锚 ⇒ 四个固定种子的配将 / 决策轨迹变；
# 特征提取一行未改（`features.py` / `weights.py` 零 diff），`violations` / `linear_breaks` /
# `position_instability` 全零。摘要 ``3f9137e4…`` → ``29718c7b…``。
# 兵势篇-节包·势桓阶（2026-12-23，同名录改动）：启用池加势桓阶三条（共谋 / 正朔 / ☆奇策），
# AI 语义表加三条常量锚、`_HOSTILE_SEAT_STEPS` 加三个座位步前缀、`_COVERAGE_CASES` 加两条
# 场景 ⇒ 四个固定种子的配将 / 决策轨迹变；特征提取层仍一行未改（`features.py` /
# `weights.py` 零 diff），`violations` / `linear_breaks` / `position_instability` 全零。
# 摘要 ``29718c7b…`` → ``57c31011…``。
# 始计篇-严包·蒋钦（shiji-yan-jiangqin 票 01，2026-12-23，同名录改动）：启用池加蒋钦两条、
# AI 语义表加两条常量锚（尚义 2.0 / 俭衣 0.0）⇒ 四个固定种子的配将 / 决策轨迹变；特征提取
# 一行未改（`features.py` / `weights.py` 零 diff），`violations` / `linear_breaks` /
# `position_instability` 全零。摘要 ``57c31011…`` → ``45efe639…``。
FRAME_DIGEST = "45efe639808c5f0b141b1792b5bfc7107831f6b748ae4a8419e387dafaf284da"
"""整批特征向量的 sha256（``kind|actor|seq|action|候选分|逐项``）：**逐字节**的回归钉。

**sp8-luzhi 票 01 的重录**（名录改动 + 两条 `SKILL_VALUES`）：SP武将组8·鲁芝进启用池
（真名 109 → 110、版本 166 → 167）⇒ 四个固定种子（7008–7011）的配将面换人；另新增
`SKILL_VALUES["hero.lu_zhi.qingzhong"]`（常量 2.0）与 `["hero.lu_zhi.weijing"]`（常量 1.8）
⇒ 决策轨迹跟着变，摘要从 `c87e7954…` 到 `630cc6ab…`。**特征提取一行未改**
（`src/sgs/agents/features.py` 与 `weights_data.py` 零 diff；`violations` / `linear_breaks` /
`position_instability` 全零；B 族本批观察到的键 32 个——比上一批少的是那条在这四局里没再
出现的局面键，不是项名 / 次序被改：本票没有新增 `Score.add` 项名）。

**shan-dengai 票 03 的重录**（用户 2026-12-19 裁定「失去牌」的派发时点 = 牌离手那一刻）：
固定四局里凡"用牌 ⇒ 失去牌后提问"的位置前移，AI 的答复与后继询问序列随之前移 ⇒ 整批特征
向量的 `seq|action` 列表变了，摘要从 `ae356dd2…` 到 `c87e7954…`。**提取层（A/B/C 键的形状
与次序）没有改**：B 族键集 33 项、逐项同名同序，`violations` / `linear_breaks` /
`position_instability` 全零——这是**行为改动**（票 03 的派发点），不是提取层重构。

**bingshi-shi-lusu 票 07 的重录**：同一时点的候选合成**一张面**之后，固定批次的询问序列
变了（强制段不再单独成面、同座位多条技能同面），所以每帧的 `seq|action` 列表跟着变——
摘要从 `963801ec…` 到 `98140ec0…`。**提取层（A/B/C 键的形状与次序）没有改**：B 族键集
与逐项名不变，A 族只少了"每个强制段单独一帧"的那些行；这是**行为改动**（票 07 的排队），
不是提取层重构。

**bingshi-shi-lusu 票 03 的重录**：势鲁肃进默认池（默认池 157 → 158 版本；真名「鲁肃」已在池）
⇒ 固定四局从更大的池里重新发将，询问序列与候选集合跟着变，摘要从 `98140ec0…` 到
`2fe244b5…`。**提取层没有改**：B 族键集 38 项、A / C 键形状与累加次序逐键相同；
diff 只来自"这一批抽到的武将 / 技能不同"（票面 §3 的池计数 +1）。其余三局也没有新的
询问种类（`kinds` 覆盖仍在 6 类以上）。

它钉的是**新产物**（特征帧），不是决策：票 08b 会正当地改它（权重变了、候选集合也变了），
那时按新读数重录并在票面写清"这是行为改动"。本票它必须与"只加特征层"这一版逐字节相同。

**zhugejin-sp-mou 票 02 的重录（两次）**：谋诸葛瑾三条技能进将池 ⇒ 新 A 族键 / 新技能值
进特征帧（弘援的确认步与座位步、明哲的选人步各多出关键形状），摘要从 `1f98e3b2…` 变到
`0818b1f6…`。随后用户 2026-12-06 的实机报障把缓释的原判定牌去向改成**按来源分档**
（手牌 ⇒ 进手牌 / 牌堆顶 ⇒ 进弃牌堆）⇒ AI 的挑牌分支按来源给牌价账（手牌多 `+原牌价`），
摘要再变到 `dedf777…`。
两次都是**行为改动**带出来的候选分变化，B 族项名一个没加（复用「判定收益」与「牌价」）。

**sp1-xiahouba 票 01 的重录**：SP武将组1·夏侯霸进默认将池，四条技能（豹变 + ☆挑衅 /
☆咆哮 / ☆神速）让固定种子的配将与询问轨迹变化 ⇒ A / C 键多出 ☆挑衅的座位步与 ☆神速的
选项步（夏侯渊同形的键），摘要从 `3f1f4219…` 变到 `7d2809ba…`。这是**加武将带来的池 /
行为变化**，提取层的项名 / 次序 / 键形状没有改口径。

**sp10-zhangyi 票 01 的重录**：SP武将组10·张翼进默认将池（默认池 160 → 161 版本、真名
104 → 105）⇒ 固定四局从更大的池里重新发将，询问序列与候选集合跟着变，摘要从
`2fe244b5…` 到 `8c445ce6…`。这是**加武将带来的池变化**：提取层的项名 / 次序 / 键形状
没有改口径（`violations` / `linear_breaks` / `position_instability` 全 0，见同文件其余断言）。

**bingshi-shi-zhonghui 收口（用户 2026-12-06 签「重录摘要」）**：本判据在**原始基线
`05c2c1b` 上就已红**（期望 `c543cbdb…`、实测 `434a0ebf…`；`tools/baseline-worktree.sh
05c2c1b` 的独立 worktree 复核）——`4010493` 之后进池的武将没跟着重录。特征层的自洽判据全绿
（`violations = 0`、`linear_breaks = 0`、`position_instability = 0`，批次 1736 询问 / 3611
候选 / 9 类），故按名录改动重录。复核脚本 = `.scratch/bingshi-shi-zhonghui/recompute_digests.py`。

**同一次收口，池 142 的第二次读数（2026-12-06，同一签字）**：票 12 把势钟会 `enabled: true`
（默认池 141 → 142）⇒ 4 个固定种子（7008–7011）的配将面变化，特征帧从 `434a0ebf…` 变到
`1fa062ed…`（批次 1736 → **1882 询问**、3611 → **3987 候选**，仍是 9 类 / 34 个 B 族键）。
三条自洽判据仍**零违规**（violations / linear_breaks / position_instability = 0）；这是
**名录改动**，不是提取层漂移，逐项对得上的那条断言仍然绿。复核脚本同上。

**2026-12-08 retro 票 07 的重录（选项分值补齐）**：`_OPTION_VALUES` 补了 9 条——
锋·司马懿的 6 条中文选项 id（交牌 / 翻面 / 恢复体力 / 不恢复 / 增加体力上限并降级 / 跳过，
它们此前记 0 分 ⇒ AI 按闭集序取第一个）与审计顺手抓到的 3 条**存量**未登记
（`shiji:ok` / `zili:recover_one` / `zili:draw_two`）。AI 因此在那些问句上有真实偏好 ⇒
轨迹变 ⇒ 特征帧变：`1fa062ed…` → `9ce5815d…`（2035 询问 / 4499 候选 / 9 类；B 族项名
**观察覆盖** 34 → 33，是不同轨迹少撞到一项，不是键空间收缩）。

**这是行为改动，不是特征层漂移**：三条自洽判据全零（`violations` / `linear_breaks` /
`position_instability` = 0），`test_the_breakdown_is_the_existing_breakdown_item_for_item`
仍逐项对得上。复核脚本 = `.scratch/recompute_frame_digest.py`。

**mou-gongsunzan 票 01 的重录（谋公孙瓒进池）**：谋攻篇-能包加第二张武将牌
（谋公孙瓒【义从】【趫猛】，`enabled: true`）⇒ 默认池配将面变化 + 两条新 `SKILL_VALUES`
与四条新 `_OPTION_VALUES` 只在他在场时有消费者 ⇒ 特征帧从 `9ce5815d…` 变到 `9509a6b5…`
（1986 询问 / 4365 候选 / 9 类 / 34 个 B 族键里观察到 33 个）。**没有新增 B 族项名**
（两条技能都是常量档 + 选项表，`Score.add` 的项名一个字未动）⇒ 这是**名录 + 行为改动**，
不是提取层漂移；三条自洽判据仍**零违规**（violations / linear_breaks /
position_instability = 0），`test_the_breakdown_is_the_existing_breakdown_item_for_item`
仍逐项对得上。

**`ai-view` 票 14 的重录**：拆 / 顺按装备的**效果**定价 ⇒ 选位 / 选牌换人 ⇒ 后续候选集合变化
（5529 → 4506 那条 parity 批同源），逐字节摘要因此从 `679c0883…` 变到 `c918d410…`（拆 / 顺
之外的锦囊与选牌步**不记**那一项，故项集只在拆 / 顺候选上多一格）。新增的
B 族项名 ``b|目标装备价值`` 由 §3.4 的"新 `Score.add` 项名自动扩键空间"覆盖（锚 1.0，不必回
补表）；这是**行为改动**，不是特征层漏项——``test_the_breakdown_is_the_existing_breakdown_item_for_item``
仍逐项对得上。

**bug-batch 2026q4 票 03 的重录**：界郭嘉【遗计】迁到预发动后，AI 从「逐步问、选牌步
``Pass``」变成「清单复合动作」（首选 ``self`` ⇒ 只摸两张、零分配），候选集合因此变了
（``c918d410…`` → ``cba8b23e…``）。这是**行为改动**（技能接入形状变了），不是提取层
项名 / 次序漂移——逐项对得上的那条断言仍然绿。

**背水批 票 01 / 02 的重录**：同一条**名录改动**——陈武董袭（始计篇-勇包）+ 谋田豫
（谋攻篇-知包，新包）进默认池 ⇒ 4 个固定种子的配将里有座位换成他们，候选集合与特征帧
随之变（``cba8b23e…`` → ``6b0af700…``）。新增的选项 id（``yilie:*`` / ``zhenxi:*``）只是
**候选的动作取值**，不是新的 B 族项名；逐项对得上的那条断言仍然绿。

**xiuli-qiankun-1 票 01–03 的重录**：同一条**名录改动**——袖里乾坤-武将组1 三张武将票
（凌操 / 孙茹 / 留赞，新包）进默认池 ⇒ 4 个固定种子的配将里有座位换成他们，候选集合与
特征帧随之变（``2439893…`` → ``fb9d4061…``）。新增的 ``SKILL_VALUES`` 三条与
``_HOSTILE_SEAT_STEPS`` 的 ``yingjian:`` 前缀只在对应武将在场时才有消费者，**不新增 B 族
项名**；逐项对得上的那条断言仍然绿。

**shiji-yan-shenjiangwei 票 01 的重录**：又一条**名录改动**——神姜维（始计篇-严包）进
默认池 ⇒ 真名池多一个名字、``_draw_distinct`` 的抽样下标整体后移，4 个固定种子的配将
因此换人（本批**没有**任何一局抽到神姜维，故变化只来自配将，不来自他的技能分值）；
``6b0af700…`` → ``2439893…``。新增的 ``SKILL_VALUES`` 四条 / ``_OPTION_VALUES`` 三条
（``tiantao:*``）与两条 ``_HOSTILE_SEAT_STEPS`` 前缀都只在神姜维在场时才有消费者，
不新增 B 族项名；逐项对得上的那条断言仍然绿。

**zhugejin-sp-mou 票 01 的重录**：又一条**名录改动**——SP武将组1·诸葛瑾（弘援 / 明哲）
进默认池 ⇒ 4 个固定种子的配将换人，候选集合与特征帧随之变（``fb9d4061…`` → ``3a4e9ce0…``）。
分项自洽 / 线性拆分 / 局面项稳定性三条**零违规**（同一批夹具现算：violations = 0、
linear_breaks = 0、position_instability = 0）；新增的两条 ``SKILL_VALUES`` 只在诸葛瑾在场时
才有消费者，**不新增 B 族项名**；逐项对得上的那条断言仍然绿。

**zhugejin-sp-mou 票 05 的重录**：SP【缓释】（改判窗口的 SUBJECT 档）落地 ⇒ 诸葛瑾多一条
改判能力，4 个固定种子的批次里真的走到了一次缓释挑牌（``SELECT_CARDS`` @ seq 762）——
特征帧因此多一行，并多出**一条新的 B 族项名** ``b|判定收益``（§3.4 的"新 ``Score.add`` 项名
自动扩键空间"，锚 1.0，不必回补权重表）；``3a4e9ce0…`` → ``1f98e3b2…``。分项自洽 / 线性拆分 /
局面项稳定性三条**零违规**（violations = 0、linear_breaks = 0、position_instability = 0）；
逐项对得上的那条断言仍然绿。

**yijiang-2012-zhonghui 票 01 的重录**：又一条**名录改动**——一将成名-2012·钟会（权计 /
自立 / ☆排异）进默认池 ⇒ 4 个固定种子的配将换人，且这一批里**真的抽到了钟会**（候选行带
``hero.zhong_hui.quanji``，受伤后按「是否发动」出现）——``1f98e3b2…`` → ``05ae6d1e…``。
新增的三条 ``SKILL_VALUES`` 都是常量档，在特征帧里落**既有的** ``b|常量收益`` 项，
**不新增 B 族项名**；分项自洽 / 线性拆分 / 局面项稳定性三条**零违规**
（同一批夹具现算：violations = 0、linear_breaks = 0、position_instability = 0）。

同一票的**形状修正**（窗口报障「权计按钮恒灰」之后）：【权计】从"预发动 + ``prelude``"改成
**零步流水线 + effect 内手写询问**（先例 = 界李典【忘隙】）——它唯一那一步是选手牌、候选依赖
刚摸的那张，受理之前清单的牌池是空的，前端因此落进"被动入口 + 空清单 = 没有入口"的死路。
改完这一批多一行 ``SELECT_CARDS`` 候选（AI 接受发动之后真的挑了一张），摘要随之重录。

同一票的**第二处形状修正**（窗口报障「排异要求点权计的牌但点不动」之后）：☆【排异】从
"两步清单"改成**零步流水线 + 两问手写**（先问「权」、再问人）——清单模式把选牌步一律当
**牌桌表面**，而武将牌上的牌只有 `heroPick` 弹窗渲得出来 ⇒ 当步骤写就是死路。逐问式的
询问序列因此变长一轮（`SELECT_CARDS` + `SELECT_OPTION` 各一问，AI 分别作答），一批里的
候选行随之增加；摘要重录为 ``c543cbdb…``。分项自洽 / 线性拆分 / 局面项稳定性仍**零违规**。

**shan-shenzhaoyun 票 03 的重录（记录坐标顺移，不是特征层漂移）**：一次操作 = 一个事件 =
一次 ``MOVE_AFTER`` 派发（spec D3）⇒ 顶替这类多段站点少一条 ``timing`` 记录、新装备的
``PUT`` 前移一位，行里的 ``query.seq`` / ``answers_seq`` 随之顺移：``ebc76f22…`` →
``b8a538ee…``（1678 询问 / 3458 候选 / 9 类 / 35 个 B 族键）。**决策与特征值一个字都没变**：
基线 worktree（HEAD ``20b74ee``）与新树的 3458 行去掉 ``answers_seq`` 后**逐行相同**
（复核脚本 ``.scratch/shan-shenzhaoyun/feature_rows.py``）；三条自洽判据仍**零违规**
（violations / linear_breaks / position_instability = 0），
``test_the_breakdown_is_the_existing_breakdown_item_for_item`` 仍逐项对得上。

**shan-shenzhaoyun 票 09 的重录（票 01 的身份证据污染被清掉，不是特征层漂移）**：
``card_event`` 不再进 AI 的公开面缓冲（记录照落，只是不占那 32 条**零和**窗口，见
``sgs.engine.game.PUBLIC_SURFACE_SKIPPED_DELTAS``）。本批读同一份窗口：批次 3455 行
**逐行 action 相同**（``kind|actor|seq|action`` 逐条相等 ⇒ 候选集合与决策一字未变），只有
78 行的**关系类 B 项值**变（``b|敌我关系`` 68 / ``b|无懈可击的期望`` 31 /
``b|目标装备价值`` 7 / ``b|救人`` 5 / ``b|敌对座位`` 5 / ``b|斩杀`` 4；其中 72 行的总分
也随之在后几位有效数字上变），**项名 / 次序逐行相同**（这 78 行的 B 项名序列逐行相等）。
``2aa801ce…`` → ``6456c04f…``。复核脚本 ``.scratch/shan-shenzhaoyun/frame_attr09.py``：
**同一份代码跑两遍**，只切 ``PUBLIC_SURFACE_SKIPPED_DELTAS``（空集 = 旧行为、单元素 = 新
行为），两次分别复现旧摘要 / 新摘要。三条自洽判据（violations / linear_breaks /
position_instability）与逐项对得上的那条仍全绿（27/28，唯一红的就是本 pin）⇒ 这是**读到
的证据面**变了，不是提取层漂移，也不是打分类改动。

**jie-shan-batch 票 01 / 02 / 03 的重录**（名录改动 + 8 条 `SKILL_VALUES`）：界限突破-山包
·界蔡文姬 / 界邓艾 / 界姜维进启用池（真名不变、版本 175 → 178）⇒ 固定种子的配将轨迹变，
另新增 7 条 `SKILL_VALUES`（`hero.jie_caiwenji.bange`、`hero.jie_dengai.tuntian/zaoxian/jixi`、
`hero.jie_jiangwei.taoxin/zhiji/guanxing`；断肠是锁定技不入表）⇒ 决策轨迹跟着变，摘要从
`b37e7bf0…` 到 `c8c6c217…`。**特征提取一行未改**（`src/sgs/agents/features.py` 零 diff；
`weights_data.py` 零 diff）；复核脚本 `.scratch/jie-shan-batch/frame_probe.py`：
`violations` / `linear_breaks` / `position_instability` 全零，1775 询问 / 3790 候选 / 37 个 B 族键。

**jie-shan-batch 票 04 的重录**（名录改动 + 2 条 `SKILL_VALUES` + 2 条 `_OPTION_VALUES`）：
界限突破-山包·界左慈进启用池（真名不变、版本 178 → 179）⇒ 固定种子的配将轨迹变，另新增
`SKILL_VALUES["hero.jie_zuoci.huashen"]`（常量 0.0）/ `["hero.jie_zuoci.xinsheng"]`（常量 2.0）
与 `_OPTION_VALUES` 的 `huashen_again`（0.6）/ `huashen_swap`（0.5）⇒ 决策轨迹跟着变，摘要从
`c8c6c217…` 到 `604824d2…`。**特征提取一行未改**（`src/sgs/agents/features.py` 零 diff、
`weights_data.py` 零 diff）；`violations` / `linear_breaks` / `position_instability` 全零。
"""


# ---------------------------------------------------------------------------
# 批次：4 局 × 全部候选（候选分 + 逐项特征一次算完）
# ---------------------------------------------------------------------------


class _Batch:
    """parity 批的读数：逐候选行 + 违规清单。"""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.violations: list[str] = []
        self.candidates = 0
        self.queries = 0
        self.kinds: dict[str, int] = {}
        self.b_keys: set[str] = set()
        self.position_instability: list[str] = []
        self.linear_breaks: list[str] = []


@pytest.fixture(scope="module")
def _batch() -> _Batch:
    """固定批次跑**一次**：每个候选的（既有分数, 特征帧, 线性分）。

    观察点是**两处独立入口**：``heuristic._SCORERS``（生产派发表，与 ``respond`` 同一条路）
    给的 float，与 ``features.frame`` 自己走同一条派发算出的特征帧。两者互不引用，故
    "特征漏了一项"会让它们对不上。

    **批次轨迹与权重表无关**：``FRAME_DIGEST`` 钉的是**提取层**（项名 / 次序 / 键形状），
    不是某一版权重下的决策路径。08c 落仓 B 族权重后 ``respond`` 会走带权分支、轨迹随权重
    变；把 ``has_fitted_b`` 临时压成 False（= 08a 的手写路径）后，四局询问序列与落权重前
    逐字相同，摘要因此仍只对提取层负责。
    """
    batch = _Batch()
    original_has_fitted_b = weights.has_fitted_b
    weights.has_fitted_b = lambda: False

    def run(query) -> None:
        batch.queries += 1
        kind = QueryKind(query.kind).name
        batch.kinds[QueryKind(query.kind).name] = batch.kinds.get(kind, 0) + 1
        position: tuple[tuple[str, float], ...] | None = None
        scorer = heuristic_scoring._SCORERS[QueryKind(query.kind)]
        for action in query.legal_actions:
            with heuristic_scoring.Score.tracing():
                value = scorer(query, action)
            store = features.frame(query, action)
            batch.candidates += 1
            batch.b_keys.update(key for key, _value in store.items)
            # 08b 起 B 族权重不再是 1.0：这里的等价性判据留在**提取层**（分项之和 == 既有分），
            # 不再经权重；"整数权重 vs 浮点参考"那条 parity 住 test_ai_weights_parity.py。
            got = features.unweighted_candidate_score(store)
            batch.lines.append(
                f"{kind}|{query.actor}|{query.seq}|{action!r}|{got!r}|{store.items!r}"
            )
            if got != float(value):
                batch.violations.append(
                    f"{kind}@{query.actor}#{query.seq}: 候选分 {got!r} != 既有分 {float(value)!r}"
                )
            if features.linear(store) != features.candidate_score(
                store
            ) + features.position_score(store):
                batch.linear_breaks.append(f"{kind}@{query.actor}#{query.seq}")
            # A / C 只读 view ⇒ 同一询问的全部候选上**逐键逐值**相同。
            here = tuple(store.position().items())
            if position is None:
                position = here
            elif here != position:
                batch.position_instability.append(f"{kind}@{query.actor}#{query.seq}")

    original = HeuristicPlayer.respond

    def respond(player, query, _original=original):
        run(query)
        return _original(player, query)

    HeuristicPlayer.respond = respond
    try:
        for seed in SEEDS:
            engine = Engine.new_game(
                seed=seed,
                rule_config=RuleConfig(player_count=5),
                pack=PACK,
                hero_pool=(),
            )
            engine.run(
                [HeuristicPlayer(ai_stream(seed, seat)) for seat in range(5)]
            )
    finally:
        HeuristicPlayer.respond = original
        weights.has_fitted_b = original_has_fitted_b
    return batch


# ---------------------------------------------------------------------------
# ① parity
# ---------------------------------------------------------------------------


def test_the_batch_actually_reached_the_scorers(_batch):
    """覆盖元断言：批次空转时，parity 会"零违规"地通过。"""
    assert _batch.queries >= 200, f"只跑到 {_batch.queries} 个询问；批次可能没接上派发"
    assert _batch.candidates >= 400, f"只跑到 {_batch.candidates} 个候选"
    assert len(_batch.kinds) >= 6, f"只覆盖了 {sorted(_batch.kinds)} 类询问"
    assert len(_batch.b_keys) >= 30, (
        f"只见到 {len(_batch.b_keys)} 个 B 族项名；特征提取可能没摊开"
    )


def test_features_times_weights_equals_the_existing_score_float_for_float(_batch):
    """parity：``features · weights`` 与既有 ``Score`` 总分**逐 float 相等**。

    权重全在锚上（``B_ANCHOR = 1.0``）⇒ 这就是"特征层 + 权重层是既有打分的等价写法"。
    任何一项被漏掉 / 被改名 / 被另算一遍，和都会变——它不是"同一决策"，是**同一个数**。
    """
    assert not _batch.violations, "；".join(_batch.violations[:5])


def test_every_candidate_splits_into_candidate_and_position_parts(_batch):
    """``linear == 候选分 + 局面分``：两个和分开算（不重排浮点加法）。"""
    assert not _batch.linear_breaks, "；".join(_batch.linear_breaks[:5])


def test_the_position_terms_are_identical_for_every_candidate_of_a_query(_batch):
    """A / C 族只读 ``query.view`` ⇒ 同一询问的全部候选上逐键相同 ⇒ **不改变 argmax**。

    这条也是"为什么票面 parity 说的是候选那一半"的机械依据：局面项在每个候选上加同一个
    常数（08a 不把它们下沉进候选分；08b / 09 用它们做局面读数）。
    """
    assert not _batch.position_instability, "；".join(_batch.position_instability[:5])


def test_the_frame_digest_is_pinned(_batch):
    """整批特征向量逐字节可复现（同输入同输出；跨进程见下一条）。"""
    digest = hashlib.sha256("\n".join(_batch.lines).encode()).hexdigest()
    assert digest == FRAME_DIGEST, (
        "特征帧变了：先查 B 族的项名 / 累加次序与 A / C 的键形状，不要重录摘要"
    )


def test_the_breakdown_is_the_existing_breakdown_item_for_item():
    """**逐项**对得上：``frame.b()`` == 既有 trace 的分项（同名累加），一项不多一项不少。

    期望值由测试自己从**第二次** trace 归并（与 ``features.b_family`` 不共用代码路径），
    故"提取层少摊了一项"或"多项式累加"都会在这里对不上。
    """
    original = HeuristicPlayer.respond
    checked = 0
    mismatches: list[str] = []

    def respond(player, query, _original=original):
        nonlocal checked
        scorer = heuristic_scoring._SCORERS[QueryKind(query.kind)]
        for action in query.legal_actions:
            with heuristic_scoring.Score.tracing():
                value = scorer(query, action)
            expected: dict[str, float] = {}
            for item, item_value in value.items:
                key = weights.b_key(item)
                expected[key] = expected.get(key, 0.0) + item_value
            got = features.frame(query, action).b()
            checked += 1
            if dict(got) != expected:
                mismatches.append(
                    f"{QueryKind(query.kind).name}#{query.seq}: {got} != {expected}"
                )
        return _original(player, query)

    HeuristicPlayer.respond = respond
    try:
        for seed in SEEDS:
            engine = Engine.new_game(
                seed=seed,
                rule_config=RuleConfig(player_count=5),
                pack=PACK,
                hero_pool=(),
            )
            engine.run([HeuristicPlayer(ai_stream(seed, seat)) for seat in range(5)])
    finally:
        HeuristicPlayer.respond = original

    assert checked >= 400, f"只对了 {checked} 个候选"
    assert not mismatches, "；".join(mismatches[:5])


def test_the_distribute_query_also_has_a_constructed_parity_case():
    """``DISTRIBUTE`` 在 4 个种子的批里出现 **0 次**：构造一局补上，十类询问全过 parity。

    判据与批次**同一条**（候选分逐 float 相等 + 逐项对得上），不是"另一套更松的断言"：
    否则"十类询问都有 scorer"这句话就只剩九类有证据。
    """
    from support import SeatSpec, build_state

    state = build_state(
        pack=PACK,
        rule_config=RuleConfig(player_count=5),
        seats=[
            SeatSpec(identity=Identity.LORD),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
            SeatSpec(identity=Identity.REBEL),
            SeatSpec(identity=Identity.LOYALIST),
        ],
        deck=(),
        turn_seat=0,
    )
    for seat in (1, 3):
        state.players[seat].identity_visible = True
    payload = DistributeContext(
        skill_id="hero.shen_zhouyu.yeyan", seats=(0, 1), max_total=2, per_seat_max=2
    )
    query = DistributeQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="请为角色分配点数。",
        legal_actions=legal_actions_for(
            state, 0, QueryKind.DISTRIBUTE, answers_seq=1, payload=payload
        ),
        view=project(state, 0),
        skill_id=payload.skill_id,
        seats=payload.seats,
        max_total=payload.max_total,
        per_seat_max=payload.per_seat_max,
    )
    scorer = heuristic_scoring._SCORERS[QueryKind.DISTRIBUTE]
    checked = 0
    for action in query.legal_actions:
        with heuristic_scoring.Score.tracing():
            value = scorer(query, action)
        store = features.frame(query, action)
        expected: dict[str, float] = {}
        for item, item_value in value.items:
            key = weights.b_key(item)
            expected[key] = expected.get(key, 0.0) + item_value
        checked += 1
        # 与打分器的 parity 是**未加权**的项和（candidate_score 是带权生产路径；
        # ai-v13 里这条键恰好是锚 1.0，落 ai-v14 后带权值会差 0.014 而假红）。
        assert features.unweighted_candidate_score(store) == float(value), action
        assert dict(store.b()) == expected, action

    assert checked >= 3, f"只构造出 {checked} 个分配候选"


def test_every_score_item_literal_in_the_source_maps_to_a_b_key():
    """B 族的键空间对**源码里的每个项名字面量**都是全函数（含批次里没走到的分支）。

    判据是静态的（AST 扫 ``heuristic.py`` 的 ``add`` / ``_item_score`` / ``_net_score`` /
    ``transform`` 首参），故"只在我踩到的那几条分支上碰巧成立"不算数。项名含分隔符
    ``|`` 之类的写法会当场炸——那是键语法的边界，不是运行期惊喜。
    """
    names = _score_item_literals()

    assert len(names) >= 90, f"只认出 {len(names)} 个项名字面量；AST 判据可能失效了"
    for name in sorted(names):
        mapped = features.b_family([(name, 1.0)])

        assert mapped == {weights.b_key(name): 1.0}, f"项名 {name!r} 映射成了 {mapped}"
        assert weights.anchor(weights.b_key(name)) == weights.B_ANCHOR


def _score_item_literals() -> set[str]:
    """``heuristic.py`` 里记分调用首参的**字符串字面量**（静态扫描，不跑对局）。"""
    source = (ROOT / "src" / "sgs" / "agents" / "heuristic.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        callee = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
        if callee not in {"add", "_item_score", "_net_score", "transform"}:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            names.add(first.value)
    # ``_PRICE_ITEM`` 是项名的**常量引用**（"牌价"），不在字面量里；它的真源仍是那个常量。
    names.add(heuristic_scoring._PRICE_ITEM)
    return names


# ---------------------------------------------------------------------------
# ② 确定性与"没接进决策路径"
# ---------------------------------------------------------------------------


def test_the_extraction_is_deterministic_across_python_hash_seeds():
    """跨 ``PYTHONHASHSEED`` 逐字节一致：真跑一局，打印三族特征与候选分。"""
    script = """
import json

from sgs.agents import HeuristicPlayer, features
from sgs.agents import heuristic as heuristic_scoring
from sgs.data import RuleConfig, load_content_pack
from sgs.engine import Engine
from sgs.engine.rng import ai_stream

pack = load_content_pack(deck_profile="standard_108")
rows = []
original = HeuristicPlayer.respond


def respond(player, query):
    for action in query.legal_actions:
        store = features.frame(query, action)
        # **不排序**：映射的顺序（首次出现序）本身就是确定性判据的一部分。
        rows.append([str(query.kind), query.seq, str(action.kind),
                     features.candidate_score(store),
                     list(store.as_mapping().items())])
    return original(player, query)


HeuristicPlayer.respond = respond
engine = Engine.new_game(
    seed=7008, rule_config=RuleConfig(player_count=5), pack=pack,
    hero_pool=(),
)
engine.run([HeuristicPlayer(ai_stream(7008, seat)) for seat in range(5)])
print(json.dumps(rows, sort_keys=True))
"""
    outputs = []
    for seed in ("0", "1"):
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(completed.stdout)

    assert outputs[0] == outputs[1], "跨 PYTHONHASHSEED 的特征读数不一致"
    assert len(outputs[0]) > 1000, "子进程没打印出读数；脚本可能没跑起来"


def test_the_weights_table_is_wired_into_the_decision_path():
    """接线：决策路径读 ``weights``（B 族读口）+ ``features.bucket``（桶 token，票 08a）。

    B 族的值必须来自既有的 ``Score.add`` 分项（票 02 的 trace），所以决策路径不需要特征
    提取器本身；08b 的接线只读 ``weights``。`ai-train` 票 08a 起 ``respond`` 另把询问级的
    局面桶（``features.bucket``）交给权重读口——桶化发生在**键**上，不进 ``features.frame``。
    ``features`` 的其余入口（``frame`` / ``c_family`` …）仍在工具侧，决策路径一个都不调，
    否则会把 A / C 提取多算一遍。

    **ai-v18 票 01（斗地主修正表）**：``respond`` 另通
    :func:`~sgs.agents.features.doudizhu_correction` 读**斗地主修正特征**（只在
    ``view.variant == "doudizhu"`` 且修正表非零时才算，零修正整段跳过），变体字面量取
    ``features.DOUDIZHU_VARIANT``（唯一真源）。A / C 提取仍不进决策路径——修正特征不是三族
    特征的第二条路，它有自己的表（``ddz|…``、锚 0、只对斗地主生效）。
    """
    source = (ROOT / "src" / "sgs" / "agents" / "heuristic.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module in {"features", "weights"}:
                imported.add(node.module)
            for alias in node.names:
                if alias.name in {"features", "weights"}:
                    imported.add(alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name.rsplit(".", 1)[-1]
                if name in {"features", "weights"}:
                    imported.add(name)

    assert "weights" in imported, "08b 必须把权重表接进决策路径"
    assert "features" in imported, "08a 的桶 token 必须来自 features.bucket（唯一真源）"
    used = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "features"
    }
    assert used == {"bucket", "DOUDIZHU_VARIANT", "doudizhu_correction"}, (
        f"决策路径对 features 的读口变了：{sorted(used)}——桶 token（`bucket`）与斗地主修正"
        "（`DOUDIZHU_VARIANT` / `doudizhu_correction`）之外，frame / A / C 提取是工具侧入口"
    )


# ---------------------------------------------------------------------------
# D4 桶化（`ai-train` 票 08b）：token 来自共用构造器；桶在权重键上，不在 frame
# ---------------------------------------------------------------------------


def test_the_d4_query_bucket_comes_from_the_shared_position_constructor():
    """D4 的桶 token 由 ``features.bucket`` 从共用询问算：2 人 / PLAY_PHASE ⇒ ``a0p0``。

    token 在测试里**只作为期望值**出现；约束（``semantic_constraints``）与读路径都从
    ``features.bucket`` 现算，不手抄。
    """
    from support import d4_actions, d4_query

    query = d4_query()
    token = features.bucket(query)
    assert features.validate_bucket_token(token) == token
    # 桶化在**权重读口**（键）上，不进 frame：D4 两个候选的 B 键仍是基键。
    for action in d4_actions(query):
        keys = features.frame(query, action).b()
        assert keys, "D4 候选没有 B 项，夹具失效"
        assert all("@" not in key for key in keys), keys


def test_all_one_bucket_weights_reproduce_the_d4_score_float_for_float(
    monkeypatch: pytest.MonkeyPatch,
):
    """桶权重全 1 ⇒ D4 候选的带权分逐 float 等于原 ``Score`` 总分。

    08a 的整局 parity 覆盖真实对局；这条把同一个桶化读口钉在 08b 的 D4 询问上：
    token 来自 ``features.bucket``、键来自 ``weights.bucket_key``，不另写回落链。
    """
    from support import d4_actions, d4_query

    query = d4_query()
    token = features.bucket(query)
    table = weights.WeightTable(
        name="d4-all-one",
        families=(weights.FAMILY_B,),
        rows=tuple(
            (weights.bucket_key(item, token), weights.WEIGHT_SCALE)
            for item in ("装备先手", "伤害牌底价", "目标数")
        ),
    )
    weights.b_weight_cached.cache_clear()
    monkeypatch.setattr(weights, "SHARED_B", table)
    assert weights.has_bucketed_b() is True
    try:
        scorer = heuristic_scoring._SCORERS[QueryKind(query.kind)]
        actions = d4_actions(query)
        for action in actions:
            with heuristic_scoring.Score.tracing():
                bare = float(scorer(query, action))
            weighted = heuristic_scoring._weighted_candidate_score(
                scorer, query, action, token
            )
            assert weighted == bare, action
        assert len(actions) == 2
    finally:
        weights.b_weight_cached.cache_clear()


# ---------------------------------------------------------------------------
# ③ A 族完备性：每条流水线的每个步骤 + 每个 Hook.timing
# ---------------------------------------------------------------------------


def _declared_flows():
    """``skill_id -> [(timing 或 None, SkillFlow)]``（与 ``tools/dump_public_surface.py`` 同源）。"""
    from sgs.skills.active import ACTIVE_SKILLS
    from sgs.skills.preactivation import FLOWS

    flows: dict[str, list] = {skill_id: list(entries) for skill_id, entries in FLOWS.items()}
    for skill in ACTIVE_SKILLS:
        flow = getattr(skill, "flow", None)
        if flow is not None:
            flows.setdefault(skill.skill_id, []).append((None, flow))
    return flows


def test_every_flow_step_yields_an_a_key():
    """``SkillFlow`` 的**每个步骤**都产出一个键：逐流水线、逐叶子步骤走一遍。

    主动技的效果编号是 ``(技能, 流水线名, 0)``——``Cause.order`` 对主动技恒 0
    （``Engine._skill_cause``：一条流水线就是一条效果），故"每个步骤"在这里是**逐步骤
    核两件事**：

    1. 这一步在票 05 的可见性表里有一行（``STEP_VISIBILITY[技能][步骤名]``）——步骤是**真的
       存在过声明里**，不是循环变量空转；
    2. 它所属的那条效果编号能成键、且锚是个有限数。

    **不许空转**：``steps_seen`` 单独计数并下界断言——流水线全部退化成"零叶子步骤"时，
    ``flows_seen`` 仍是 217，只有 ``steps_seen`` 会塌到 0。
    """
    from sgs.skills.flow import flow_steps
    from sgs.skills.visibility import STEP_VISIBILITY

    flows = _declared_flows()
    flows_seen = 0
    steps_seen = 0
    problems: list[str] = []
    for skill_id in sorted(flows):
        for _timing, flow in flows[skill_id]:
            flows_seen += 1
            steps = flow_steps(flow)
            steps_seen += len(steps)
            try:
                key = weights.a_key(skill_id, flow.name, 0, "move:DRAW", "unknown")
            except ValueError as error:
                problems.append(f"{skill_id}:{flow.name} 成不了键：{error}")
                continue
            if not math.isfinite(weights.anchor(key)):
                problems.append(f"{skill_id}:{flow.name} 的锚不是有限数")
            # 没有叶子步骤的流水线是**合法的**（效果直接从发动回调跑，如【奸雄】）：它没有
            # 步骤要覆盖，但它的效果编号已在上一步核过。
            for step in steps:
                row = STEP_VISIBILITY.get(skill_id, {}).get(step.key)
                if row is None:
                    problems.append(f"{skill_id}:{flow.name} 的步骤 {step.key!r} 没登记")

    assert flows_seen >= 200, f"只走过 {flows_seen} 条流水线；派生目标可能指错了"
    assert steps_seen >= 200, (
        f"只走到 {steps_seen} 个叶子步骤（{flows_seen} 条流水线）——"
        "流水线全退化成'零步骤'时这条会塌，`flows_seen` 不会"
    )
    assert not problems, "；".join(problems[:5])


def test_every_hook_timing_yields_an_a_key():
    """每个 ``Hook.timing`` 都产出一个键（序 = 同一时机内的第几条，与 ``cause_for_hook`` 同源）。

    也核**每个 ``Timing`` 值都在键里成得了一个键**（不只是被某条钩子用到的那几个），以及
    ``Hook`` 的序可以从声明派生（同机时的第几条）——这条派生真源在
    ``sgs.skills.catalog.cause_for_hook``，本测试按同一口径复算并逐条比对。
    """
    from sgs.skills.catalog import CATALOG, cause_for_hook
    from sgs.timing import Timing

    created = 0
    problems: list[str] = []
    timings = set()
    for skill_id in sorted(CATALOG):
        definition = CATALOG[skill_id]
        for hook in definition.hooks:
            timings.add(hook.timing.value)
            peers = [peer for peer in definition.hooks if peer.timing is hook.timing]
            order = peers.index(hook)
            created += 1
            try:
                key = weights.a_key(skill_id, hook.timing.value, order, "delta:hp_change", "self")
            except ValueError as error:
                problems.append(f"{skill_id}@{hook.timing.value}[{order}] 成不了键：{error}")
                continue
            if not isinstance(weights.anchor(key), float):
                problems.append(f"{skill_id}@{hook.timing.value}[{order}] 的锚不是数")

    assert created >= 200, f"只走过 {created} 条钩子；派生目标可能指错了"
    assert len(timings) >= 20, f"只见到 {len(timings)} 个时机值"
    assert not problems, "；".join(problems[:5])

    # 帧内接缝和钩子共用同一个 `Cause` 生产者（`cause_for_hook` 的 `seam:<kind>` 那一档），
    # 故它们也必须成键——漏一条就是"这一类公开事实永远没有特征"。
    seams = 0
    for skill_id in sorted(CATALOG):
        for seam in CATALOG[skill_id].seams:
            peers = [peer for peer in CATALOG[skill_id].seams if peer.kind is seam.kind]
            trigger = f"seam:{seam.kind.value}"
            weights.anchor(
                weights.a_key(skill_id, trigger, peers.index(seam), "delta:hp_change", "self")
            )
            seams += 1
    assert seams >= 1, "一条接缝都没走到；派生目标可能指错了"

    # 每个 Timing 值都能成键（含今天没有钩子的时机：新钩子挂上去时键语法已经就位）。
    for timing in Timing:
        weights.anchor(
            weights.a_key("hero.none.skill", timing.value, 0, "delta:hp_change", "self")
        )

    # 序的派生与引擎侧同一口径：拿真实实例算一次 `cause_for_hook`，逐字段比对。
    from sgs.data import load_content_pack as _load
    from sgs.engine import Engine
    from sgs.skills.catalog import resolve_instances

    # 固定五将（**不用**随机将池）：本测试只核 `cause_for_hook` 的实例派生，不需要随机配将；
    # 池子加入新武将后 7011 的随机抽取会换人（势桓阶票加入后只剩 3 条钩子，撞 `>=4` 的
    # 健全性下限）。固定五将里含势桓阶【共谋】，既稳定又覆盖新钩子。
    engine = Engine.new_game(
        seed=7011,
        rule_config=RuleConfig(player_count=5),
        pack=_load(deck_profile="standard_108"),
        heroes=("shi_huanjie", "zhong_hui", "feng_yujin", "lingcao", "zhugeke_mobile"),
    )
    checked = 0
    for instance in resolve_instances(engine.state):
        definition = CATALOG[instance.skill_id]
        for hook in definition.hooks:
            cause = cause_for_hook(instance, hook)
            order = [peer for peer in definition.hooks if peer.timing is hook.timing].index(hook)
            assert (cause.trigger, cause.order) == (hook.timing.value, order)
            weights.anchor(
                weights.a_key(instance.skill_id, cause.trigger, cause.order, "move:DRAW", "self")
            )
            checked += 1
    assert checked >= 4, f"只核到 {checked} 条钩子；实例解析可能指错了"


# ---------------------------------------------------------------------------
# ④ C 族：恒定 5 值、机械展开
# ---------------------------------------------------------------------------


def _view(identities, seat=1):
    players = tuple(
        PlayerPublic(
            seat=index,
            hp=4,
            hp_max=4,
            hand_count=2,
            alive=True,
            equip=(),
            judge=(),
            identity=identity,
        )
        for index, identity in enumerate(identities)
    )
    return PlayerView(
        seat=seat,
        players=players,
        self_hand=(),
        deck_count=60,
        discard=(),
        processing=(),
        turn_seat=0,
        phase=Phase.PLAY,
    )


def _cause(skill_id="hero.caocao.jianxiong", trigger="DAMAGE_TAKE", order=0):
    return Cause(
        owner=3, skill_id=skill_id, source=f"hero:{skill_id}", trigger=trigger, order=order
    )


def _answer(seq, actor, targets, fact_class="answer:UseCard", cause=None):
    return PublicEvent(
        seq=seq,
        kind=FactKind.ANSWER,
        fact_class=fact_class,
        actor=actor,
        targets=targets,
        window="PLAY_PHASE",
        cause=cause,
        payload=UseCard(
            answers_seq=seq,
            card=CardRef(card_id=seq, type="slash", name="slash"),
            targets=targets,
        ),
    )


def test_the_relation_classes_are_exactly_the_closed_five():
    """C / A 族的关系轴是**闭集 5 值**，且锚表与它同序同键。"""
    assert weights.RELATION_CLASSES == (
        "self",
        "known_ally",
        "unknown",
        "known_enemy",
        "lord",
    )
    assert tuple(weights.C_ANCHORS) == weights.RELATION_CLASSES
    for relation in weights.RELATION_CLASSES:
        assert weights.anchor(weights.c_key("move:DRAW", relation)) == weights.C_ANCHORS[relation]
    # C 族的锚是**既有关系系数**：与启发式的那一个幅度逐值同步（抄了字面量就要有漂移断言）。
    assert weights.C_ANCHORS["known_enemy"] == heuristic_scoring._RELATION_FOCUS
    assert weights.C_ANCHORS["known_ally"] == -heuristic_scoring._RELATION_FOCUS


def test_the_relation_class_reads_the_same_relations_the_scorer_does():
    """5 个关系类各归各档：自己 / 主公 / 已明盟友 / 已明敌人 / 未明。

    判据走 ``_identity_relation``（打分路径用的**同一个函数**），故这里同时钉住"关系类不会
    与打分器的敌我判断说两套话"。
    """
    view = _view((Identity.LORD, Identity.LOYALIST, Identity.LOYALIST, Identity.REBEL, None))

    assert features.relation_class(view, 1) == "self"
    assert features.relation_class(view, 0) == "lord"
    assert features.relation_class(view, 2) == "known_ally"
    assert features.relation_class(view, 3) == "known_enemy"
    assert features.relation_class(view, 4) == "unknown"
    # 越界座位不猜（与 I1 的"算不出就中性"同一条口径）。
    assert features.relation_class(view, 9) == "unknown"


def test_the_relation_class_speaks_pve_too():
    """PvE 的阵营全公开 ⇒ 读的是同一条"已亮明"档，读出确定的友 / 敌（不新增读点）。"""
    view = _view((Identity.ALLY, Identity.ENEMY, Identity.ALLY), seat=0)

    assert features.relation_class(view, 1) == "known_enemy"
    assert features.relation_class(view, 2) == "known_ally"


def test_the_c_family_expands_events_times_relations_mechanically():
    """C 族 = 公开事实 × 关系类的**计数**（多目标逐座位计一次；无目标退回 actor）。"""
    view = _view((Identity.LORD, Identity.LOYALIST, Identity.LOYALIST, Identity.REBEL, None))
    events = (
        # 打到我身上（自己是"自己"那一档）
        _answer(1, 3, (1,), cause=_cause()),
        # 一次打两个人：主公 + 已明敌人
        _answer(2, 3, (0, 3)),
        # 引擎级事件（没有起因）：actor 自己落 self
        _answer(3, 1, (), fact_class="answer:EndPhase"),
    )
    with_history = view.model_copy(update={"public_history": events})

    counts = features.c_family(with_history)

    assert dict(counts) == {
        weights.c_key("answer:UseCard", "self"): 1.0,
        weights.c_key("answer:UseCard", "lord"): 1.0,
        weights.c_key("answer:UseCard", "known_enemy"): 1.0,
        weights.c_key("answer:EndPhase", "self"): 1.0,
    }


def test_the_c_key_space_is_every_registered_fact_class_times_the_five_relations():
    """静态键空间 = 登记过的**事实类** × 5 个关系类；每个键的锚都读得出来。

    事实类的闭集是 ``ENGINE_LEVEL_FACT_CLASSES``（新增 delta / 动作类型必须在
    ``sgs.state`` 登记，未登记即红）——故"新出现一种事实"会自动进键空间，不需要回来补表。
    """
    from sgs.state import ENGINE_LEVEL_FACT_CLASSES as classes

    assert len(classes) >= 35, f"只登记了 {len(classes)} 个事实类；枚举目标可能指错了"
    keys = [
        weights.c_key(fact_class, relation)
        for fact_class in sorted(classes)
        for relation in weights.RELATION_CLASSES
    ]
    assert len(keys) == len(classes) * 5
    for key in keys:
        assert isinstance(weights.anchor(key), float)


def test_an_unknown_relation_or_fact_class_shape_fails_closed():
    """键语法 **fail-closed**：认不出的前缀 / 第六个关系类 / 空的项名一律炸，不静默落默认。"""
    with pytest.raises(ValueError):
        weights.family("x|move:DRAW|self")
    with pytest.raises(ValueError):
        weights.family("")
    with pytest.raises(ValueError):
        weights.b_key("")
    with pytest.raises(ValueError):
        weights.b_key("a|b")
    with pytest.raises(ValueError):
        weights.c_key("move:DRAW", "known_neutral")
    with pytest.raises(ValueError):
        weights.a_key("hero.x.y", "TIMING", -1, "move:DRAW", "self")
    with pytest.raises(ValueError):
        weights.anchor("c|move:DRAW")  # 少了关系类


# ---------------------------------------------------------------------------
# ⑤ 0 样本不归零
# ---------------------------------------------------------------------------


def test_a_key_without_samples_reads_its_anchor_not_zero():
    """**0 样本不归零**：没有样本的键读到 ``anchor``（手写值），不是 0 分。

    否则新武将上线的头几天，AI 恰好对"最新那条技能"没有任何意见。三族各来一条：B = 1.0、
    C = 既有关系系数、A = 查不到标量时的典型价（``unregistered_anchor``，今天 2.0）。
    所选键必须**真的不在** 08b 落仓的 A / C 表里——上线权重后，用``move:LOSE`` 这类
    已观测事实会测到"拟合值"，而不是"0 样本回锚"。
    """
    keys = {
        weights.b_key("一个还没人登记过的项名"): weights.B_ANCHOR,
        # 事实类用**虚构**的（`move:LOSE` 已经在 08b 的 A / C 首轮拟合里有值了）。
        weights.c_key("move:__NEVER_OBSERVED__", "known_enemy"): weights.C_ANCHORS[
            "known_enemy"
        ],
        # 查不到的技能读**典型价**（常量档众数 2.0），不是 0；4.0 的【奸雄】常量锚由下一条
        # `test_an_unregistered_or_shaped_skill_still_reads_a_nonzero_anchor` 覆盖。
        weights.a_key(
            "hero.nosuch.never_observed", "TURN_START", 0, "move:DRAW", "self"
        ): weights.unregistered_anchor(),
    }

    for key, expected in keys.items():
        assert weights.weight(key) == expected
        assert weights.weight(key) != 0.0

    # "没有样本"是真的：两类表里都没有这一行（不是"表里恰好写了锚"）。
    assert weights.SHARED_B.value(weights.b_key("一个还没人登记过的项名")) is None
    a_key = weights.a_key(
        "hero.nosuch.never_observed", "TURN_START", 0, "move:DRAW", "self"
    )
    c_key = weights.c_key("move:__NEVER_OBSERVED__", "known_enemy")
    assert weights.IDENTITY_AC.value(a_key) is None
    assert weights.IDENTITY_AC.value(c_key) is None


def test_an_unregistered_or_shaped_skill_still_reads_a_nonzero_anchor():
    """锚**是全函数**，而且新技能 / 形状档技能读到的是**手写值的典型价**，不是 0。

    票面："0 样本的键读出来是 anchor，不是 0"。新武将上线时它的技能正好落这一格——读到 0
    就成了"AI 恰好对最新那条技能没有任何意见"。典型价 = 常量档的**众数**（今天 2.0，163 个
    常量里出现 45 次）；这条把读数钉成字面量，表变了要人重读一次。
    """
    assert weights.unregistered_anchor() == 2.0
    assert weights.unregistered_anchor() > 0.0
    unregistered = weights.a_key("hero.nosuch.nothing", "TURN_START", 0, "move:DRAW", "self")
    assert weights.anchor(unregistered) == weights.unregistered_anchor()
    # 形状档（【仁德】的手写值依赖局面，不是一个数）不冒充常量锚，但也不落 0。
    shaped = weights.a_key("hero.liubei.rende", "PHASE_PLAY_IDLE", 0, "move:DRAW", "self")
    assert weights.anchor(shaped) == weights.unregistered_anchor()
    # 常量档则给出那个常量（【奸雄】4.0）。
    constant = weights.a_key("hero.caocao.jianxiong", "DAMAGE_TAKE", 0, "move:DRAW", "self")
    assert weights.anchor(constant) == 4.0


# ---------------------------------------------------------------------------
# ⑥ 尾部追加 + 分块
# ---------------------------------------------------------------------------


def test_appending_a_row_never_changes_an_existing_value():
    """**只许尾部追加**：新增一行键不改任何既有键的数值（``fit`` 返回新表，旧表逐位不变）。"""
    table = weights.SHARED_B.fit(weights.b_key("第一行"), 2000).fit(
        weights.b_key("第二行"), 3000
    )
    before_keys = table.keys()
    before_values = table.values()

    after = table.fit(weights.b_key("第三行"), 4000)

    assert after.keys() == (*before_keys, weights.b_key("第三行"))
    assert after.values()[: len(before_values)] == before_values
    assert table.keys() == before_keys, "``fit`` 不许原地改既有表"
    assert table.values() == before_values


def test_a_duplicate_or_foreign_family_row_fails_closed():
    """重复键 / 串族 / 非 float 一律构造期炸（静默覆盖会让"哪个数算数"没人答得上来）。"""
    table = weights.SHARED_B.fit(weights.b_key("一行"), 1500)

    with pytest.raises(ValueError):
        table.fit(weights.b_key("一行"), 2500)
    with pytest.raises(ValueError):
        table.fit(weights.c_key("move:DRAW", "self"), 1000)
    with pytest.raises(ValueError):
        weights.WeightTable(
            name="bad",
            families=(weights.FAMILY_B,),
            rows=((weights.b_key("x"), 1.5),),
        )
    with pytest.raises(ValueError):
        weights.WeightTable(
            name="bad",
            families=(weights.FAMILY_B,),
            rows=((weights.c_key("move:DRAW", "self"), 1000),),
        )


def test_the_mode_blocks_are_one_per_mode():
    """A / C 族**按模式各一份**：``MODE_BLOCKS`` 的键集恰等于 ``Mode``，各块只收 A / C 族。"""
    assert set(weights.MODE_BLOCKS) == set(Mode)
    for mode, table in weights.MODE_BLOCKS.items():
        assert table.families == (weights.FAMILY_A, weights.FAMILY_C), mode
        for key, value in table.rows:
            assert weights.family(key) in (weights.FAMILY_A, weights.FAMILY_C)
            assert isinstance(value, int) and not isinstance(value, bool)
    assert weights.SHARED_B.families == (weights.FAMILY_B,)
    for key, value in weights.SHARED_B.rows:
        assert weights.family(key) == weights.FAMILY_B
        assert isinstance(value, int) and not isinstance(value, bool)


def test_the_shared_b_block_is_read_for_every_mode():
    """B 族跨模式共享：同一 B 键在三种模式下读到**同一个数**（A / C 才分块）。"""
    key = weights.b_key("伤害牌底价")
    key_a = weights.a_key("hero.caocao.jianxiong", "DAMAGE_TAKE", 0, "move:LOSE", "self")

    assert len({weights.weight(key, mode) for mode in Mode}) == 1
    # A 族的读法不随模式变（B 共享、A / C 分块；只有身份局那块可能有拟合值）。
    assert len({weights.weight(key_a, mode) for mode in Mode}) == 1


# ---------------------------------------------------------------------------
# ⑦ 金录像零字节变化（票面要求显式断言）
# ---------------------------------------------------------------------------


def test_the_golden_replays_are_byte_identical():
    """47 条标准 108 金录像**逐字节不变**——真源仍是 ``tools/check_goldens.sh``。

    本票不碰引擎，但 ``heuristic.py`` 改过一行（``scorer.anchor``）：票面要求的"显式断言"
    因此不能只是"应该自动成立"。这里把那条脚本接进本票的用例（实测 ≈1 s），不另抄一份
    判据——`tests/test_goldens.sh` 在门禁里跑的仍是同一支脚本。
    """
    completed = subprocess.run(
        ["bash", "tools/check_goldens.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "逐字节不变" in completed.stdout, completed.stdout


# ---------------------------------------------------------------------------
# ⑧ 兜底：B 族没有第二个来源
# ---------------------------------------------------------------------------


def test_a_scorer_that_does_not_trace_is_rejected():
    """打分器没开 trace / 返回裸 float ⇒ 直接炸，不静默给一条零特征。

    "零特征"会让 candidate_score 变成 0 分而不是"没有 B 族"——那种静默会把一整类候选
    压到 Pass 之下，且没有任何红灯。
    """
    captured: list[object] = []
    original = HeuristicPlayer.respond

    def respond(player, query, _original=original):
        if not captured:
            captured.append(query)
        return _original(player, query)

    HeuristicPlayer.respond = respond
    try:
        engine = Engine.new_game(
            seed=SEEDS[0], rule_config=RuleConfig(player_count=5), pack=PACK, hero_pool=()
        )
        engine.run([HeuristicPlayer(ai_stream(SEEDS[0], seat)) for seat in range(5)])
    finally:
        HeuristicPlayer.respond = original

    query = captured[0]
    action = query.legal_actions[0]
    # ``extract`` 是 ``frame().as_mapping()`` 的扁平视图（"每项一个 float"的那份映射）。
    assert features.extract(query, action) == features.frame(query, action).as_mapping()

    kind = QueryKind(query.kind)
    table = heuristic_scoring._SCORERS
    heuristic_scoring._SCORERS = type(table)(
        {**table, kind: lambda _query, _action: 0.0}
    )
    try:
        with pytest.raises(ValueError, match="没有交出分项"):
            features.frame(query, query.legal_actions[0])
    finally:
        heuristic_scoring._SCORERS = table


# ---------------------------------------------------------------------------
# ⑨ 斗地主修正表（ai-v18 票 01 / spec §2.2 / ADR-047）
#
# 另一张表、另一套键（`ddz|<块>|<特征>`）、**锚 0**：不并入 SHARED_B、不走三族的键语法、
# 只对 `variant == "doudizhu"` 生效。判据五条：① 键空间与锚；② 表只许尾部追加 / fail-closed；
# ③ 三组独立开关；④ 共用块 + 身份块相加；⑤ 暗牌槽位按张数合并、槽位编号从不进特征。
# ---------------------------------------------------------------------------


def _card(card_id: int, type_id: str) -> CardRef:
    """一张合成牌（只给牌名与 id：特征只读牌面「类型」这一格）。"""
    return CardRef(card_id=card_id, type=type_id, name=type_id)


def _doudizhu_view(
    *,
    observer: int,
    landlord: int,
    variant: str | None = "doudizhu",
    hand: tuple[CardRef, ...] = (),
    judge: tuple[CardRef, ...] = (),
    equip: tuple[CardRef, ...] = (),
    hp: tuple[int, int, int] = (4, 4, 4),
    hand_counts: tuple[int, int, int] = (0, 0, 0),
    chained: tuple[bool, bool, bool] = (False, False, False),
    processing: tuple[CardRef, ...] = (),
    hero_zone_cards: tuple[CardRef, ...] = (),
    borrowed_hand: tuple[CardRef, ...] = (),
    turn_seat: int | None = None,
) -> PlayerView:
    """三座斗地主的视角（地主 = 唯一的 ``ENEMY``、两名农民 = ``ALLY``，全员明置）。"""
    players = tuple(
        PlayerPublic(
            seat=index,
            hp=hp[index],
            hp_max=4,
            hand_count=hand_counts[index],
            alive=True,
            equip=equip if index == observer else (),
            judge=judge if index == observer else (),
            chained=chained[index],
            identity=Identity.ENEMY if index == landlord else Identity.ALLY,
        )
        for index in range(3)
    )
    return PlayerView(
        seat=observer,
        players=players,
        self_hand=hand,
        deck_count=60,
        discard=(),
        processing=processing,
        turn_seat=observer if turn_seat is None else turn_seat,
        phase=Phase.PLAY,
        variant=variant,
        hero_zone_cards=hero_zone_cards,
        borrowed_hand=borrowed_hand,
    )


def test_the_doudizhu_correction_has_its_own_key_space_and_a_zero_anchor():
    """判据①：键 ``ddz|<块>|<特征>``；**不进三族**（``family`` 对它 fail-closed）；锚 = 0。"""
    assert weights.correction_key("shared", "g1_slash") == "ddz|shared|g1_slash"
    assert weights.correction_key("lord", "g1_slash") == "ddz|lord|g1_slash"
    assert weights.correction_key("farmer", "g2_peach_left") == "ddz|farmer|g2_peach_left"
    for bad_block in ("middle", "", "LORD", None):
        with pytest.raises(ValueError):
            weights.correction_key(bad_block, "g1_slash")
    for bad_feature in ("", "g1|slash", None):
        with pytest.raises(ValueError):
            weights.correction_key("shared", bad_feature)
    # 新键前缀不是 B / C / A 三族：``family`` 照旧 fail-closed（两张表不许混读）。
    with pytest.raises(ValueError):
        weights.family(weights.correction_key("shared", "g1_slash"))

    # 本票**初始全零**：空表 ⇒ 零修正 ⇒ 每个特征都读到锚 0（不是 B 表的 1.0）。
    assert weights.DOUDIZHU_CORRECTION.rows == ()
    assert weights.has_correction() is False
    assert weights.CORRECTION_ANCHOR == 0.0
    assert weights.correction_weight_cached("g1_slash", "lord") == 0.0
    with pytest.raises(ValueError):
        weights.correction_weight_cached("g1_slash", "peasant")


def test_a_correction_table_row_is_append_only_and_fails_closed():
    """判据②：只许尾部追加；串键 / 非整数刻度 / 重复键一律构造期炸。"""
    table = weights.CorrectionTable(name="probe", rows=())
    grown = table.fit(weights.correction_key("shared", "g1_slash"), 2000)

    assert table.rows == (), "``fit`` 不许原地改既有表"
    assert grown.keys() == ("ddz|shared|g1_slash",)
    assert grown.values() == (2000,)
    assert grown.value(weights.correction_key("shared", "g1_slash")) == 2000
    assert grown.value(weights.correction_key("lord", "g1_slash")) is None
    with pytest.raises(ValueError):
        grown.fit(weights.correction_key("shared", "g1_slash"), 3000)
    with pytest.raises(ValueError):
        weights.CorrectionTable(name="bad", rows=(("b|探针", 1000),))
    with pytest.raises(ValueError):
        weights.CorrectionTable(name="bad", rows=(("ddz|middle|g1_slash", 1000),))
    with pytest.raises(ValueError):
        weights.CorrectionTable(name="bad", rows=(("ddz|shared|g1_slash", 1.5),))


def test_the_correction_weight_sums_the_shared_block_and_the_identity_block(monkeypatch):
    """判据④：一个特征的权重 = ``共用块 + 身份块``；身份块按座位身份取（不按人数猜）。"""
    rows = (
        (weights.correction_key("shared", "g1_slash"), 2000),
        (weights.correction_key("lord", "g1_slash"), 3000),
        (weights.correction_key("farmer", "g1_slash"), 5000),
    )
    monkeypatch.setattr(
        weights, "DOUDIZHU_CORRECTION", weights.CorrectionTable(name="probe", rows=rows)
    )
    weights.correction_weight_cached.cache_clear()
    try:
        assert weights.has_correction() is True
        assert weights.correction_weight_cached("g1_slash", "lord") == 5.0
        assert weights.correction_weight_cached("g1_slash", "farmer") == 7.0
        # 没登记的特征读锚 0，不借别格的数。
        assert weights.correction_weight_cached("g9_never", "lord") == 0.0

        slash = _card(1, "slash")
        landlord_view = _doudizhu_view(observer=2, landlord=2, hand=(slash,))
        action = UseCard(answers_seq=1, card=slash, targets=(0,))
        query = PlayPhaseQuery(
            seq=1,
            actor=2,
            timing=Timing.PHASE_PLAY_IDLE,
            prompt="出牌阶段。",
            legal_actions=(action,),
            view=landlord_view,
        )
        features_here = features.doudizhu_features(query, action)
        assert features_here["g1_slash"] == 1.0
        # 地主块 5.0 × g1_slash（1.0）；其余特征没登记行 ⇒ 读锚 0，一分不加。
        assert features.doudizhu_correction(query, action) == pytest.approx(5.0)
        assert features.doudizhu_correction(query, action) == pytest.approx(
            sum(
                value * weights.correction_weight_cached(name, "lord")
                for name, value in features_here.items()
            )
        )
        assert features_here["g1_target_hp"] == 4.0
        assert weights.correction_weight_cached("g1_target_hp", "lord") == 0.0
    finally:
        weights.correction_weight_cached.cache_clear()


def test_the_six_correction_groups_are_switched_independently(monkeypatch):
    """判据③：每组一个开关，关掉 = **不产出该组的特征**（不是把权重置零）。"""
    assert features.enabled_correction_groups() == ("g1", "g2", "g3", "g4", "g5", "g6")

    slash = _card(1, "slash")
    spare = _card(2, "slash")
    view = _doudizhu_view(observer=2, landlord=2, hand=(slash, spare))
    action = UseCard(answers_seq=1, card=slash, targets=(0,))
    query = PlayPhaseQuery(
        seq=1,
        actor=2,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=(action,),
        view=view,
    )

    full = features.doudizhu_features(query, action)
    assert {"g1_slash", "g1_target_hp", "g1_extra_slash"} <= set(full)
    assert not [name for name in full if name.startswith(("g2_", "g3_"))]
    assert features.doudizhu_features(query, action, groups=("g2", "g3")) == {}
    assert features.doudizhu_features(query, action, groups=("g1",)) == full

    monkeypatch.setattr(
        weights,
        "CORRECTION_GROUP_SWITCHES",
        {
            "g1": False,
            "g2": True,
            "g3": True,
            "g4": False,
            "g5": False,
            "g6": False,
        },
    )
    assert features.enabled_correction_groups() == ("g2", "g3")
    assert features.doudizhu_features(query, action) == {}
    assert features.doudizhu_features(query, action, groups=("g1",)) == full


def test_a_non_doudizhu_or_anonymous_identity_gets_no_correction_features():
    """``variant`` 是唯一开闸读点：不是斗地主 / 身份看不见 ⇒ **一条特征都不产出**。"""
    slash = _card(1, "slash")
    action = UseCard(answers_seq=1, card=slash, targets=(0,))
    for variant in (None,):
        view = _doudizhu_view(observer=2, landlord=2, hand=(slash,), variant=variant)
        query = PlayPhaseQuery(
            seq=1,
            actor=2,
            timing=Timing.PHASE_PLAY_IDLE,
            prompt="出牌阶段。",
            legal_actions=(action,),
            view=view,
        )
        assert features.doudizhu_features(query, action) == {}
        assert features.doudizhu_correction(query, action) == 0.0

    # 身份看不见（不是友 / 敌两侧）⇒ 身份块选不出来 ⇒ fail-closed（不加修正）。
    anonymous = _doudizhu_view(observer=2, landlord=2, hand=(slash,))
    players = tuple(
        player.model_copy(update={"identity": None}) for player in anonymous.players
    )
    view = anonymous.model_copy(update={"players": players})
    assert features.correction_identity(view) is None
    query = PlayPhaseQuery(
        seq=1,
        actor=2,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=(action,),
        view=view,
    )
    assert features.doudizhu_features(query, action) == {}
    assert features.doudizhu_correction(query, action) == 0.0


def test_the_correction_features_reach_each_group_on_a_real_situation():
    """三组各自真的产出（农民抢攻 / 飞扬 / 摸二回一）：不是只登记了名字。"""
    slash = _card(1, "slash")
    dodge = _card(4, "dodge")
    farmer_view = _doudizhu_view(
        observer=0, landlord=2, hand=(slash, dodge), hand_counts=(2, 0, 3)
    )
    attack = UseCard(answers_seq=1, card=slash, targets=(2,))
    play = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=(attack,),
        view=farmer_view,
    )
    farmer = features.doudizhu_features(play, attack)
    assert {
        "g2_lord_hp",
        "g2_lord_hand",
        "g2_first_farmer",
        "g2_self_hp",
        "g2_ally_hp",
        "g2_dodge_left",
    } <= set(farmer)
    assert farmer["g2_lord_hp"] == 4.0 and farmer["g2_lord_hand"] == 3.0
    assert farmer["g2_self_hp"] == 4.0 and farmer["g2_ally_hp"] == 4.0
    assert not [name for name in farmer if name.startswith(("g1_", "g3_"))]

    judge_card = _card(7, "indulgence")
    landlord_view = _doudizhu_view(
        observer=2,
        landlord=2,
        hand=(_card(3, "dodge"), _card(4, "peach"), _card(8, "wine")),
        judge=(judge_card,),
        hp=(4, 4, 3),
    )
    feiyang = ActivateSkill(answers_seq=1, skill_id=features._FEIYANG_SKILL)
    judge_query = PlayPhaseQuery(
        seq=1,
        actor=2,
        timing=Timing.PHASE_JUDGE,
        prompt="是否发动【飞扬】？",
        legal_actions=(feiyang,),
        view=landlord_view,
    )
    mode = features.doudizhu_features(judge_query, feiyang)
    assert mode["g3_feiyang"] == 1.0
    assert mode["g3_feiyang_judge"] == 1.0
    # 「弃牌后的防御」= 付掉 2 张手牌**之后**的防御下界（验收 2026-12-19 点名：旧写法数的是
    # 弃牌前的手牌）。手牌里 3 张防御 ⇒ 最坏情况弃掉 2 张 ⇒ 下界 1。
    assert mode["g3_feiyang_defense_floor"] == 1.0
    assert "g3_feiyang_defense" not in mode
    assert mode["g3_feiyang_hp"] == 3.0

    draw = SelectOption(answers_seq=1, choice=features._REWARD_DRAW)
    recover = SelectOption(answers_seq=1, choice=features._REWARD_RECOVER)
    reward_query = SelectOptionQuery(
        seq=1,
        actor=0,
        timing=Timing.DEATH_ON,
        prompt="摸 2 张牌 / 回复 1 点体力？",
        legal_actions=(draw, recover),
        view=_doudizhu_view(observer=0, landlord=2, hp=(3, 4, 4), hand_counts=(2, 0, 3)),
        # 选项 id 与引擎那两条常量同字面量（相等性由 tests/test_doudizhu.py 钉住）。
        skill_id="doudizhu:reward",
        options=("doudizhu:draw", "doudizhu:recover", "Pass"),
    )
    assert features.doudizhu_features(reward_query, draw) == {
        "g3_reward_draw": 1.0,
        "g3_reward_draw_gap": 1.0,
        "g3_reward_draw_hand": 2.0,
    }
    assert features.doudizhu_features(reward_query, recover) == {"g3_reward_recover": 1.0}


def test_hidden_slot_picks_merge_by_count_and_never_by_slot_index():
    """判据⑤：暗牌槽位**只按张数合并**——同一数量 / 同一可见张数拿到同一份特征。"""
    slots = tuple(
        Slot(ref=ZoneRef(zone=Zone.HAND, seat=1), card=None) for _ in range(4)
    )
    view = _doudizhu_view(observer=2, landlord=2)
    spec = SelectionSpec(zones=(Zone.HAND,), total=(1, 3))
    picks = [
        SelectCards(answers_seq=1, picks=(0,)),
        SelectCards(answers_seq=1, picks=(0, 1)),
        SelectCards(answers_seq=1, picks=(0, 1, 2)),
        SelectCards(answers_seq=1, picks=(2, 3)),
    ]
    query = SelectCardsQuery(
        seq=1,
        actor=2,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="选择暗牌。",
        legal_actions=tuple(picks),
        view=view,
        spec=spec,
        slots=slots,
    )

    two_a = features.doudizhu_features(query, picks[1])
    two_b = features.doudizhu_features(query, picks[3])
    three = features.doudizhu_features(query, picks[2])

    assert two_a == two_b == {"g3_pick_count": 2.0}, (
        "同一数量的暗牌组合必须是同一个动作类（槽位编号不进特征）"
    )
    assert three == {"g3_pick_count": 3.0}
    assert features.doudizhu_features(query, picks[0]) == {"g3_pick_count": 1.0}
    assert not [
        name for name in (*two_a, *three) if "slot" in name or "index" in name
    ]

    # 牌面**可见**的槽位保留差别：选了两张可见牌里有一张是【杀】⇒ 多一条 g3_pick_slash。
    visible_slots = (
        Slot(ref=ZoneRef(zone=Zone.DISCARD), card=_card(11, "slash")),
        Slot(ref=ZoneRef(zone=Zone.DISCARD), card=_card(12, "dodge")),
    )
    shown_query = query.model_copy(
        update={
            "slots": visible_slots,
            "legal_actions": (SelectCards(answers_seq=1, picks=(0,)), SelectCards(answers_seq=1, picks=(1,))),
        }
    )
    slash_pick, dodge_pick = shown_query.legal_actions
    assert features.doudizhu_features(shown_query, slash_pick) == {
        "g3_pick_count": 1.0,
        "g3_pick_shown": 1.0,
        "g3_pick_slash": 1.0,
    }
    assert features.doudizhu_features(shown_query, dodge_pick) == {
        "g3_pick_count": 1.0,
        "g3_pick_shown": 1.0,
    }


def test_the_kill_features_only_count_damage_cards():
    """验收 2026-12-19 P0：**非伤害牌不算斩杀**（顺手牵羊 / 铁索连环 / 乐不思蜀都不算）。

    旧写法对任何牌都调 ``_lethal_to`` ⇒ 它的伤害模型对非伤害牌也回 1 点 ⇒ 5,722 个斩杀标记里
    至少 3,568 个是误判。这里把"1 体力目标 + 照手牵羊 / 铁索 / 乐"与"同一把刀"放一起比。
    """
    snatch = _card(1, "snatch")
    slash = _card(2, "slash")
    chain = _card(3, "iron_chain")
    indulgence = _card(4, "indulgence")
    view = _doudizhu_view(observer=0, landlord=2, hand=(snatch, slash, chain), hp=(4, 4, 1))
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=(
            UseCard(answers_seq=1, card=snatch, targets=(2,)),
            UseCard(answers_seq=1, card=slash, targets=(2,)),
            UseCard(answers_seq=1, card=chain, targets=(2,)),
            UseCard(answers_seq=1, card=indulgence, targets=(2,)),
        ),
        view=view,
    )
    snatch_use, slash_use, chain_use, indulgence_use = query.legal_actions

    assert features.doudizhu_features(query, snatch_use).get("g2_lord_kill") is None
    assert features.doudizhu_features(query, chain_use).get("g2_lord_kill") is None
    assert features.doudizhu_features(query, indulgence_use).get("g2_lord_kill") is None
    assert features.doudizhu_features(query, slash_use)["g2_lord_kill"] == 1.0

    # 同一条闸门在地主侧：1 体力农民挨顺牵不算击杀，挨【杀】才算。
    peasant_snatch = _card(5, "snatch")
    peasant_slash = _card(6, "slash")
    lord_view = _doudizhu_view(
        observer=2, landlord=2, hand=(peasant_snatch, peasant_slash), hp=(1, 4, 4)
    )
    lord_query = PlayPhaseQuery(
        seq=1,
        actor=2,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=(
            UseCard(answers_seq=1, card=peasant_snatch, targets=(0,)),
            UseCard(answers_seq=1, card=peasant_slash, targets=(0,)),
        ),
        view=lord_view,
    )
    kill_snatch, kill_slash = lord_query.legal_actions
    snatch_features = features.doudizhu_features(lord_query, kill_snatch)
    assert "g1_target_kill_reward" not in snatch_features, "顺牵不是伤害牌 ⇒ 不算击杀"
    assert "g1_target_kill_ends" not in snatch_features
    slash_features = features.doudizhu_features(lord_query, kill_slash)
    # 另一名农民还活着 ⇒ 这一下是「击杀首名农民」（队友获奖励），不是「直接结束对局」。
    assert slash_features["g1_target_kill_reward"] == 1.0
    assert "g1_target_kill_ends" not in slash_features

    # 另一名农民（座位 1）已阵亡 ⇒ 击杀剩下的那个**直接结束对局**。
    solo_view = lord_view.model_copy(
        update={
            "players": (
                lord_view.players[0],
                lord_view.players[1].model_copy(update={"alive": False}),
                lord_view.players[2],
            )
        }
    )
    solo_query = lord_query.model_copy(update={"view": solo_view})
    ends = features.doudizhu_features(solo_query, kill_slash)
    assert ends["g1_target_kill_ends"] == 1.0
    assert "g1_target_kill_reward" not in ends


def test_the_farmer_order_feature_counts_from_the_landlord():
    """验收 2026-12-19 P1：行动顺序**从地主起算**（旧写法拿 `turn_seat` 当锚 ⇒ 恒为真）。"""
    slash = _card(1, "slash")
    # 地主 = 座位 0；它之后第一个农民是座位 1、第二个是座位 2。
    first = _doudizhu_view(observer=1, landlord=0, hand=(slash,), turn_seat=1)
    second = _doudizhu_view(observer=2, landlord=0, hand=(slash,), turn_seat=2)
    for view, expected in ((first, True), (second, False)):
        action = UseCard(answers_seq=1, card=slash, targets=(0,))
        query = PlayPhaseQuery(
            seq=1,
            actor=view.seat,
            timing=Timing.PHASE_PLAY_IDLE,
            prompt="出牌阶段。",
            legal_actions=(action,),
            view=view,
        )
        got = features.doudizhu_features(query, action)
        assert (got.get("g2_first_farmer") == 1.0) is expected, (view.seat, got)
        # 不取决于 `turn_seat`：**显式切到地主座位**（复核 2026-12-19：原来那个"更新值"与
        # 原值相同，等于没切），读数必须一样——它只认地主的座位。
        moved = query.model_copy(
            update={"view": view.model_copy(update={"turn_seat": 0})}
        )
        assert moved.view.turn_seat != view.turn_seat
        assert (features.doudizhu_features(moved, action).get("g2_first_farmer") == 1.0) is expected


def test_the_farmer_features_cover_rescue_and_ally_help():
    """农民侧新增的那几条：帮队友解除判定限制 / 手中有杀 / 先拆后杀 / 救援需求。"""
    slash = _card(1, "slash")
    spare = _card(2, "slash")
    denial = _card(3, "snatch")
    peach = _card(4, "peach")
    judge_card = _card(5, "indulgence")
    view = _doudizhu_view(
        observer=0, landlord=2, hand=(slash, spare, denial, peach), hp=(4, 3, 4)
    )
    judge_view = view.model_copy(
        update={
            "players": (
                view.players[0],
                view.players[1].model_copy(update={"judge": (judge_card,)}),
                view.players[2],
            )
        }
    )
    attacks = (
        UseCard(answers_seq=1, card=slash, targets=(2,)),
        UseCard(answers_seq=1, card=denial, targets=(2,)),
        UseCard(answers_seq=1, card=denial, targets=(1,)),
        UseCard(answers_seq=1, card=peach, targets=(0,)),
    )
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=attacks,
        view=judge_view,
    )
    slash_attack, denial_lord, denial_ally, peach_use = attacks

    attack = features.doudizhu_features(query, slash_attack)
    assert attack["g2_extra_slash"] == 1.0, "手中有杀：手里还有别的【杀】"
    assert attack["g2_self_hp"] == 4.0 and attack["g2_ally_hp"] == 3.0

    split = features.doudizhu_features(query, denial_lord)
    assert split["g2_denial_then_slash"] == 1.0, "先拆后杀：拆完手里还有【杀】可接"

    help_ally = features.doudizhu_features(query, denial_ally)
    assert help_ally["g2_ally_judge_help"] == 1.0, "拆顺打到有判定牌的队友 = 帮队友解除限制"
    assert "g2_ally_damage" not in help_ally and "g2_ally_other" not in help_ally

    rescue = features.doudizhu_features(query, peach_use)
    assert rescue["g2_save_need"] == 1.0, "花【桃】时队友已受伤（3/4）⇒ 救援需求 = 缺失体力"


def test_the_ally_target_feature_splits_damage_judge_help_and_other():
    """复核 2026-12-19：打到队友身上的**三类分开**（伤害 / 解判定 / 其他）。

    旧写法把"指向队友"与"帮队友解判定"一起给 ⇒ 对**有兵粮寸断的队友**出【杀】也会拿到
    "帮队友解除限制"的正分，边界权重能把 AI 换成砍队友。
    """
    slash = _card(1, "slash")
    snatch = _card(2, "snatch")
    borrow = _card(3, "ex_nihilo")  # 任意非伤害、非拆顺的牌（无中生有）
    judge_card = _card(4, "indulgence")
    view = _doudizhu_view(observer=0, landlord=2, hand=(slash, snatch), hp=(4, 3, 4))
    judge_view = view.model_copy(
        update={
            "players": (
                view.players[0],
                view.players[1].model_copy(update={"judge": (judge_card,)}),
                view.players[2],
            )
        }
    )
    actions = (
        UseCard(answers_seq=1, card=slash, targets=(1,)),  # 杀有判定牌的队友
        UseCard(answers_seq=1, card=snatch, targets=(1,)),  # 顺有判定牌的队友
        UseCard(answers_seq=1, card=snatch, targets=(0,)),  # 对自己用（其他）
        UseCard(answers_seq=1, card=borrow, targets=(1,)),  # 其他指向队友
    )
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=actions,
        view=judge_view,
    )
    kill_ally, snatch_ally, snatch_self, other_ally = actions

    hit = features.doudizhu_features(query, kill_ally)
    assert hit.get("g2_ally_damage") == 1.0, "杀队友 = 伤害队友"
    assert "g2_ally_judge_help" not in hit, "杀不是解判定 ⇒ 不许带「帮队友」的分"

    help_ = features.doudizhu_features(query, snatch_ally)
    assert help_["g2_ally_judge_help"] == 1.0
    assert "g2_ally_damage" not in help_

    assert "g2_ally_damage" not in features.doudizhu_features(query, snatch_self)
    assert "g2_ally_other" in features.doudizhu_features(query, other_ally)


def test_dead_teammate_stops_the_rescue_and_ally_features():
    """复核 2026-12-19：队友**阵亡后**不再算救援 / 队友体力；座次标记照旧保留。"""
    slash = _card(1, "slash")
    peach = _card(2, "peach")
    dead = _doudizhu_view(observer=0, landlord=2, hand=(slash, peach), hp=(4, 3, 4))
    dead_view = dead.model_copy(
        update={
            "players": (
                dead.players[0],
                dead.players[1].model_copy(update={"alive": False, "hp": -1}),
                dead.players[2],
            )
        }
    )
    actions = (
        UseCard(answers_seq=1, card=slash, targets=(2,)),
        UseCard(answers_seq=1, card=peach, targets=(0,)),
        UseCard(answers_seq=1, card=slash, targets=(1,)),
    )
    query = PlayPhaseQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=actions,
        view=dead_view,
    )
    attack_lord, peach_use, attack_dead_ally = actions

    lord = features.doudizhu_features(query, attack_lord)
    assert "g2_ally_hp" not in lord, "队友阵亡 ⇒ 不给队友体力（旧写法给 -1）"
    assert lord["g2_first_farmer"] == 1.0, "座次从地主起算，与存活无关（座位 1 仍是先手）"

    rescue = features.doudizhu_features(query, peach_use)
    assert "g2_save_need" not in rescue, "队友阵亡 ⇒ 不算救援需求"

    dead_hit = features.doudizhu_features(query, attack_dead_ally)
    assert "g2_ally_damage" not in dead_hit
    assert "g2_ally_judge_help" not in dead_hit


def test_a_group_attack_only_marks_the_end_game_when_every_farmer_is_killable():
    """复核 2026-12-19：群攻不许误标终局——**全部存活农民都在斩杀线内**才记 ``kill_ends``。"""
    arrow = _card(1, "arrow_barrage")
    one_hp = _doudizhu_view(observer=2, landlord=2, hand=(arrow,), hp=(1, 4, 4))
    action = UseCard(answers_seq=1, card=arrow, targets=(0, 1))
    query = PlayPhaseQuery(
        seq=1,
        actor=2,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=(action,),
        view=one_hp,
    )
    mixed = features.doudizhu_features(query, action)
    assert mixed.get("g1_target_kill_reward") == 1.0, "1 血 / 4 血：只记首杀奖励风险"
    assert "g1_target_kill_ends" not in mixed, "还有一名农民没到斩杀线 ⇒ 不是终局"

    both = one_hp.model_copy(
        update={
            "players": (
                one_hp.players[0].model_copy(update={"hp": 1}),
                one_hp.players[1].model_copy(update={"hp": 1}),
                one_hp.players[2],
            )
        }
    )
    both_query = query.model_copy(update={"view": both})
    ends = features.doudizhu_features(both_query, action)
    assert ends.get("g1_target_kill_ends") == 2.0
    assert "g1_target_kill_reward" not in ends

    # 只剩一名 1 血农民 ⇒ 它一个人就到终局。
    solo = one_hp.model_copy(
        update={
            "players": (
                one_hp.players[0],
                one_hp.players[1].model_copy(update={"alive": False}),
                one_hp.players[2],
            )
        }
    )
    solo_query = query.model_copy(update={"view": solo})
    solo_ends = features.doudizhu_features(solo_query, action)
    assert solo_ends.get("g1_target_kill_ends") == 1.0
    assert "g1_target_kill_reward" not in solo_ends


def test_the_correction_box_bounds_both_blocks_and_their_sum():
    """验收 2026-12-19：盒子**单块与合成都要守**（共用 +8 与身份 +8 不许合成 +16）。"""
    shared = weights.correction_key("shared", "g1_slash")
    lord = weights.correction_key("lord", "g1_slash")
    farmer = weights.correction_key("farmer", "g1_slash")

    assert weights.CORRECTION_BOX == 8000
    # 单块越界
    with pytest.raises(ValueError):
        weights.CorrectionTable(name="bad", rows=((shared, 8001),))
    with pytest.raises(ValueError):
        weights.CorrectionTable(name="bad", rows=((lord, -8001),))
    # 单块都在盒内、**合成**越界
    with pytest.raises(ValueError):
        weights.CorrectionTable(name="bad", rows=((shared, 5000), (lord, 5000)))
    with pytest.raises(ValueError):
        weights.CorrectionTable(name="bad", rows=((shared, -4000), (farmer, -4001)))
    # 单块 + 合成都在盒内 ⇒ 收
    table = weights.CorrectionTable(
        name="ok",
        rows=((shared, 3000), (lord, 5000), (farmer, -8000)),
    )
    assert table.values() == (3000, 5000, -8000)
    # `fit` 走同一个构造器 ⇒ 追加一行越界同样炸。
    grown = weights.CorrectionTable(name="ok", rows=((shared, 3000),)).fit(lord, 5000)
    assert grown.values() == (3000, 5000)
    with pytest.raises(ValueError):
        grown.fit(farmer, -9000)


def test_the_pick_defense_feature_counts_the_was_hand_after_the_picks():
    """验收 2026-12-19：防御特征要算**弃牌之后**的手牌（选牌步按可见牌面减掉选中的那些）。"""
    dodge = _card(11, "dodge")
    peach = _card(12, "peach")
    slash = _card(13, "slash")
    slots = (
        Slot(ref=ZoneRef(zone=Zone.HAND, seat=0), card=dodge),
        Slot(ref=ZoneRef(zone=Zone.HAND, seat=0), card=slash),
        Slot(ref=ZoneRef(zone=Zone.HAND, seat=0), card=peach),
    )
    view = _doudizhu_view(observer=0, landlord=2, hand=(dodge, peach, slash))
    picks = (
        SelectCards(answers_seq=1, picks=(0, 1)),
        SelectCards(answers_seq=1, picks=(1,)),
    )
    query = SelectCardsQuery(
        seq=1,
        actor=0,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="选择要弃的手牌。",
        legal_actions=picks,
        view=view,
        spec=SelectionSpec(zones=(Zone.HAND,), total=(1, 2)),
        slots=slots,
    )
    drop_dodge_and_slash, drop_slash = picks
    both = features.doudizhu_features(query, drop_dodge_and_slash)
    one = features.doudizhu_features(query, drop_slash)
    assert both["g3_pick_count"] == 2.0 and both["g3_pick_shown"] == 2.0
    assert both["g3_pick_defense_left"] == 1.0, "弃掉【闪】+【杀】之后只剩【桃】"
    assert both["g3_pick_slash"] == 1.0, "弃掉的那两张里有一张是【杀】"
    assert one["g3_pick_count"] == 1.0 and one["g3_pick_shown"] == 1.0
    assert one["g3_pick_defense_left"] == 2.0, "只弃【杀】⇒【闪】【桃】都还在"
    assert one["g3_pick_slash"] == 1.0, "弃掉的那一张是【杀】"


# ---------------------------------------------------------------------------
# ai-v18-pilot2 票 01（S1）：g4 出牌动作语义 / g5 无懈 / g6 出闪成本
# ---------------------------------------------------------------------------

_G4_KEYS = frozenset(
    {
        "g4_end_play",
        "g4_draw_trick",
        "g4_equip_replace",
        "g4_self_becomes_chained",
        "g4_self_becomes_unchained",
        "g4_normal_slash",
        "g4_elemental_slash",
    }
)
_G5_KEYS = frozenset(
    {
        "g5_nullify_saves_self_last",
        "g5_nullify_protects_ally_last",
        "g5_nullify_blocks_enemy_gain_last",
    }
)
_G6_KEYS = frozenset(
    {
        "g6_dodge_pass",
        "g6_dodge_true_card",
        "g6_dodge_true_last",
        "g6_dodge_equip_substitute",
        "g6_dodge_convert_substitute",
        "g6_dodge_pass_low_hp",
    }
)


def _play_query(actions, view):
    return PlayPhaseQuery(
        seq=1,
        actor=view.seat,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="出牌阶段。",
        legal_actions=tuple(actions),
        view=view,
    )


def _respond_query(action, view, *, target=0):
    return RespondQuery(
        seq=1,
        actor=view.seat,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="无懈可击？",
        legal_actions=(action,),
        view=view,
        cause=WindowCause.NULLIFY,
        target=target,
    )


def _dodge_query(action, view):
    return DodgeQuery(
        seq=1,
        actor=view.seat,
        timing=Timing.PHASE_PLAY_IDLE,
        prompt="是否使用【闪】？",
        legal_actions=(action,),
        view=view,
    )


def _g4(action, query):
    return dict(features.doudizhu_features(query, action, groups=("g4",)))


def test_g4_play_stays_in_play_phase_and_reads_the_raw_targets():
    """S1 §3.1：g4 只在 PLAY_PHASE；铁索读**原始 targets**（含自己）；普通杀仅农民侧；
    删除 ``g4_iron_chain_self_target``；不给技能加「发动就赚」的常量。"""
    chain = _card(20, "iron_chain")
    slash = _card(21, "slash")
    fire_slash = _card(22, "fire_slash")
    thunder_slash = _card(23, "thunder_slash")
    ex_nihilo = _card(24, "ex_nihilo")
    armor = CardRef(card_id=30, type="armor_x", name="旧防具", slot=SlotKind.ARMOR)
    new_armor = CardRef(card_id=31, type="armor_x", name="新防具", slot=SlotKind.ARMOR)
    weapon = CardRef(card_id=32, type="weapon_x", name="武器", slot=SlotKind.WEAPON)

    # 农民视角：铁索可以点到自己（seat 0）。
    farmer = _doudizhu_view(
        observer=0,
        landlord=2,
        hand=(chain, slash, fire_slash, thunder_slash, ex_nihilo, new_armor, weapon),
        equip=(armor,),
    )
    to_self_and_ally = UseCard(answers_seq=1, card=chain, targets=(0, 1))
    to_others = UseCard(answers_seq=1, card=chain, targets=(1, 2))
    play = _play_query([to_self_and_ally, to_others], farmer)

    assert _g4(to_self_and_ally, play) == {"g4_self_becomes_chained": 1.0}
    assert _g4(to_others, play) == {}
    assert _g4(UseCard(answers_seq=1, card=slash, targets=(2,)), play) == {
        "g4_normal_slash": 1.0
    }
    assert _g4(UseCard(answers_seq=1, card=fire_slash, targets=(2,)), play) == {
        "g4_elemental_slash": 1.0
    }
    assert _g4(UseCard(answers_seq=1, card=thunder_slash, targets=(2,)), play) == {
        "g4_elemental_slash": 1.0
    }
    assert _g4(UseCard(answers_seq=1, card=ex_nihilo, targets=()), play) == {
        "g4_draw_trick": 1.0
    }
    assert _g4(UseCard(answers_seq=1, card=new_armor, targets=()), play) == {
        "g4_equip_replace": 1.0
    }
    # 不同槽位不是替换；空装备区也不是替换。
    assert _g4(UseCard(answers_seq=1, card=weapon, targets=()), play) == {}
    empty = _doudizhu_view(observer=0, landlord=2, hand=(new_armor,))
    empty_equip_action = UseCard(answers_seq=1, card=new_armor, targets=())
    assert _g4(empty_equip_action, _play_query([empty_equip_action], empty)) == {}
    assert _g4(EndPhase(answers_seq=1), play) == {"g4_end_play": 1.0}
    # 技能发动不产出任何 g4 常量。
    skill = ActivateSkill(answers_seq=1, skill_id="hero.caocao.jianxiong")
    assert _g4(skill, play) == {}

    # 已横置 ⇒ 重置（与 becomes_chained 互斥）。
    chained_view = _doudizhu_view(
        observer=0, landlord=2, hand=(chain,), chained=(True, False, False)
    )
    chained_play = _play_query([to_self_and_ally], chained_view)
    assert _g4(to_self_and_ally, chained_play) == {"g4_self_becomes_unchained": 1.0}

    # 地主侧：普通杀**不产出** g4_normal_slash，属性杀保留。
    lord = _doudizhu_view(observer=2, landlord=2, hand=(slash, fire_slash))
    lord_play = _play_query([UseCard(answers_seq=1, card=slash, targets=(0,))], lord)
    assert _g4(UseCard(answers_seq=1, card=slash, targets=(0,)), lord_play) == {}
    assert _g4(UseCard(answers_seq=1, card=fire_slash, targets=(0,)), lord_play) == {
        "g4_elemental_slash": 1.0
    }

    # 非 PLAY_PHASE：一条 g4 都不产出（EndPhase / 锦囊 / 杀 / 技能全查）。
    non_play = _respond_query(
        UseCard(answers_seq=1, card=ex_nihilo, targets=()), farmer, target=0
    )
    for action in (
        EndPhase(answers_seq=1),
        UseCard(answers_seq=1, card=ex_nihilo, targets=()),
        UseCard(answers_seq=1, card=slash, targets=(2,)),
        UseCard(answers_seq=1, card=new_armor, targets=()),
        to_self_and_ally,
        skill,
    ):
        assert _g4(action, non_play) == {}, f"{action.kind} 在 RESPOND 里产出了 g4"

    # 关掉 g4 组时一条都不产出；`g4_iron_chain_self_target` 不存在。
    all_keys = set()
    for action in (to_self_and_ally, to_others, skill, EndPhase(answers_seq=1)):
        all_keys |= set(_g4(action, play))
    assert all_keys <= _G4_KEYS
    assert "g4_iron_chain_self_target" not in all_keys
    assert features.doudizhu_features(play, to_self_and_ally, groups=("g1", "g2", "g3")).get(
        "g4_self_becomes_chained"
    ) is None


def test_g5_nullify_only_when_declares_and_spends_the_last_hand_nullify():
    """S1 §3.1：g5 只认 NULLIFY + ``_nullify_declares is True`` + 最后一张手中无懈；
    三个关系互斥；Pass / 来源不明 / 嵌套 / 顶牌未知 / 原策略不宣 ⇒ 全 0。"""
    nullify = _card(40, "nullify")
    spare_nullify = _card(41, "nullify")
    duel = _card(42, "duel")
    ex_nihilo = _card(43, "ex_nihilo")
    dodge = _card(44, "dodge")
    barbarian = _card(45, "barbarian_invasion")

    def solve(action, target, processing, hand=(nullify,), observer=0):
        view = _doudizhu_view(observer=observer, landlord=2, hand=hand, processing=processing)
        query = _respond_query(action, view, target=target)
        return dict(features.doudizhu_features(query, action, groups=("g5",)))

    use_nullify = UseCard(answers_seq=1, card=nullify, targets=())
    # 自己受害 ⇒ 救自己；队友受害 ⇒ 保队友；敌方拿利 ⇒ 拦敌方收益（三个关系互斥）。
    assert solve(use_nullify, 0, (duel,)) == {"g5_nullify_saves_self_last": 1.0}
    assert solve(use_nullify, 1, (duel,)) == {"g5_nullify_protects_ally_last": 1.0}
    assert solve(use_nullify, 2, (ex_nihilo,)) == {"g5_nullify_blocks_enemy_gain_last": 1.0}

    # Pass 一律 0；手里还有第二张无懈（不是最后一张）⇒ 0。
    view = _doudizhu_view(observer=0, landlord=2, hand=(nullify,), processing=(duel,))
    pass_query = _respond_query(Pass(answers_seq=1), view, target=0)
    assert dict(features.doudizhu_features(pass_query, Pass(answers_seq=1), groups=("g5",))) == {}
    assert solve(use_nullify, 0, (duel,), hand=(nullify, spare_nullify)) == {}

    # 三个防误判例：嵌套无懈 / 处理区顶是闪 / 敌方受南蛮（原策略不宣）。
    nested = _card(46, "nullify")
    assert solve(use_nullify, 0, (duel, nested)) == {}
    assert solve(use_nullify, 0, (dodge,)) == {}
    assert solve(use_nullify, 2, (barbarian,)) == {}
    # 原策略不宣的另一种：敌方玩家自己受害（helpful 也不是给敌方的）。
    assert solve(use_nullify, 2, (duel,)) == {}

    # 支付来源不明：交付的不是手里的实体牌 / 技能提供者 ⇒ 不猜。
    assert solve(use_nullify, 0, (duel,), hand=(spare_nullify,)) == {}
    provider = ActivateSkill(answers_seq=1, skill_id="hero.yu_ji.guhuo")
    assert solve(provider, 0, (duel,)) == {}

    # 只产出三条关系键（没有旧设想的非 ``_last`` 键 / 常量键）。
    for action, target, processing in (
        (use_nullify, 0, (duel,)),
        (use_nullify, 1, (duel,)),
        (use_nullify, 2, (ex_nihilo,)),
    ):
        keys = set(solve(action, target, processing))
        assert keys <= _G5_KEYS and len(keys) == 1


def test_g6_dodge_cost_has_three_mutually_exclusive_channels_and_real_last():
    """S1 §3.1：g6 六键；放弃 / 真闪 / 装备替代 / 可解释的转化四类；三渠道互斥；
    ``true_last`` 确认消耗自己的手牌；不得把弃牌当出闪；不虚构伤害量。"""
    dodge_one = _card(50, "dodge")
    dodge_two = _card(51, "dodge")
    slash = _card(52, "slash")

    def solve(action, hand=(dodge_one,), hp=(4, 4, 4), **extra):
        view = _doudizhu_view(
            observer=0, landlord=2, hand=hand, hp=hp, **extra
        )
        query = _dodge_query(action, view)
        return dict(features.doudizhu_features(query, action, groups=("g6",)))

    use_one = UseCard(answers_seq=1, card=dodge_one, targets=())
    # 两张真闪 ⇒ 用掉一张不是最后一张；只有一张 ⇒ true + true_last。
    assert solve(use_one, hand=(dodge_one, dodge_two)) == {"g6_dodge_true_card": 1.0}
    assert solve(use_one) == {
        "g6_dodge_true_card": 1.0,
        "g6_dodge_true_last": 1.0,
    }
    # 真闪必须在**自己的手牌**里：手牌等价区里的真闪不确定是否耗手牌 ⇒ 不记 last。
    assert solve(use_one, hand=(), hero_zone_cards=(dodge_one,)) == {
        "g6_dodge_true_card": 1.0
    }
    # 放弃 / 低体力且放弃（体力 2 不出 low_hp）。
    assert solve(Pass(answers_seq=1)) == {"g6_dodge_pass": 1.0}
    assert solve(Pass(answers_seq=1), hp=(1, 4, 4)) == {
        "g6_dodge_pass": 1.0,
        "g6_dodge_pass_low_hp": 1.0,
    }
    # 装备 / 防具替代：八卦阵 / 八阵（含界卧龙移动版）。
    for skill_id in (
        "equip.eight_diagrams",
        "hero.wolong_zhugeliang.bazhen",
        "hero.jie_wolong_zhugeliang_mobile.bazhen",
    ):
        action = ActivateSkill(answers_seq=1, skill_id=skill_id)
        assert solve(action) == {"g6_dodge_equip_substitute": 1.0}
    # 转化 / 提供者代偿：支付来源（picks 指向的牌）在自家可见面里才记；判不明 ⇒ 0。
    convert = ActivateSkill(
        answers_seq=1, skill_id="hero.any.convert", picks=(dodge_one.card_id,)
    )
    assert solve(convert) == {"g6_dodge_convert_substitute": 1.0}
    assert solve(
        ActivateSkill(answers_seq=1, skill_id="hero.any.convert", picks=(999,))
    ) == {}
    assert solve(ActivateSkill(answers_seq=1, skill_id="hero.any.convert")) == {}
    # 虚拟【闪】：来源能解释 ⇒ 转化；来源不明 / 纯虚拟 ⇒ 不记。
    virtual = CardRef(
        card_id=-1,
        type="dodge",
        name="闪",
        virtual_sources=(dodge_one.card_id,),
    )
    assert solve(UseCard(answers_seq=1, card=virtual, targets=())) == {
        "g6_dodge_convert_substitute": 1.0
    }
    opaque = CardRef(card_id=-2, type="dodge", name="闪", virtual_sources=(999,))
    assert solve(UseCard(answers_seq=1, card=opaque, targets=())) == {}
    pure_virtual = CardRef(card_id=-3, type="dodge", name="闪")
    assert solve(UseCard(answers_seq=1, card=pure_virtual, targets=())) == {}

    # 不可把弃牌 / 别的牌当出闪。
    from sgs.state import DiscardCards

    assert solve(DiscardCards(answers_seq=1, cards=(dodge_one,))) == {}
    assert solve(UseCard(answers_seq=1, card=slash, targets=())) == {}

    # 三渠道互斥：任一候选至多一个渠道键为 1，true_last 只随 true_card 出现。
    channels = (
        "g6_dodge_true_card",
        "g6_dodge_equip_substitute",
        "g6_dodge_convert_substitute",
    )
    for action in (
        use_one,
        ActivateSkill(answers_seq=1, skill_id="equip.eight_diagrams"),
        convert,
        Pass(answers_seq=1),
        UseCard(answers_seq=1, card=virtual, targets=()),
    ):
        found = solve(action)
        assert set(found) <= _G6_KEYS
        assert sum(1 for name in channels if name in found) <= 1
        if "g6_dodge_true_last" in found:
            assert "g6_dodge_true_card" in found

    # 非 DODGE 询问：一条 g6 都不产出。
    view = _doudizhu_view(observer=0, landlord=2, hand=(dodge_one,))
    play = _play_query([EndPhase(answers_seq=1)], view)
    assert dict(features.doudizhu_features(play, EndPhase(answers_seq=1), groups=("g6",))) == {}
    # 默认（六组全开）时新的三组确实产出（不是只登记了名字）。
    all_on = dict(features.doudizhu_features(_dodge_query(use_one, view), use_one))
    assert {"g6_dodge_true_card", "g6_dodge_true_last"} <= set(all_on)
    assert not [name for name in all_on if name.startswith(("g4_", "g5_"))]


def test_the_new_dodge_and_nullify_literals_match_the_skill_catalog():
    """g5 / g6 的字面量（无懈 / 闪 / 八卦阵 / 八阵 id）与技能目录 / 牌目录同一份。"""
    from sgs.skills import CATALOG
    from sgs.skills import heroes as skill_heroes

    card_type_ids = {card.id for card in PACK.card_types}
    assert features._NULLIFY_TYPE == "nullify" and "nullify" in card_type_ids
    assert features._DODGE_TYPE == "dodge" and "dodge" in card_type_ids
    assert features._DRAW_TRICK_TYPES == frozenset({"ex_nihilo"})
    assert "ex_nihilo" in card_type_ids
    assert features._ELEMENTAL_SLASH_TYPES == frozenset({"fire_slash", "thunder_slash"})
    assert {"fire_slash", "thunder_slash"} <= card_type_ids
    assert features._ARMOR_DODGE_SKILLS == frozenset(
        {
            "equip.eight_diagrams",
            skill_heroes.BAZHEN,
            skill_heroes.JIE_WOLONG_MOBILE_BAZHEN,
        }
    )
    assert {"equip.eight_diagrams", skill_heroes.BAZHEN, skill_heroes.JIE_WOLONG_MOBILE_BAZHEN} <= set(CATALOG)


def test_g5_relations_are_relative_to_the_observer_not_identity_labels():
    """P1-1：无懈的三个关系按**观察者**算（复现真实反例 `69567590419935984/291` 的形状）。

    斗地主的 ``Identity.ENEMY`` / ``Identity.ALLY`` 是**绝对阵营**（地主 / 农民）；地主看
    农民是「敌方」。旧写法把 ``ALLY`` 当队友，地主用无懈时错产
    ``g5_nullify_protects_ally_last``（400 副里实测 53 次）。
    """
    nullify = _card(60, "nullify")
    ex_nihilo = _card(61, "ex_nihilo")
    duel = _card(62, "duel")

    def solve(observer: int, target: int, processing: tuple[CardRef, ...]):
        view = _doudizhu_view(
            observer=observer, landlord=2, hand=(nullify,), processing=processing
        )
        action = UseCard(answers_seq=1, card=nullify, targets=())
        query = _respond_query(action, view, target=target)
        return dict(features.doudizhu_features(query, action, groups=("g5",)))

    # 真实反例的形状：座位 2 是地主，农民（0 / 1）拿利 ⇒ 地主宣 = 拦敌方收益。
    for farmer in (0, 1):
        assert solve(2, farmer, (ex_nihilo,)) == {
            "g5_nullify_blocks_enemy_gain_last": 1.0
        }, "地主不得把农民当队友（P1-1）"
    # 农民看地主拿利 ⇒ 也是拦敌方收益。
    assert solve(0, 2, (ex_nihilo,)) == {"g5_nullify_blocks_enemy_gain_last": 1.0}
    # 农民看活着的队友受害 ⇒ 保护队友。
    assert solve(0, 1, (duel,)) == {"g5_nullify_protects_ally_last": 1.0}
    # 自己受害 ⇒ 救自己（两种身份都如此；与关系表无关）。
    assert solve(0, 0, (duel,)) == {"g5_nullify_saves_self_last": 1.0}
    assert solve(2, 2, (duel,)) == {"g5_nullify_saves_self_last": 1.0}
    # 地主看农民受害（对地主是敌对方受害）⇒ 原策略不宣 ⇒ 全 0。
    assert solve(2, 0, (duel,)) == {}


def test_g6_uses_the_visible_deck_top_dodge_but_never_as_a_hand_card():
    """P1-2：锋·司马懿二级【鹰视】的牌堆顶真闪是合法候选，但与手牌真闪成本不同。

    一级：牌堆顶**可见**但不可当手牌用（合法候选里没有它）；二级：牌堆顶进候选 ⇒
    ``g6_dodge_true_card``（**不是** ``true_last``）；同时手里还有一张真闪 ⇒ 手牌那张才是
    ``true_last``。候选走引擎的 ``legal_actions_for``，不是手拼的。
    """
    from sgs.data import PveConfig, PveVictory, PveVictoryKind
    from sgs.skills.hero_feng_simayi import YINGSHI
    from support import SeatSpec, build_state, cards_of_type, deck_excluding

    dodges = cards_of_type(PACK, "dodge")
    hand_dodge, top_dodge = dodges[0], dodges[1]
    config = RuleConfig(
        mode=Mode.PVE,
        player_count=3,
        pve=PveConfig(
            variant="doudizhu",
            identities=(Identity.ALLY, Identity.ALLY, Identity.ENEMY),
            principal=0,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )
    rest = list(deck_excluding(PACK, hand_dodge, top_dodge))
    state = build_state(
        pack=PACK,
        seats=[
            SeatSpec(hero="feng_simayi", hand=(hand_dodge,), identity=Identity.ALLY, identity_visible=True),
            SeatSpec(identity=Identity.ALLY, identity_visible=True),
            SeatSpec(identity=Identity.ENEMY, identity_visible=True),
        ],
        deck=(top_dodge, *rest),
        turn_seat=0,
        rule_config=config,
    )
    view = project(state, 0)
    assert tuple(card.card_id for card in view.deck_top) == (top_dodge,), "一级：鹰视看得见顶牌"

    def dodge_query():
        actions = legal_actions_for(state, 0, QueryKind.DODGE, answers_seq=7)
        return DodgeQuery(
            seq=7,
            actor=0,
            timing=Timing.PHASE_PLAY_IDLE,
            prompt="是否使用【闪】？",
            legal_actions=actions,
            view=project(state, 0),
        )

    level_one = dodge_query()
    assert not any(
        isinstance(action, UseCard) and action.card.card_id == top_dodge
        for action in level_one.legal_actions
    ), "一级【鹰视】只可见、不可用 ⇒ 顶牌不在合法候选里"

    state.player(0).skill_levels[YINGSHI] = 2
    query = dodge_query()
    by_card = {
        action.card.card_id: action
        for action in query.legal_actions
        if isinstance(action, UseCard)
    }
    assert top_dodge in by_card and hand_dodge in by_card, "二级：手牌与顶牌都是合法候选"

    def g6(action, query):
        return dict(features.doudizhu_features(query, action, groups=("g6",)))

    assert g6(by_card[hand_dodge], query) == {
        "g6_dodge_true_card": 1.0,
        "g6_dodge_true_last": 1.0,
    }
    assert g6(by_card[top_dodge], query) == {"g6_dodge_true_card": 1.0}, (
        "顶牌真闪 = 真闪，但不是手牌 ⇒ 不得 true_last（P1-2）"
    )
    passes = [a for a in query.legal_actions if a.kind == "Pass"]
    assert g6(passes[0], query) == {"g6_dodge_pass": 1.0}

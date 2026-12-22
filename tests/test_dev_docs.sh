#!/usr/bin/env bash
# 校验项目开发文档齐全且包含关键设计要点。
set -euo pipefail
cd "$(dirname "$0")/.."

DIR="开发文档"
DOC_DIR="$DIR"   # 票 11 合成反例的注入点：可临时指向副本目录
fail=0

# 合成反例探针纪律（票 05）：探针目录只在 $TMPDIR；跑完证明没动过仓库树。
# shellcheck source=tests/support/probe.sh
source tests/support/probe.sh

check() { # $1=文件 $2=字面串 $3=描述 $4=absent 时断言「不得出现」，缺省断言「必须出现」
  local hit=0
  if grep -qF "$2" "$DOC_DIR/$1"; then hit=1; fi
  if [ "${4:-present}" = absent ]; then
    if [ "$hit" -eq 1 ]; then
      echo "FAIL: $1 仍含『$3』（$2）"
      fail=1
      return
    fi
    echo "PASS: $1 已不含『$3』"
    return
  fi
  if [ "$hit" -eq 0 ]; then
    echo "FAIL: $1 缺少『$3』（未找到：$2）"
    fail=1
    return
  fi
  echo "PASS: $1 含『$3』"
}

# 文件齐全
for f in README.md 01-总体设计.md 02-规则引擎设计.md 03-数据模型与技能描述.md \
         04-AI与交互设计.md 05-测试与验证策略.md 06-里程碑与风险.md; do
  if [ -f "$DIR/$f" ]; then
    echo "PASS: 存在 $DIR/$f"
  else
    echo "FAIL: 缺少 $DIR/$f"
    fail=1
  fi
done

# 每份文档应有实质内容（>= 30 行）
for f in "$DIR"/*.md; do
  n=$(wc -l < "$f")
  if [ "$n" -ge 30 ]; then
    echo "PASS: $f 有实质内容（$n 行）"
  else
    echo "FAIL: $f 内容过少（$n 行）"
    fail=1
  fi
done

# 关键设计要点
check "README.md" "文档清单与阅读顺序" "索引结构"
check "01-总体设计.md" "总体架构" "分层架构"
check "01-总体设计.md" "技术选型" "技术选型"
check "01-总体设计.md" "MVP 范围" "范围界定"
check "02-规则引擎设计.md" "时机系统" "时机系统"
check "02-规则引擎设计.md" "事件与结算栈" "结算栈"
check "02-规则引擎设计.md" "询问 / 响应模型" "询问响应"
check "02-规则引擎设计.md" "确定性" "确定性要求"
check "03-数据模型与技能描述.md" "技能描述模型" "技能四元组"
check "03-数据模型与技能描述.md" "效果原语" "效果原语"
check "03-数据模型与技能描述.md" "数据校验规则" "数据校验"
check "04-AI与交互设计.md" "信息可见性" "隐藏信息"
check "04-AI与交互设计.md" "AI 分层设计" "AI 分层"
check "04-AI与交互设计.md" "观战与回放" "回放"
check "05-测试与验证策略.md" "Golden Replay" "回放测试"
check "05-测试与验证策略.md" "不变量测试" "不变量"
check "05-测试与验证策略.md" "门禁与交付标准" "交付门禁"
check "06-里程碑与风险.md" "里程碑规划" "里程碑"
check "06-里程碑与风险.md" "风险清单与对策" "风险"
check "06-里程碑与风险.md" "决策记录（ADR）" "决策记录"
check "06-里程碑与风险.md" "ADR-001" "存疑点登记"

# damage-fx-natures 票 05 收口：三属性伤害演出的两条形状裁定（排播共享 / 整屏闪通道）。
# 变化时 §4 的常设规矩要求同步规则文档 / 配置项 / 测试；这里只钉"裁定行与变更块还在"，
# 落地位置与断言由 test_writeback_landing 核 §5 账本行。
check "06-里程碑与风险.md" '| ADR-020 | 三属性伤害演出的形状' "ADR-020 三属性伤害演出的形状"
check "06-里程碑与风险.md" '| ADR-021 | 整屏闪的实现通道' "ADR-021 整屏闪的实现通道"
check "06-里程碑与风险.md" '> **ADR-020 变更说明（依据' "ADR-020 变更说明块（替换『只有无属性』旧口径）"
check "06-里程碑与风险.md" '> **ADR-021 变更说明（依据' "ADR-021 变更说明块（着色子层不是 filter）"

# chain-death-voices 票 04 收口：铁索 / 阵亡无时停、卡牌语音的派生通道、覆盖层按家族独立。
# 与上一段同姿态：只钉"裁定行与变更块还在"，落地位置与断言由 test_writeback_landing 核 §5 账本行。
check "06-里程碑与风险.md" '| ADR-022 | 铁索 / 阵亡演出的回放时序' "ADR-022 铁索 / 阵亡演出的回放时序"
check "06-里程碑与风险.md" '| ADR-023 | 卡牌语音的事实来源与素材口径' "ADR-023 卡牌语音的事实来源与素材口径"
check "06-里程碑与风险.md" '| ADR-024 | 演出覆盖层的组织方式' "ADR-024 演出覆盖层的组织方式"
check "06-里程碑与风险.md" '> **ADR-022 变更说明（依据' "ADR-022 变更说明块（无时停，素材包 hold 建议不采纳）"
check "06-里程碑与风险.md" '> **ADR-023 变更说明（依据' "ADR-023 变更说明块（派生通道 + 素材白名单）"
check "06-里程碑与风险.md" '> **ADR-024 变更说明（依据' "ADR-024 变更说明块（每家族一张覆盖层）"
check "06-里程碑与风险.md" '### 5.7 铁索 / 阵亡 / 卡牌语音' "§5.7 账本小节（三条裁定各一行）"

# vital-fx 票 05 收口：体力演出与伤害演出的三条分界（独立排播层 / 时停按家族 / 两条事件源）。
# 与上面两段同姿态：只钉"裁定行、变更块、§5.8 账本小节还在"，落地位置与断言由
# test_writeback_landing 核 §5 账本行。编号按落地顺序续编——`vital-fx` / `m7-script-mode`
# 两份计划里写的 ADR-022 已顺延（见 ADR-022 变更说明），本 effort 落的是 **ADR-025**。
check "06-里程碑与风险.md" '| ADR-025 | 体力演出与伤害演出的分界' "ADR-025 体力演出与伤害演出的分界"
check "06-里程碑与风险.md" '> **ADR-025 变更说明（依据' "ADR-025 变更说明块（独立排播层 / 时停按家族 / 两条事件源）"
check "06-里程碑与风险.md" '### 5.8 体力演出：独立排播层 / 时停按家族 / 两条事件源' "§5.8 账本小节（三条裁定各一行）"
# 三条分界各自的关键字面（删掉半句、把 hold 改回伤害家族都判红）。
check "06-里程碑与风险.md" '`HP_LOSS` 永不冻、`HEAL` 3+ 档冻' "ADR-025 裁定：时停按家族判"
check "06-里程碑与风险.md" '失去体力读引擎只增缓冲 `life_loss_events`' "ADR-025 裁定：失去体力读缓冲"
check "06-里程碑与风险.md" 'registerPlaybackHold("vital", …)' "ADR-025 变更块：hold 走同一个登记表"

# chain-death-voices 两轴评审的 RECORD 项（只写裁定、不改行为）：胶水重复是 spec §不做 的直接
# 后果（已知债务）、card_events_after 照 damage_events_after 逐字加、两种排播入参由票 01/02
# 各自点名、isUnlocked 是实机配方的唯一手势读数、gender 以裸字符串过线。钉在 ADR 变更块里。
check "06-里程碑与风险.md" '提取共享 helper 记为**已知债务**' "ADR-022 变更块记下胶水重复是已知债务"
check "06-里程碑与风险.md" '`fireDeathEventsThrough(seq)` 收 seq' "ADR-022 变更块记下两种排播入参"
check "06-里程碑与风险.md" '`card_events_after` 与 `damage_events_after` 同形' "ADR-023 变更块记下同形是照写"
check "06-里程碑与风险.md" '`SgsCardVoice.isUnlocked()` 不是推测性 API' "ADR-023 变更块记下 isUnlocked 的读取方"
check "06-里程碑与风险.md" '`gender` 以裸字符串过线' "ADR-023 变更块记下跨线 JSON 只传字符串"

# 票 02（M0 收尾）回写《开发文档/02-规则引擎设计.md》§3 的时机系统：D-1…D-9。
# 依据：.scratch/m1-engine-skeleton/research/01-timing-enum-alignment.md §5.2；
# 权威表 = src/sgs/timing/enum.py 的 83 节点。
DOC02="02-规则引擎设计.md"
check "$DOC02" '| 合计 | **时机节点** | **83** |' "D-8 权威表恰 83 节点"
check "$DOC02" '`L6`–`L17`' "D-2 其它事件层 L6–L17"
check "$DOC02" '`GAME_HERO_REVEALED`' "D-7/D-8 游戏开始前亮出武将牌后"
check "$DOC02" '`GAME_INITIAL_HAND_DEALING`' "D-7/D-8 游戏开始前分发起始手牌时"
check "$DOC02" '`GAME_START`' "D-7/D-8 游戏开始时"
check "$DOC02" '`PHASE_PLAY_IDLE`' "D-7/D-8 出牌阶段空闲时间点枚举位"
check "$DOC02" "每一个空闲时间点都是一个独立时机" "D-7 空闲时间点独立时机语义"
check "$DOC02" '`TURN_AFTER_END`' "D-8 回合结束后标识符"

check "$DOC02" "### 3.0 使用前校验" "D-5 使用前校验小节"
check "$DOC02" "没有官方时机名" "D-5 使用前校验不是时机"
check "$DOC02" '`check_forbidden`' "D-5 禁止使用牌效果检测函数"
check "$DOC02" '`check_count`' "D-5 使用次数检测函数"
check "$DOC02" '`check_targets`' "D-5 额定目标合法性检测函数"
check "$DOC02" '`USE_CHECK_FORBIDDEN`' "D-5 研究 L3.1 标签"
check "$DOC02" '`USE_CHECK_COUNT`' "D-5 研究 L3.2 标签"
check "$DOC02" '`USE_CHECK_TARGETS`' "D-5 研究 L3.3 标签"

check "$DOC02" '`USE_ON_USE`' "D-8 使用时标识符（G-16 命名统一）"
check "$DOC02" '### 3.2 使用结算前（`L4`，六个，**牌级**）' "D-9 L4 牌级推进"
check "$DOC02" '### 3.3 使用结算中与使用结算后（`L5`，**逐目标**）' "D-9 L5 逐目标推进"
check "$DOC02" '`RESOLVE_AFTER_END`' "D-1 使用结算结束后（第 6 个节点）"
check "$DOC02" "牌级收尾（全部目标之后一次）" "D-1 L5.6 牌级收尾语义"
check "$DOC02" "登记待定，不静默取舍" "D-9 多目标推进口径登记为待定"

check "$DOC02" '`PLAY_DECLARE`' "D-2 打出事件两时机"
check "$DOC02" '`PLAY_ON_PLAY`' "D-2 打出事件两时机"
check "$DOC02" '`DAMAGE_BEFORE_START`' "D-2/D-3 伤害结算开始前（删『防止伤害』时机）"
check "$DOC02" '`DAMAGE_AFTER_END`' "D-2 伤害结算结束后"
check "$DOC02" '`LIFE_DECREASE_BEFORE`' "D-2 扣减体力三时机"
check "$DOC02" '`LIFE_LOSE_ON`' "D-2 失去体力两时机"
check "$DOC02" "确定回复数值" "D-3 回复体力第 1 时机改名"
check "$DOC02" '`MAXLIFE_DECREASE_BEFORE`' "D-2/D-3 减体力上限前"
check "$DOC02" '`MAXLIFE_INCREASE_AFTER`' "D-2/D-3 加体力上限后"
check "$DOC02" '`NEAR_DEATH_ENTER`' "D-2 濒死事件三时机"
check "$DOC02" '`DEATH_BEFORE_START`' "D-2 死亡结算开始前"
check "$DOC02" "主公主死则游戏结束" "D-4/G-9 主公主死在死亡结算开始前"
check "$DOC02" '`DEATH_REVEAL_IDENTITY_AFTER`' "D-4 胜负检测在亮出身份牌后"
check "$DOC02" "胜负判定点" "D-4 死亡行位置纠偏"
check "$DOC02" '`JUDGE_ON`' "D-2 判定事件三时机"
check "$DOC02" '`RANK_COMPARE_ON`' "D-2/D-3 拼点仅两时机"
check "$DOC02" '`MOVE_BEFORE`' "D-2 牌移动两时机"
check "$DOC02" '`STATE_FLIPPED`' "D-2 牌状态改变五时机"

check "$DOC02" "后发生的事件先结算" "D-6 L18.1 后发先至"
check "$DOC02" "武将技能 > 装备技能 > 使用牌" "D-6 L18.5 单角色技能优先级"
check "$DOC02" "不属于任何角色的回合" "D-6 L18.8 响应起点切换"

# 伪时机与已删节点不得作为时机行残留
check "$DOC02" "防止伤害 → 造成伤害时 → 扣减体力 → 濒死 → 造成伤害后 → 受到伤害后" "旧伤害行伪时机链" absent
check "$DOC02" "回复体力时 / 后" "旧『回复体力时 / 后』行" absent
check "$DOC02" "增减体力上限时 / 后" "旧『增减体力上限时 / 后』行" absent
check "$DOC02" "进行拼点时 → 亮出拼点牌后 → 赢/没赢后" "旧拼点三时机链" absent
check "$DOC02" "死亡时 → 死亡后（奖惩与胜负判定）" "旧死亡行" absent

# 票 03（M0 收尾）回写《开发文档/05-测试与验证策略.md》§2 / §5 的时机测试映射：T-1 / T-2。
# 依据：.scratch/m1-engine-skeleton/research/01-timing-enum-alignment.md §5.3；
# 落点 = tests/test_timing.py（83 节点、伪时机禁令）与 tests/test_timing_coverage.py（47/11/25 三分区）。
DOC05="05-测试与验证策略.md"
check "$DOC05" "时机表完整性" "T-1 映射表时机表完整性行"
check "$DOC05" "83 个节点的枚举值与顺序" "T-1 权威表的 83 节点与顺序"
check "$DOC05" "伪时机不得出现" "T-1 伪时机负测试行"
check "$DOC05" "tests/test_timing.py" "T-1 枚举与伪时机禁令的落点"
check "$DOC05" "时机覆盖清单" "T-1 映射表时机覆盖清单行"
check "$DOC05" "54 dispatch 白名单 / 11 空日志 / 18 枚举位" "T-1 三分区口径（M3 解封 `MOVE_AFTER` 后）"
check "$DOC05" "tests/test_timing_coverage.py" "T-1 覆盖清单的判决落点"
check "$DOC05" "§M2 的验收不冲突" "T-1 与 06 §M2 的验收口径对齐"
check "$DOC05" "Golden Replay 用例 ≥ 30 条" "T-1 承接 06 §M2 的基准条数"
check "$DOC05" "不变量 fuzz 无失败" "T-1 承接 06 §M2 的 fuzz 口径"
check "$DOC05" "（T-1）" "T-1 回写逐处标注依据"

check "$DOC05" "插入结算顺序" "T-2 插入结算顺序"
check "$DOC05" "tests/test_use_and_resolve.py" "T-2 伤害 / 扣减体力嵌套落点"
check "$DOC05" "tests/test_near_death.py" "T-2 濒死 / 回复插入落点"
check "$DOC05" "tests/test_resolution_stack.py" "T-2 栈 / 恢复点落点"
check "$DOC05" "tests/test_turn_loop.py" "T-2 回合环顺序落点"
check "$DOC05" "不属于任何角色的回合起点" "T-2 L18.8 响应起点切换"
check "$DOC05" "从其下家起" "T-2 L18.8 两个起点都登记"
check "$DOC05" "登记为 M2" "T-2 实战走不到项显式登记 M2"
check "$DOC05" "（T-2）" "T-2 回写逐处标注依据"

# 票 04（M0 收尾）回写 ADR-007 的 M1 语义重述、`01` §1.2 的人数口径与 `06` §6「进入实现前的检查清单」。
# 依据：票 13 §3 的重述原文 / `G-10`；ADR 变更的连带同步（规则文档 / 配置项 / 相关测试）
# 逐条记录在 `06` §4「决策记录（ADR）」。
DOC06="06-里程碑与风险.md"
DOC01="01-总体设计.md"
DOC04="04-AI与交互设计.md"
# 不变量 ③（索引无规则）的源码文本断言要读 `tools/sgs_web/projection.py`。
PROJECTION="tools/sgs_web/projection.py"

check "$DOC06" '检测点 ≠ 终止点' "ADR-007 重述：胜负检测点与终止点分离"
check "$DOC06" '不再插入任何新结算' "ADR-007 重述：满足后不再插入新结算"
check "$DOC06" '死亡结算**作为原子单元跑完' "ADR-007 重述：死亡结算作为原子单元跑完"
check "$DOC06" '清空结算栈、丢弃上层帧、宣布胜负' "ADR-007 重述：终止点动作"
check "$DOC06" '即时终止一切结算' "旧 ADR-007 字面已不再是当前决定" absent
check "$DOC06" '官方身份局在胜负检测点即中止结算' "ADR-007 冲突说明：与官方身份局的差异"
check "$DOC06" '**冲突说明（依据票 13 §3 的 `G-10`）**' "ADR-007 冲突说明：逐处标注依据"
check "$DOC06" '配置项 = **无**' "ADR-007 连带同步：配置项无改动"
check "$DOC06" '`tests/test_death.py`' "ADR-007 连带同步：相关测试落点"
check "$DOC06" '`G-9`（4.18 死亡五段）/ `G-10`（4.16 三条调度规则）' "ADR-007 连带同步：规则文档 G-9/G-10"
check "$DOC06" '与本节文字一致，无需订正' "GLOSSARY 回归：胜负检测点 / 终止点一致（无改动）"
check "$DOC06" '无身份 1v1（2 人）' "06 §M1 与 01 §1.2 的人数口径一致"

check "$DOC06" '无一项推后到 M2' "06 §6「进入实现前的检查清单」收口：全部满足、无推后项"
check "$DOC06" '[x] 规则文档缺口已补' "06 §6「进入实现前的检查清单」第 1 项已勾"
check "$DOC06" '[x] 开发文档 01–06 已评审通过' "06 §6「进入实现前的检查清单」第 2 项已勾"
check "$DOC06" '[x] ADR-001～007 已确认' "06 §6「进入实现前的检查清单」第 3 项已勾"
check "$DOC06" '[x] `tests/run_all.sh` 全绿' "06 §6「进入实现前的检查清单」第 4 项已勾"
check "$DOC06" '[x] 已确定 M1 的“杀闪桃”最小对局验收用例' "06 §6「进入实现前的检查清单」第 5 项已勾"

check "$DOC01" '最终形态 = 身份局 **4～8 人**' "01 §1.2 最终形态口径（M2 人数统一）"
check "$DOC01" 'M1 = 无身份 1v1（2 人，已完成）' "01 §1.2 M1 里程碑口径"
check "$DOC01" 'M2 = 标准版身份局 4～8 人' "01 §1.2 M2 里程碑口径"
check "$DOC01" '身份局 4～8 人（首期 5 人）' "01 §1.2 旧人数口径已改写" absent

# 票 01（M2 文档回写）回写《开发文档/06-里程碑与风险.md》§4 的 ADR 表、表下变更块与新增 §5。
# 依据：.scratch/m2-doc-writeback/spec.md 逐行口径 #1 / #4 / #5 / #6 / #11 / #23 + A1。
check "$DOC06" '判定阶段进行判定之前的 `RESOLVE_BEFORE_EFFECT`' "ADR-001 改判 B（票 01 §9 + 票 02）"
check "$DOC06" 'ADR-001 变更说明' "ADR-001 表下变更块"
check "$DOC06" '**属性不由原牌继承**' "ADR-003 改判：属性不由原牌继承"
check "$DOC06" 'ADR-003 变更说明' "ADR-003 表下变更块"
check "$DOC06" '**颜色按来源同色派生**' "ADR-004 颜色按来源同色派生"
check "$DOC06" '点数恒无' "ADR-004 点数恒无"
check "$DOC06" 'ADR-004 变更说明' "ADR-004 表下变更块"
check "$DOC06" '**只存 OL 版**' "ADR-006 收口：只存 OL 版"
check "$DOC06" '2014 实体口径无一手来源、登记不启用' "ADR-006 收口：2014 实体口径登记不启用"
check "$DOC06" '宝物槽位与木牛流马一并推迟' "ADR-006 收口：宝物 / 木牛流马推迟"
check "$DOC06" '**ADR-006 变更说明' "ADR-006 变更说明块"
check "$DOC06" '机械判据 = 源码纪律扫描' "风险表：技能硬编码的机械判据"
check "$DOC06" '在 `06` §4「决策记录（ADR）」与 §5「程序化约定与偏离一手」逐条裁定并落文档' "风险表：存疑点未决行改写"
check "$DOC06" '## 5. 程序化约定与偏离一手' "新增「程序化约定与偏离一手」一节"
check "$DOC06" '**程序化约定**——官方无一手条文' "三类来源：程序化约定定义"
check "$DOC06" '**偏离一手**——有官方明文' "三类来源：偏离一手定义"
check "$DOC06" '**无一手源**——本机没有一手源' "三类来源：无一手源定义"
check "$DOC06" '按模式分支' "胜负检测点 ≠ 终止点标为按模式分支"
check "$DOC06" '先旧后新' "P1：装备顶替的语义顺序 = 先旧后新"
check "$DOC06" '`horse_offense` / `horse_defense`' "P2：槽位拼写取数据层"
# 退役旧串（两头钉的 absent 侧；票 11 段集中钉全部黑名单）
check "$DOC06" '配置留开关' "旧 ADR-001『配置留开关』" absent
check "$DOC06" 'A 方案' "旧风险表『A 方案』" absent
check "$DOC06" '保留原牌属性' "旧 ADR-003『保留原牌属性』" absent
check "$DOC06" '待官方 FAQ 复核' "旧 ADR-003『待官方 FAQ 复核』" absent
check "$DOC06" '属性一并保留' "旧 ADR-003『属性一并保留』" absent

# 票 03（M2 文档回写）回写《开发文档/02-规则引擎设计.md》§2 / §3.5 / §5.1 / §6 / §8。
# 依据：.scratch/m2-doc-writeback/spec.md 逐行口径 #2 / #10 / #22 / #26 / #27 + A4 / A5。
check "$DOC02" 'priority_class{HERO, EQUIPMENT,' "§3.5(3) 优先级枚举（散文保留）"
check "$DOC02" 'SELECT_OPTION' "§5.1 Query 第 8 类 SELECT_OPTION"
check "$DOC02" '`PlayCard`' "§6 补 PlayCard（使用与打出分列）"
check "$DOC02" '`ActivateSkill`' "§6 补 ActivateSkill"
check "$DOC02" '`SelectCards`' "§6 补 SelectCards"
check "$DOC02" '规则层候选过滤' "§2.2 判定区同名归属"
check "$DOC02" '属性不继承' "§2.4 转化牌属性不继承"
check "$DOC02" '颜色按来源牌同色派生' "§2.4 多牌转化颜色按来源派生"
check "$DOC02" 'player_count == 2 ⇒ 无身份局' "§8 模式由座位数派生"
check "$DOC02" '不得预设' "§8 身份局 first_seat 必须保持默认"
check "$DOC02" '存疑点相关的配置开关' "§8 存疑点清单为空"
check "$DOC02" '无懈可击响应窗口 A / B' "旧无懈可击窗口配置行已删" absent

# 票 04（M2 文档回写）回写《开发文档/03-数据模型与技能描述.md》§1–§8。
# 依据：.scratch/m2-doc-writeback/spec.md 逐行口径 #7 / #8 / #9 / #12 / #13 / #14 / #19 / #20 + A5。
DOC03="03-数据模型与技能描述.md"
check "$DOC03" 'SkillDef{skill_id, locked, carrier, hooks, modifiers}' "§4 SkillDef 五元组"
check "$DOC03" '条件内联在回调' "§4 条件内联在回调"
check "$DOC03" '消耗不声明式' "§4 消耗不声明式"
check "$DOC03" '仍由 `CardBehavior`' "§1/§2 声明式未落实、由 CardBehavior 承载"
check "$DOC03" 'M2 不可发动' "§6 主公技 M2 不可发动（历史）"
check "$DOC03" '只有身份为主公时该技能才存在于武将牌上' "§6 主公技 M3 转正（非主公时武将牌上没有）"
check "$DOC03" '限定技 / 觉醒技**改判界限突破**' "§6 限定 / 觉醒改判界限突破"
check "$DOC03" '限定技 / 觉醒技**归 M3**' "旧 §6 限定 / 觉醒归 M3" absent
check "$DOC03" '`CallOp`' "§5 CallOp（新增内容）"
check "$DOC03" 'sgs.effects.OPS' "§5 op 注册表（查表派发）"
check "$DOC03" '`ZoneRef(zone, seat)`' "§5 区域坐标 ZoneRef 形状"
check "$DOC03" '`PUT`' "§5 收编 PUT"
check "$DOC03" '`JUDGE`' "§5 收编 JUDGE"
check "$DOC03" '`LOSE`' "§5 收编 LOSE"
check "$DOC03" '身份过滤在 M2 无载体可过滤' "§6 身份过滤无载体"
check "$DOC03" 'build_initial' "§3 主公 +1 体力上限落点 = 初始化段"
check "$DOC03" '延时锦囊必须声明"置入判定区"' "§8 第 3 项 CardType.delayed + 加载期校验"
check "$DOC03" '防御马（+1 坐骑）/ 进攻马（−1 坐骑）' "§2 四槽全名（宝物已出局）"
check "$DOC03" '**宝物槽位自 M6 收口起不启用**' "§2 宝物槽位不启用"
check "$DOC03" '§1.1' "旧 §1.1 指针不再出现" absent
check "$DOC03" '§8.3' "旧 §8.3 指针不再出现" absent

# 票 09（M2 文档回写）#17：`03` §7「内容包与版本」显式补一次装备计数（"10 武器"悬案的正面表述）。
check "$DOC03" '武器 **9 名 / 10 实体张**（诸葛连弩 ×2）' "§7 装备计数：9 名 / 10 实体张"
check "$DOC03" '合计 **19 张**' "§7 装备计数：合计 19 张"

# 票 05（M2 文档回写）回写《开发文档/05-测试与验证策略.md》§2 / §4 / §5 / §7。
# 依据：.scratch/m2-doc-writeback/spec.md 逐行口径 #30 / #32 / #33 + A6 / A7。
check "$DOC05" '65 已实现 = 54 dispatch + 11 空日志' "§2 64 是派生量（派生式）"
check "$DOC05" '100 局 / 120 s' "§2 fuzz 预算 M2 口径"
check "$DOC05" '§7 第 3 项的门禁口径与之同源' "§2 悬空指针已改指 §7 第 3 项"
check "$DOC05" '规则层候选过滤' "§4 判定区唯一改述为规则层候选过滤"
check "$DOC05" '判定区同名唯一' "§4 fuzz 不变量保留"
check "$DOC05" '判定阶段不是空阶段' "§5 回合环：判定阶段走判定事件"
check "$DOC05" '必须同时更新测试与决策记录' "§7 第 5 条删『配置』"
check "$DOC05" '47 dispatch 白名单 / 11 空日志 / 25 枚举位' "旧三分区计数已退役" absent
check "$DOC05" '200 局 / 30 s' "旧 fuzz 预算已退役" absent
check "$DOC05" '判定阶段空过' "旧『判定阶段空过』已退役" absent
check "$DOC05" '§7.3' "悬空 §7.3 指针已退役" absent

# 票 06（M2 文档回写）回写《开发文档/01-总体设计.md》§1.2 / §2 原则 7 / §5 / §8 第 3 条。
# 依据：.scratch/m2-doc-writeback/spec.md 逐行口径 #21 / #31 + A2。
check "$DOC01" '只读依赖环 `data → effects → state → data`' "§5 data 依赖改为只读依赖环"
check "$DOC01" '存疑点在 `06` §4「决策记录（ADR）」与 §5' "§2 原则 7 窄改（存疑点落文档）"
check "$DOC01" '**存疑点裁定**：不建配置开关' "§8 第 3 条窄改（不建配置开关）"
check "$DOC01" '`standard` / `standard+ex`（军争）/ `boundary`' "§8 合法开关：规则版本仍在"
check "$DOC01" '**宝物槽位**原计划随界限突破，M6 收口确认**不启用**' "§8 合法开关：宝物槽位不启用"
check "$DOC01" '**军争属性伤害 / 连环**随军争篇引入' "§8 合法开关：军争属性 / 连环仍在"
check "$DOC01" '（MVP 首期 5 人）' "旧『MVP 首期 5 人』已退役" absent
check "$DOC01" '首期 5 人' "旧『首期 5 人』已退役" absent
check "$DOC01" '存疑点开关' "旧『存疑点开关』已退役" absent

# 票 07（M2 文档回写）回写《开发文档/04-AI与交互设计.md》§1 参与者接口。
# 依据：.scratch/m2-doc-writeback/spec.md 逐行口径 #28。
check "04-AI与交互设计.md" '| 入（引擎 → 参与者） | Query（类型、候选行动、可见信息、时限） |' "§1 契约入方向形状未变"
check "04-AI与交互设计.md" '| 出（参与者 → 引擎） | Action（选择结果 / 放弃 / 超时） |' "§1 契约出方向形状未变"
check "04-AI与交互设计.md" '响应窗口是“收集式”' "§1 无懈窗口收集式语义"
check "04-AI与交互设计.md" '再一次性' "§1 收集后一次性推进"

# 票 08（M2 文档回写）：术语表 GLOSSARY.md 收口（非冻结文档，可就地改）。
# 依据：.scratch/m2-doc-writeback/spec.md 逐行口径 #18 / #29 与「新节与术语」。
GLOSSARY="../GLOSSARY.md"
check "$GLOSSARY" '**顶替**：' "术语表：顶替独立词条"
check "$GLOSSARY" '**防具**：' "术语表：防具独立词条"
check "$GLOSSARY" '失去装备 ≠ 弃置' "术语表：装备区条含『失去装备 ≠ 弃置』"
check "$GLOSSARY" '已有牌时走**顶替**' "术语表：装备区条点明顶替"
check "$GLOSSARY" '不约束已冻结的报文字段标识符' "术语表：_Avoid_ 让步纪律"
check "$GLOSSARY" '移动报文（`CardMoveDelta`）里的 **`owner`**' "术语表：归属条点明英文标识符 owner"
# chain-death-voices 票 04：卡牌语音的词条（只写定义与 _Avoid_，实现细节在本账本与前端地图）。
check "$GLOSSARY" '**卡牌语音**：' "术语表：卡牌语音词条"
check "$GLOSSARY" '技能语音 / 声优台词' "术语表：卡牌语音的 _Avoid_"
check "$GLOSSARY" '**程序化约定**：' "术语表：程序化约定词条"
check "$GLOSSARY" '**偏离一手**：' "术语表：偏离一手词条"
check "$GLOSSARY" '**无一手源**：' "术语表：无一手源词条"
check "$GLOSSARY" '**标识符冻结**：' "术语表：标识符冻结纪律词条"
check "$GLOSSARY" '存疑点开关' "术语表：旧『存疑点开关』说法已退役" absent

# A9（实施期追加）/ C7（code-review）：「计数纪律」的对账对象从术语表搬到规则级账本段。
check "$GLOSSARY" '计数只住账本一处，**术语表只留定义、不再承担账目**' "术语表：计数纪律的对账对象 = 账本段（C7）"
check "$GLOSSARY" '本纪律**不扫** `GLOSSARY.md`' "术语表：计数纪律不再扫术语表"
check "$GLOSSARY" '本纪律**不扫** `开发文档/`' "术语表：旧『计数纪律不扫开发文档』范围句已退役" absent
check "$GLOSSARY" '`开发文档/` 是冻结文档，按票 17 §8 R-2/R-3 不回写' "术语表：旧『冻结文档不回写』范围句已退役" absent

# 票 10（M2 文档回写）票 21 两条 ⚠ 升格裁定（P1 / P2）的文档落点。
# 依据：.scratch/m2-doc-writeback/spec.md「升格项」表 P1 / P2。
check "$DOC03" '`horse_offense` = 进攻马、`horse_defense` = 防御马' "P2：03 §2「卡牌数据模型」五槽拼写与数据层一致"
check "$DOC06" '装备**顶替的记录条目顺序 = 先旧后新**' "P1：06 §5「程序化约定与偏离一手」账本登记顶替顺序"
check "$DOC06" '装备区**撞槽即抛 = 编程错误兜底**' "P1：06 §5「程序化约定与偏离一手」账本登记撞槽即抛的归属"
check "$DOC06" '槽位拼写取数据层 `horse_offense` / `horse_defense`' "P2：06 §5「程序化约定与偏离一手」账本登记槽位拼写"

# ===========================================================================
# 票 00（M3 收口与回写）：8 处文档回写 + 冻结面提拔 + ADR-008～011 + 门禁同步。
# 依据：.scratch/m3-standard-heroes/issues/00-收口与回写.md；spec.md §文档回写与门禁。
# 两头钉：新串在本段逐条 present，退役旧串进下面的 WRITEBACK_OLD 与 standalone absent。
# 注意：本文件自身也在交叉引用扫描范围内，故描述串里不写「文档号 + §节号」的字面形态。
# ===========================================================================

# ① 文档回写：`03` 的 §1 / §3 / §4 / §5 / §6 / §7。
check "$DOC03" '武将面进数据文件' "M3：数据驱动 = 武将面进数据文件（ADR-009）"
check "$DOC03" '技能定义仍住 `skills/` 的 Python' "M3：技能定义仍住 skills/ 的 Python"
check "$DOC03" '里程碑口径见 `06` §M3' "M3：里程碑白名单 06:M3 的真实交叉引用"
check "$DOC03" '`id` / `name` / `kingdom` / `gender` / `hp_max` / `skills` / `version`' "M3：武将字段清单转正"
check "$DOC03" '不取第十九章' "M3：技能文字取第九章、不取第十九章"
check "$DOC03" '技能定义 / 实例 / 派发的冻结面' "M3：冻结面提拔进稳定文档"
check "$DOC03" 'M3 只许增' "M3：冻结面加法组"
check "$DOC03" 'skill_type: SkillType' "M3：SkillDef 加 skill_type"
check "$DOC03" 'per_point' "M3：Hook 加 per_point"
check "$DOC03" 'RESPONSE_COUNT' "M3：ModifierPoint 加 RESPONSE_COUNT"
check "$DOC03" 'RECOVER_AMOUNT' "M3：ModifierPoint 加 RECOVER_AMOUNT"
check "$DOC03" '跨座位注入是合法用法' "M3：跨座位注入约定"
check "$DOC03" '`skill_type` 是闭集 `NORMAL` / `LORD`' "M3：skill_type 闭集"
check "$DOC03" '改一个值 ⇒ 修饰器' "M3：修饰器 vs 帧标签分界"
check "$DOC03" '加一条禁令 / 标志 ⇒ 帧标签' "M3：帧标签侧"
check "$DOC03" '按来源同色派生' "M3：花色 / 点数 / 颜色三形态表"
check "$DOC03" '只有身份为主公时该技能才存在于武将牌上' "M3：主公技转正语义"
check "$DOC03" '限定技 / 觉醒技**改判界限突破**' "M3：限定 / 觉醒改判 M5 → M5 再改判界限突破"
check "$DOC03" '势力过滤' "M3：过滤链补势力过滤环"
check "$DOC03" '启用名单决定本局的武将池' "M3：启用门控"
check "$DOC03" '加载期技能引用校验条件化' "M3：引用校验条件化"

# ① 文档回写：`04` 的 §2 / §3.2 / §3.4 / §4.2。
check "04-AI与交互设计.md" '| 武将牌 / 势力 | 公开（标准版明置） |' "M3：武将牌 / 势力公开"
check "04-AI与交互设计.md" '缺省仍是随机' "M3：AI 档位缺省随机"
check "04-AI与交互设计.md" '拿不准就不发动' "M3：AI 缺省保守"
check "04-AI与交互设计.md" '改判 M4' "M3：时限 + 超时改判不进 M3"
check "04-AI与交互设计.md" '| M3 | **无界面**（沿用命令行） | 专注规则与 AI |' "M3：M3 界面行改判"
check "04-AI与交互设计.md" '| M3 | 图形化牌桌、动画 | 体验 |' "M3：旧『M3 图形化牌桌、动画』行已退役" absent
check "04-AI与交互设计.md" 'AI 决策必须在时限内返回' "M3：旧『时限内返回』条款已退役" absent

# ① 文档回写：`05` 的 §2 / §5。
check "$DOC05" '武将技能载体与身份门控（M3）' "M3：单元测试清单补武将技能行"
check "$DOC05" 'M3 登记为无载体、不建机制' "M3：同一时点多技能登记为无载体"
check "$DOC05" '数据断言' "M3：同一时点多技能由数据断言钉住"
check "$DOC05" '`HERO=0 < EQUIPMENT=1 < CARD_USE=2`' "M3：武将档先于装备档 = PriorityClass 值序"

# ① 文档回写：`06` 的 §1 / §4 / §5。
check "$DOC06" '**16 名**标准版武将' "M3：里程碑名单 16"
check "$DOC06" '**三条机械判据**' "M3：验收拆成三条判据"
check "$DOC06" '**逐点触发**' "M3：关键验证保留逐点触发"
check "$DOC06" '**改判循环**' "M3：关键验证补改判循环"
check "$DOC06" '**求助窗口**' "M3：关键验证补求助窗口"
check "$DOC06" '**失去牌后**' "M3：关键验证补失去牌后"
check "$DOC06" '**目标池排除**' "M3：关键验证补目标池排除"
check "$DOC06" '| ADR-008 |' "M3：ADR-008 入表"
check "$DOC06" '| ADR-009 |' "M3：ADR-009 入表"
check "$DOC06" '| ADR-010 |' "M3：ADR-010 入表"
check "$DOC06" '| ADR-011 |' "M3：ADR-011 入表"
check "$DOC06" '**ADR-008 变更说明' "M3：ADR-008 变更说明块"
check "$DOC06" '**ADR-009 变更说明' "M3：ADR-009 变更说明块"
check "$DOC06" '**ADR-010 变更说明' "M3：ADR-010 变更说明块"
check "$DOC06" '**ADR-011 变更说明' "M3：ADR-011 变更说明块"

# ADR-008～011 的变更说明块必须逐条给出「连带同步」三行（规则文档 / 配置项 / 相关测试）。
check "$DOC06" '规则文档 = `三国杀详细规则.txt` 第九章 933–1054 行：**不改原文**' "M3 ADR-008 连带同步：规则文档"
check "$DOC06" '配置项 = **无**（限定技 / 觉醒技字段是技能定义的一部分' "M3 ADR-008 连带同步：配置项"
check "$DOC06" '相关测试 = `tests/test_hero_skills.py`（M3 新增：限定技 / 觉醒技**零载体**的数据断言）' "M3 ADR-008 连带同步：相关测试"
check "$DOC06" '规则文档 = **无**（这是本项目的实现口径，不涉及规则文本）' "M3 ADR-009 连带同步：规则文档"
check "$DOC06" '配置项 = **无**（技能定义的注册方式不进' "M3 ADR-009 连带同步：配置项"
check "$DOC06" '相关测试 = `tests/test_source_discipline.py`（具体 skill_id / 装备名不得进 `engine/`）' "M3 ADR-009 连带同步：相关测试"
check "$DOC06" '规则文档 = **无**（时机枚举是引擎实现物' "M3 ADR-010 连带同步：规则文档"
check "$DOC06" '配置项 = **无**（解封集合是代码级白名单' "M3 ADR-010 连带同步：配置项"
check "$DOC06" '相关测试 = `tests/test_timing_coverage.py`（"解封集合 = 白名单增量' "M3 ADR-010 连带同步：相关测试"
check "$DOC06" '规则文档 = **无**（AI 边界不涉及规则文本）' "M3 ADR-011 连带同步：规则文档"
check "$DOC06" '配置项 = **无**（AI 档位是 `cli --ai` 的显式入口' "M3 ADR-011 连带同步：配置项"
check "$DOC06" '相关测试 = `tests/test_hero_skills.py`（M3 新增：可见性硬约束' "M3 ADR-011 连带同步：相关测试"

# ① 文档回写：`06` 的 §5 账本增行（七条）。
check "$DOC06" '改一个值用修饰器、加一条禁令 / 标志用帧标签' "M3 账本：帧标签与修饰器的分界"
check "$DOC06" '**"视为使用"也是使用**' "M3 账本：铁骑封『视为使用』"
check "$DOC06" '顶替算失去' "M3 账本：顶替算失去"
check "$DOC06" '阶段体等价' "M3 账本：阶段体等价（准备 / 结束阶段）"
check "$DOC06" 'B 族第四形态缺席' "M3 账本：B 族第四形态缺席"
check "$DOC06" '`MOVE_AFTER` 解封的不对称' "M3 账本：MOVE_AFTER 只解封 after"
check "$DOC06" '拼点 / 翻面 / 横置 / 标记零载体' "M3 账本：拼点 / 翻面 / 横置 / 标记零载体"

# 覆盖元断言：**带变更说明的 ADR 号码集合**（ADR_SYNC_ADRS）与文档里实际的
# 「连带同步」块数**互相印证**：块数 = 集合大小，且集合里每个 ADR 的变更说明块都被点名钉住。
# 这条防的是两件事：① 漏写一条连带同步；② 加了新 ADR 却忘了同时补断言与集合。
# 集合只列**由改判/重述产生变更说明**的 ADR；维持原决定（002 / 005）不在其内。
# ADR-006 在 M6 界限突破收口改判（只存 OL 版 / 宝物与木牛流马推迟），同批加变更块。
# ADR-020 / ADR-021 由 damage-fx-natures 票 05 新增（三族并列 / 着色闪子层），各自带变更块。
# ADR-022 / ADR-023 / ADR-024 由 chain-death-voices 票 04 新增（无时停 / 派生通道 / 覆盖层独立），
# 同样各带变更块；编号按落地顺序续编。ADR-025 由 vital-fx 票 05 新增（体力演出与伤害演出的
# 三条分界：独立排播层 / 时停按家族 / 两条事件源）——它正是 `vital-fx` 与 `m7-script-mode`
# 计划里写的 ADR-022 顺延后的号码（见 ADR-022 变更说明首段）。
# ADR-026 / ADR-027 / ADR-028 由 m7-script-mode 票 30 新增（模式账 / 剧本路线与编辑器 / 剧本
# 存档），各带一条变更说明与一条连带同步；spec 暂记的 020–022 同样顺延（见本节编号说明）。
# ADR-029 由 hero-portraits 票 07 新增（武将立绘 = 仓外可选素材 + 名字键三级回退），带一条
# 变更说明与一条连带同步；它取代 ADR-016 引用的 U3 边界块里的「不做…武将图」一句。
# ADR-032 由 bug-batch-2026q4 票 01 新增（显示事实的判据必须在产生记录那一刻定格），带一条
# 变更说明与一条连带同步；ADR-030 / ADR-031 只有表内行、没有变更说明块，故不在此集合。
ADR_SYNC_ADRS="001 003 004 006 007 008 009 010 011 012 013 014 015 020 021 022 023 024 025 026 027 028 029 032"
adr_sync_block_count() {
  local n expected=0 adr
  n="$(grep -c '连带同步（本节「必须同步」要求，逐条记录）' "$DOC_DIR/$DOC06" || true)"
  for adr in $ADR_SYNC_ADRS; do
    expected=$((expected + 1))
    if ! grep -qF "**ADR-$adr " "$DOC_DIR/$DOC06"; then
      echo "FAIL: $DOC06 缺少 ADR-$adr 的变更说明块（ADR_SYNC_ADRS 点名了它）"
      return 1
    fi
  done
  if [ "$n" -eq "$expected" ]; then
    echo "PASS: $DOC06 的『连带同步』块恰 $n 处（= 带变更说明的 ADR 集合大小）"
    return 0
  fi
  echo "FAIL: $DOC06 的『连带同步』块为 $n 处（应等于 ADR_SYNC_ADRS 集合大小 $expected）"\
"；若刚加了新 ADR 的变更说明，请把它的号码补进 ADR_SYNC_ADRS"
  return 1
}
if ! adr_sync_block_count; then fail=1; fi

# ① 术语表：本次 grilling 就地写入的 7 个 M3 词条 + 2 条改判（absent 侧在下面单独钉）。
check "$GLOSSARY" '**武将技能**：' "M3 术语表：武将技能词条"
check "$GLOSSARY" '**技能类型**：' "M3 术语表：技能类型词条"
check "$GLOSSARY" '**主公技**：' "M3 术语表：主公技词条"
check "$GLOSSARY" '**势力**：' "M3 术语表：势力词条"
check "$GLOSSARY" '**帧标签**：' "M3 术语表：帧标签词条"
check "$GLOSSARY" '**启用武将池**：' "M3 术语表：启用武将池词条"
check "$GLOSSARY" '**观看牌堆顶**：' "M3 术语表：观看牌堆顶词条"
check "$GLOSSARY" 'M3 增**武将发放**' "M3 术语表：子流补武将发放用途"
check "$GLOSSARY" '临时改动无来源、留作 M3' "M3 术语表：手牌上限改判 M5" absent

# ===========================================================================
# 票 00（M4 设计收口与门禁白名单）：`04` / `06` 回写 + ADR-012 + 账本 + 术语表。
# 依据：.scratch/m4-web-ui/issues/00-设计收口与门禁白名单.md；spec.md §Acceptance。
# 两头钉：新串在本段逐条 present，退役旧串在下面的 WRITEBACK_OLD 里逐条 absent。
# 注意：本文件自身也在交叉引用扫描范围内，故描述串里不写「文档号 + §节号」的字面形态。
# ===========================================================================

# ① 文档回写：`06` 的 §1 / §4 / §5。
check "$DOC06" '接入层落点 = **`tools/sgs_web/`**' "M4：接入层落点"
check "$DOC06" '**端到端人类局**' "M4：判据 1 端到端人类局"
check "$DOC06" '**不泄露**' "M4：判据 2 不泄露"
check "$DOC06" '**回放闭环**' "M4：判据 3 回放闭环"
check "$DOC06" '每次询问都真的经过 HTTP 往返' "M4：判据 1 的真往返证据"
check "$DOC06" '**挂起驱动**' "M4：关键验证补挂起驱动"
check "$DOC06" '**托管（AI 代打）保留为功能、不进判据**' "M4：托管不进判据"
check "$DOC06" '| ADR-012 |' "M4：ADR-012 入表"
check "$DOC06" '**ADR-012 变更说明' "M4：ADR-012 变更说明块"
check "$DOC06" '**改判 ADR-005 的 WebSocket 与 React 两项**' "M4：ADR-012 改判 ADR-005"
check "$DOC06" '规则文档 = **无**（接入层形态不涉及规则文本）' "M4 ADR-012 连带同步：规则文档"
check "$DOC06" '配置项 = **无**（超时是接入层的会话参数' "M4 ADR-012 连带同步：配置项"
check "$DOC06" '相关测试 = `tests/test_web.sh`（端到端人类局）' "M4 ADR-012 连带同步：相关测试"
check "$DOC06" '**等待人类 = 挂起驱动，不进引擎**' "M4 账本：挂起驱动"
check "$DOC06" '**超时代答是纯函数且不进记录流**' "M4 账本：超时纯函数"
check "$DOC06" '**逐座位武将从侧车元数据补**' "M4 账本：武将侧车"
check "$DOC06" '**回放页取上帝视角**' "M4 账本：回放上帝视角"

# ① 文档回写：`04` 的 §3.4 / §4.2 / §5。
check "04-AI与交互设计.md" '| M4 | 极简 Web（事件流渲染 + 询问应答 + 超时兜底 + 回放），**标准库 HTTP + 手写 HTML/JS** | 可用性 |' "M4：界面演进表补 M4 行"
check "04-AI与交互设计.md" '| M4 | 图形化牌桌、动画 | 体验 |' "M4：旧『M4 图形化牌桌、动画』行已退役" absent
check "04-AI与交互设计.md" '**M4 落地（依据 M4 票 00；ADR-012）**' "M4：超时欠账结清段"
check "04-AI与交互设计.md" '**只有人类有超时**' "M4：只有人类有时限"
check "04-AI与交互设计.md" '等待不是阻塞、是"请求还没来"' "M4：挂起驱动的接入层口径"
check "04-AI与交互设计.md" '传输取**标准库 HTTP + 轮询**' "M4：协议要求补轮询形态"
check "04-AI与交互设计.md" '**服务进程重启后不恢复**' "M4：重连收窄"
check "04-AI与交互设计.md" '图形化牌桌"由这一形态承接，判据见 `06` §M4' "M4：图形化牌桌不再挂账 + 里程碑交叉引用"

# ① 术语表：本次 grilling 就地写入的 3 个 M4 词条（absent 侧在本段无）。
check "$GLOSSARY" '**挂起驱动**：' "M4 术语表：挂起驱动词条"
check "$GLOSSARY" '**录像**：' "M4 术语表：录像词条"
check "$GLOSSARY" '**侧车元数据**：' "M4 术语表：侧车元数据词条"

# ===========================================================================
# 票 00（.scratch/m4-manual-select）：牌桌交互重构的术语、账本与 ADR 变更块。
# 两头钉：新词条 / 新账本行 present；被**改判掉的旧口径** absent，防它悄悄长回来。
# ===========================================================================
check "$GLOSSARY" '**候选牌**：' "手选术语：候选牌"
check "$GLOSSARY" '**候选目标池**：' "手选术语：候选目标池"
check "$GLOSSARY" '**候选索引**：' "手选术语：候选索引"
check "$GLOSSARY" '**自动选中**：' "手选术语：自动选中"
check "$GLOSSARY" '**焦点**：' "手选术语：焦点"
check "$DOC06" '**ADR-012 变更说明（第二次' "牌桌交互重构：ADR-012 第二次变更块"
check "$DOC06" '**自动选中的判据 = 合法组合恰好一组且等于池的全部**' "手选账本：自动选中判据"
check "$DOC06" '**牌桌的合法性只在「候选索引」里问**' "手选账本：合法性只问候选索引"
check "$DOC06" '`tools/sgs_web/static/interaction.js:toggleFocus`（判据命中即填入已选目标）与 `tools/sgs_web/static/interaction.js:selectTarget`（确定态' \
  "手选账本：自动选中落点写在调用方（不是纯判据 autoCombo）"
check "$DOC06" '`autoCombo` 只是**纯判据**，不含这两条行为' \
  "手选账本：点明 autoCombo 不是行为落点"
check "04-AI与交互设计.md" '**手选卡牌 + 手选目标**' "手选：交互原则补手选"
check "04-AI与交互设计.md" '`candidate_index`' "手选：协议表补候选索引"
# 两头钉：D2 的口径是"**保留** legal_actions **并新增** candidate_index"。
# 上一版文档写成"响应体不再逐条内联全部候选"，与 D2 与代码都相反——这条钉住正确说法。
check "$DOC06" '候选改为「内联集合 + 按牌索引」两份一起下发' "手选：ADR 变更块说清两份一起下发（D2）"
check "$DOC06" '`legal_actions` 仍然保留' "手选：ADR 变更块保留 legal_actions"
check "$DOC06" '**候选索引** / **自动选中** / **焦点**（共 5 条）' "手选：连带同步列出 5 条术语"
# 连带同步那句曾把已撤掉的「判定」也列进去（文档宣称了一个不存在的词条）。
check "$DOC06" '**焦点** / **判定**' "手选：连带同步不得宣称已撤掉的「判定」词条" absent
# 这条 absent 只探 GLOSSARY.md，走不了下面那套「只写 开发文档/ 副本」的合成反例；
# 它由 grep 直接判定（术语表里出现 `**判定**：` 即红），不是空转。
check "$GLOSSARY" '**判定**：' "手选：术语表不得有「判定」词条（与判定牌机制撞名）" absent
check "$DOC04" '（合法行动集合，逐条）' "手选：协议表说明两份都在"
check "$DOC04" '`legal_actions` 保留给三处' "手选：协议表说明 legal_actions 的用途"

# 不变量 ③（索引无规则）：`candidate_index` 的**实现体**里不得出现任何规则判定词。
# 由票 00 指定落点：源码文本断言（票 06）+ 代码评审。
RULE_WORDS='distance|range|attack_range|targets_within|color|suit|rank|hp|alive|effective|forbidden'
idx_body="$(sed -n '/^def candidate_index(/,/^def [a-z_]*(/p' "$PROJECTION" | head -n -1)"
if [ -z "$idx_body" ]; then
  echo "FAIL: 取不到 candidate_index 的实现体（源码文本断言失效）"; fail=1
elif printf '%s' "$idx_body" | grep -qE "\b($RULE_WORDS)\b"; then
  echo "FAIL: candidate_index 里出现规则判定词：$(printf '%s' "$idx_body" | grep -nE "\b($RULE_WORDS)\b" | head -3)"
  fail=1
else
  echo "PASS: candidate_index 实现体不含规则判定词（不变量 ③）"
fi

# ===========================================================================
# W6-07（收口）：`06` 的 §4 ADR-013 + §5 四条 W6 账本行 + `04` 的 W6 交互块。
# 依据：`.scratch/w6-skill-pipeline/spec.md` §4.7 / §5.2 / §6；两轴评审的 HARD 1（账本缺行）。
# ===========================================================================
check "$DOC06" 'ADR-013' "W6：ADR-013 进 ADR 表"
check "$DOC06" '**ADR-013 变更说明' "W6：ADR-013 变更块"
check "$DOC06" '可复用 `DeckTopArrange` 规格' "W6：ADR-013 的裁定 = 可复用规格 + 通用界面契约"
check "$DOC06" '`fixed(top, bottom)`' "W6：ADR-013 点名固定切分"
check "$DOC06" '**零步技能的统一 = 只统一执行路径**（W6-01）' "W6 账本：W6-01 零步技能行"
check "$DOC06" '**`牌堆顶排列` = 可复用规格（张数 / 切分）+ `Arrange` 步**（W6-02）' "W6 账本：W6-02 排列类型行"
check "$DOC06" '**排列的规格由接入层投影下发' "W6 账本：W6-03 双行界面行"
check "$DOC06" '**`SEAT_PREFIX` = 接入层单一真源 + 两个被边界允许的副本**（W6-06b）' "W6 账本：W6-06b 前缀真源行"
check "$DOC06" '裁定见本表 **W6-02** 行' "W6 账本：W6-04 行引用 W6-02 行（HARD 1）"
check "$DOC04" '**W6 落地（技能体系收口；W6-01～W6-07 实现，回写自实现）**' "W6：04 的 W6 交互块"
check "$DOC04" '双行面' "W6：04 记录排列的两行界面"
check "$DOC04" '**强制、无取消**' "W6：04 记录排列无取消"
check "$DOC04" '在步骤语言内 19 / 在外 32' "W6：04 记录形态分类 51 / 19 / 32"

# ===========================================================================
# U1-09（收口）：04 的 §4 / §5、06 的 §5 八条 U1 账本行、GLOSSARY 的明置 / 暗置分工。
# 依据：`.scratch/u1-table-foundation/spec.md` 的写回清单；口径以 U1-01～U1-08 的
# 已实现行为为准（不是原型稿）。每条都钉一句“实现里确实存在”的字面串。
# ===========================================================================
check "$DOC04" '**U1 落地（牌桌底座；U1-01～U1-08 实现，回写自实现）**' "U1：04 的 U1 交互块"
check "$DOC04" '左键座位 = 选目标 / 取消目标' "U1：左键选目标"
check "$DOC04" '右键武将块 = 武将详情' "U1：右键详情"
check "$DOC04" '右键装备 / 判定 / 手牌**不动作**' "U1：右键其他区域不动作"
check "$DOC04" '提示条在手牌区正上方' "U1：提示条位置"
check "$DOC04" '所有人类询问共用同一份 lobby 时限' "U1：倒计时统一"
check "$DOC04" '进度条 + 剩余秒' "U1：进度条 + 剩余秒"
check "$DOC04" '**简易（默认）/ 完整重点 / 完整全部**' "U1：事件流三档"
check "$DOC04" '**420×560**' "U1：事件流浮层尺寸"
check "$DOC04" '真视角座位切换 / 上帝视角开关归 U2' "U1：真视角回放归 U2"
check "$DOC04" '回放页的完整记录取' "U1：回放完整记录仍取上帝视角"
check "$DOC04" '回放页取**上帝视角**' "U1：旧『回放页取上帝视角』口径已退役" absent
check "$DOC04" '**U1 展示契约（服务端 / 前端边界；U1-04 / 04b / 05 / 07 落地）**' "U1：04 的 U1 展示契约块"
check "$DOC04" '展示字段只挂在快照' "U1：展示字段只挂只读载体"
check "$DOC04" '43 个牌名 = 32 个标准牌名' "U1：描述全文规模（43 = 32 + 11）"
check "$DOC04" '51 条技能' "U1：描述技能条数"
check "$DOC04" '全知 `viewer=None` 只留给 U2 的' "U1：简易叙事不退化成全知"
check "$DOC04" '本人恒可见' "U1：身份可见性补本人恒可见"
check "$DOC04" 'U1 只在开局把主公的 `identity_visible` 置真' "U1：身份字段只在开局给主公置真"
check "$DOC04" 'session.js:stepPlayback' "U1：04 的旧单文件指代迁到拆分后的脚本"
check "$DOC04" 'app.js' "U1：04 的旧单文件指代已退役" absent
check "$DOC04" '| 身份 | 主公公开；其余死亡时公开 |' "U1：旧身份可见性口径已退役" absent
check "$DOC06" '**U1 牌桌空间 = 16:9 壳、自己在底部、对手按 N 边形均布、座位卡固定尺寸**' "U1 账本：牌桌空间行"
check "$DOC06" '**U1 高亮语义 = 金框行动中 / 约 5px 绿外圈可指定 / 约 4px 绿内圈 + 填充已选 / 悬停浅绿**' "U1 账本：高亮语义行"
check "$DOC06" '**U1 倒计时统一 = 所有人类询问共用 lobby 时限，服务端代答是唯一真源**' "U1 账本：倒计时统一行"
check "$DOC06" '**U1 简易事件流 = 服务端按观察者过滤的叙事；三档共用同一浮层**' "U1 账本：简易事件流行"
check "$DOC06" '**U1 身份明置 / 暗置 = 状态，亮明 = 动作；`Player.identity_visible` 是引擎状态**' "U1 账本：身份明置 / 暗置行"
check "$DOC06" '**U1 详情 = 右键只读模态；被动 / 锁定技只悬停、不动作**' "U1 账本：右键详情行"
check "$DOC06" '**U1 虚拟 / 转化牌只在中央舞台 / 处理区显示产物**' "U1 账本：虚拟 / 转化产物行"
check "$DOC06" '**U1 展示契约由服务端派生，前端只渲染**' "U1 账本：展示契约行"
check "$GLOSSARY" '**明置 / 暗置**是**状态**，**亮明**是**动作**' "U1：术语表状态 / 动作分工"
check "$GLOSSARY" '从**暗置**变为**明置**' "U1：亮明与明置 / 暗置同一组词"
check "$GLOSSARY" '**明置 / 暗置**：' "U1：术语表明置 / 暗置词条"
check "$GLOSSARY" '**亮明**：' "U1：术语表亮明词条"
check "$GLOSSARY" 'identity_visible' "U1：术语表不塞引擎字段" absent

# ===========================================================================
# U2-14（收口）：04 的 U2 交互块、06 的 ADR-014 / ADR-015 与 U2 账本、GLOSSARY 的四个新词条。
# 依据：`.scratch/u2-asking/spec.md` 的 D3 / D5 / D6 / D7 / D8 / D9 / D10 与 01–13 的 `## Answer`。
# 两头钉：新口径逐条 present；被 U2 推翻的 U1 两条交互裁定在 `04` **本文件内** absent
# （06 的 ADR 变更块要复述旧裁定，故不能做全树黑名单）。
# ===========================================================================
check "$DOC04" '**U2 落地（询问呈现 / 牌桌尺寸 / 顶栏；U2-01～U2-13 实现，回写自实现）**' "U2：04 的 U2 交互块"
check "$DOC04" '`SGS · 三国杀`' "U2：页面标题"
check "$DOC04" '牌堆 / 弃牌 / 设置 / 开局 / 牌桌 / 回放' "U2：顶栏右端顺序"
check "$DOC04" 'min(100%, 100vh × 16/9)' "U2：16:9 壳吃满视口"
check "$DOC04" '**左栏**（自上而下）' "U2：询问控件区左栏"
check "$DOC04" '**右栏**：倒计时' "U2：询问控件区右栏"
check "$DOC04" '**操作四键**' "U2：操作四键"
check "$DOC04" '**候选按钮行已删除**' "U2：候选按钮行删除"
check "$DOC04" '**放弃一击即提交**' "U2：放弃一击即提交"
check "$DOC04" '**四类模板**' "U2：四类弹窗模板"
check "$DOC04" '**选择型**' "U2：选择型模板"
check "$DOC04" '**未知区域**' "U2：未知区域模板"
check "$DOC04" '**排列**' "U2：排列模板"
check "$DOC04" '**亮牌**' "U2：亮牌模板"
check "$DOC04" '没有关闭按钮、ESC 无效、点背景不关' "U2：弹窗无关闭出口"
check "$DOC04" '链键按**帧内牌名 + 应答者**' "U2：同链弹窗按帧内牌名 + 应答者共窗"
check "$DOC04" 'chain:${context.name}:${actor}' "U2：链键字面量"
check "$DOC04" '**只读态**' "U2：只读态"
check "$DOC04" '`selectionEnabled()`' "U2：选择入口共用一条判据"
check "$DOC04" '`inert`' "U2：删除 inert"
check "$DOC04" '`pointer-events: none`' "U2：暗化遮罩不拦截指针"
check "$DOC04" '**预发动不是只读态**' "U2：预发动是牌桌表面"
check "$DOC04" '**88×124**' "U2：处理区 / 舞台卡面尺寸"
check "$DOC04" '**20 / 13 / 52 / 60 / 13 / 12**' "U2：自己武将块内容尺寸（U4-06 判定行 48→52）"
check "$DOC04" '**取票 02 的回退**' "U2：对手座位卡取回退"
check "$DOC04" '**210×150**' "U2：对手座位卡回退外形"
check "$DOC04" '228×163' "U2：对手座位卡原尺寸与重叠依据"
check "$DOC04" '27.5%' "U2：底栏 27.5% 不变"
check "$DOC04" '**51 条技能的落点表**' "U2：51 条技能落点表"
check "$DOC04" '| 形态 | 技能 / 牌 | 步骤链 / 询问链 | 表面 | 可放弃 | 超时 |' "U2：落点表列头（表面 / 可放弃 / 超时）"
check "$DOC04" '**遗计**：发动询问仍可 `Pass`' "U2：遗计只留发动询问的 Pass"
check "$DOC04" '超时把剩下的牌交给自己' "U2：遗计超时交给自己"
check "$DOC04" '35 换种 **198**' "U2：遗计金录像 35 换种 198"
check "$DOC04" '**寒冰剑**：规则侧**早已**强制两张' "U2：寒冰剑规则侧早已强制两张"
check "$DOC04" '依次弃置目标的两张牌（手牌 / 装备区）' "U2：寒冰剑逐步文案"
check "$DOC04" '**观星超时 = 前端自动提交当前排列**' "U2：观星超时前端代答"
check "$DOC04" '超时将按当前排列提交' "U2：观星倒计时文案与 D9.3 一致"
check "$DOC04" '`ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS = 2`' "U2：观星代答提前量"
check "$DOC04" '其它任何询问到时限仍然零请求' "U2：非排列询问仍零请求"
check "$DOC04" '**记录在案的偏差（不粉饰）**' "U2：记录在案的偏差段"
check "$DOC04" '确认目标后不可退回' "U2：反间确认目标后不可退回"
check "$DOC04" '周瑜没有手牌时不能发动' "U2：反间无手牌不发动"
check "$DOC04" '**反间花色**：服务端在询问载荷里下发 **`option_labels`**' "U2：反间花色标签由服务端派生"
check "$DOC04" '**五谷的 harvest 状态是派生**' "U2：五谷 harvest 状态派生"
check "$DOC04" '**五谷是生命周期的唯一例外**' "U2：五谷亮牌窗跨无懈窗口持续"
check "$DOC04" '**武将详情是唯一可叠加的检视窗**' "U2：详情是唯一可叠加的检视窗"
check "$DOC04" '简单询问用紧贴提示条的浮动选项行' "U2：旧『浮动选项行』裁定已退役" absent
check "$DOC04" '中央模态' "U2：旧『中央模态』裁定已退役" absent

check "$DOC06" '| ADR-014 |' "U2：ADR-014 入表"
check "$DOC06" '| ADR-015 |' "U2：ADR-015 入表"
check "$DOC06" '**ADR-014 变更说明' "U2：ADR-014 变更块"
check "$DOC06" '**ADR-015 变更说明' "U2：ADR-015 变更块"
check "$DOC06" '推翻 U1 写进' "U2：ADR-014 明写推翻 U1 两条裁定"
check "$DOC06" '**弹窗生命周期（写清楚是因为它替换了"可关闭的中央模态"）**' "U2：ADR 记录弹窗生命周期"
check "$DOC06" '**只读态（替代"阻断 / 非阻断"二分）**' "U2：ADR 记录只读态"
check "$DOC06" '**读数 / finding（来源类型按 §5 账本的三词表逐行标注）**' "U2：ADR 记录读数 / finding"
check "$DOC06" '**唯一例外**' "U2：观星代答是唯一例外"
check "$DOC06" '`ARRANGE_AUTO_SUBMIT_MARGIN_SECONDS = 2`' "U2：ADR 写明 2 秒提前量"
check "$DOC06" '**只发一次**' "U2：ADR 写明只发一次"
check "$DOC06" '**只对排列**' "U2：ADR 写明只对排列生效"
check "$DOC06" '**U2 顶栏 =' "U2 账本：顶栏行"
check "$DOC06" '**U2 询问控件区 =' "U2 账本：控件区行"
check "$DOC06" '**U2 询问弹窗 =' "U2 账本：弹窗模板 / 生命周期行"
check "$DOC06" '**U2 只读态 =' "U2 账本：只读态行"
check "$DOC06" '**U2 尺寸 =' "U2 账本：尺寸 / 回退行"
check "$DOC06" '**U2【遗计】=' "U2 账本：遗计行"
check "$DOC06" '**U2【寒冰剑】=' "U2 账本：寒冰剑行"
check "$DOC06" '**U2 观星超时 =' "U2 账本：观星超时例外行"
check "$DOC06" '**U2 反间花色 =' "U2 账本：反间花色标签行"
check "$DOC06" '**U2 五谷亮牌窗 =' "U2 账本：五谷 harvest 行"
check "$DOC06" '**U2 反间 =' "U2 账本：反间不可退回 / 无手牌不发动行"

check "$GLOSSARY" '**询问控件区**：' "U2 术语：询问控件区"
check "$GLOSSARY" '**询问弹窗**：' "U2 术语：询问弹窗"
check "$GLOSSARY" '**只读态**：' "U2 术语：只读态"
check "$GLOSSARY" '**折叠**：' "U2 术语：折叠"
check "$GLOSSARY" '界面上它是**一击即提交**的' "U2 术语：放弃补界面口径"

# ===========================================================================
# U4-07（收口）：04 的 U4 落地块 + 06 的 U4 账本行 + 尺寸改判（33→36 / 48→52 / 21→20）。
# 依据：.scratch/u4-motion/spec.md 的 D1–D15 与 01–07 的 `## Answer`。
# ===========================================================================
check "$DOC04" '**U4 落地（牌的移动与节奏；U4-01～U4-07 实现，回写自实现）**' "U4：04 的 U4 落地块"
check "$DOC04" '**独立飞行层（D1 / D2 / D3 / D5 / D6）**' "U4：独立飞行层与 D1/D2/D3/D5/D6"
check "$DOC04" 'delay(记录) = base + dur(记录) × (base / 100)' "U4：节奏公式"
check "$DOC04" '**30 / 50 / 100 / 200 / 300**' "U4：五档步长与缺省 100"
check "$DOC04" '**`0.5 × (N + 1)` 秒**' "U4：舞台批量停留 0.5(N+1)"
check "$DOC04" '**阶段 / 回合飘字（D10）**' "U4：阶段 / 回合飘字"
check "$DOC04" '**弃牌堆面板（D11）**' "U4：弃牌堆面板"
check "$DOC04" '对手判定行 **36**、自己 **52**' "U4：判定行 36 / 52"
check "$DOC04" '**20 号 + .01em**' "U4：卡面字号 20 + .01em（U4-07 实机修正）"
check "$DOC04" '牌堆→手牌写「**摸牌**」' "U4：叙事摸牌 / 获得"
check "$DOC04" '**撞车纪律（D12）**' "U4：D12 只加运动、不加光"
check "$DOC04" '**不做（D15）**' "U4：D15 边界"
check "$DOC06" '**U4-01 / U4-03 牌移动 =' "U4 账本：飞行层与舞台停留行"
check "$DOC06" '**U4-02 节奏公式 =' "U4 账本：节奏公式 / 五档 / ini 行"
check "$DOC06" '**U4-04 阶段 / 回合飘字 =' "U4 账本：阶段飘字行"
check "$DOC06" '**U4-05 弃牌堆面板 =' "U4 账本：弃牌堆面板行"
check "$DOC06" '**U4-06 / 06b / 07 文案与布局 =' "U4 账本：文案与布局行"


# ===========================================================================
# M5-09b（军争收口）：06 的 §1 / §4 / §5、03 / 04 / 05、GLOSSARY 写回 + 06:M5 白名单。
# 依据：.scratch/m5-military-expansion/spec.md D15 / §9 与 01a–09c 的 `## Answer`；
# 每条都钉一句实现里确实存在的字面串（测试名另由测试运行器与 test_writeback_landing 核）。
# ===========================================================================
check "$DOC06" '### M5 军争篇' "M5：里程碑节标题"
check "$DOC06" '**52 张军争牌**' "M5：范围 = 52 张军争牌"
check "$DOC06" '**A1 牌名覆盖 + 牌堆分布**' "M5：A1 判据"
check "$DOC06" '**A2 端到端**' "M5：A2 判据"
check "$DOC06" '**A3 回归 / 不变量**' "M5：A3 判据"
check "$DOC06" '**默认档位 `standard_108`**' "M5：默认档位"
check "$DOC06" '`standard_ex_160` 显式选择' "M5：军争档显式选择"
check "$DOC06" '**ADR-008 改判（M5 spec D15）**' "M5：§1 的 ADR-008 改判"
check "$DOC06" '**移出 M5，改判界限突破**' "M5：ADR-008 表行改判"
check "$DOC06" '**M5 只保留 M3 已建的字段与 per-instance "已用"键**' "M5：ADR-008 变更块的口径"
check "$DOC06" '**连环传导 = 引擎规则（不是 `Timing` / 技能钩子）**' "M5 账本：连环传导行"
check "$DOC06" '**铁索连环 1–2 目标 = 新 `TargetRule.min_targets` / `max_targets`**' "M5 账本：铁索 1–2 目标行"
check "$DOC06" '**重铸 = 独立 `Reforge` Action（不是 `UseCard` 变体）**' "M5 账本：重铸行"
check "$DOC06" '**火攻：目标须有手牌（含自己）' "M5 账本：火攻亮牌行"
check "$DOC06" '**【酒】计数按游戏回合末清理**' "M5 账本：酒计数回合末行"
check "$DOC06" '**【杀】族判据 = `effects.is_slash(behavior)`' "M5 账本：杀族判据行"
check "$DOC06" '**接入层不泄露 = `visible_record(record, viewer=…)` 只裁 `card_move` 的 `cards`**' "M5 账本：不泄露行"
check "$DOC06" '**机制三层 / 机制族的口径 = 牌层 / 引擎层 / 技能层；收口评审决定不新立 ADR**' "M5 账本：三层口径行"
check "$DOC03" '里程碑口径见 `06` §M5' "M5：里程碑白名单 06:M5 的真实交叉引用"
check "$DOC03" '**43 个 `CardType`**' "M5：内容包 43 个牌名"
check "$DOC03" '`standard_ex_160`（默认）/ `standard_108`（显式可选）' "M5：03 的两个档位"
check "$DOC03" '**牌型与属性不是一回事**' "M5：属性 vs 牌型"
check "$DOC03" '因此 `CardRef` 仍无' "M5：CardRef 无属性字段"
check "$DOC03" '`FIRE_SLASH = 5`' "M5：虚拟牌命名空间"
check "$DOC03" '**108 / base=109 → 7、160 / base=161 → 6、' "M5：来源上限随牌堆收窄"
check "$DOC03" '**青釭剑越过防具**' "M5：青釭剑越过防具"
check "$DOC04" '**M5 落地（军争交互' "M5：04 的军争交互块"
check "$DOC04" '**火攻**：目标只出现**有手牌**的角色' "M5：火攻亮牌交互"
check "$DOC04" '**铁索 1–2 目标**' "M5：铁索 1–2 目标交互"
check "$DOC04" '**重铸**：入口的唯一判据' "M5：重铸交互"
check "$DOC04" '**酒**：出牌阶段点【酒】' "M5：酒交互"
check "$DOC04" '伤害飘字**火红 / 雷蓝**' "M5：新状态显示"
check "$DOC04" '**四条构造局面**' "M5：AI 四取舍"
check "$DOC05" 'slug **48–55**' "M5：金录像 48–55"
check "$DOC05" '49.67 MiB' "M5：体积读数"
check "$DOC05" '**8 个固定 160 种子 136–143**' "M5：全 AI 种子批"
check "$DOC05" '**固定 tape**' "M5：固定 tape"
check "$GLOSSARY" '**属性伤害**：' "M5 术语：属性伤害"
check "$GLOSSARY" '**连环状态**：' "M5 术语：连环状态"
check "$GLOSSARY" '**横置**：' "M5 术语：横置"
check "$GLOSSARY" '**重置**：' "M5 术语：重置"
check "$GLOSSARY" '**重铸**：' "M5 术语：重铸"
check "$GLOSSARY" '**传导**：' "M5 术语：传导"
check "$GLOSSARY" 'M6 界限突破起落**双轴**' "M6 术语：手牌上限双轴"
check "$GLOSSARY" '临时改动无来源、留作 M5' "M5 术语：旧『留作 M5』已退役" absent
check "$GLOSSARY" '限定技 / 觉醒技在 M6 界限突破起有真实载体' "M6 术语：限定 / 觉醒有载体"
check "$GLOSSARY" '本项目到 M5 才有载体' "M5 术语：旧『到 M5 才有载体』已退役" absent

# ===========================================================================
# M6 收口（界限突破）：里程碑段 / 裁剪行 / ADR-006 与 ADR-008 / 八条里程碑账本行、
# 数据模型 / 技能类型 / 内容包、装备四槽与轮次、非目标清单、三条新术语。
# 依据：.scratch/m6-boundary-breakthrough/issues/21-docs-writeback.md 与 spec.md 的写回清单。
# 每条都钉一句实现里确实存在的字面串（测试名另由 test_writeback_landing 核）。
# ===========================================================================
check "$DOC06" '### M6 界限突破' "M6：里程碑节标题"
check "$DOC06" '**界标准 29 名**' "M6：范围 = 界标准 29 名"
check "$DOC06" '**P0 补底（票 01–03）**' "M6：三期 P0"
check "$DOC06" '**P1 立地基（票 04–13）**' "M6：三期 P1"
check "$DOC06" '**P2 落满（票 14–20）**' "M6：三期 P2"
check "$DOC06" '**A1 武将覆盖 + 数据加载**' "M6：A1 判据"
check "$DOC06" '**A2 端到端**' "M6：A2 判据"
check "$DOC06" '**A3 回归 / 不变量**' "M6：A3 判据"
check "$DOC06" '**默认将池 = 标准 + 界版启用并集**' "M6：默认混合池口径"
check "$DOC06" '| 界限突破 | ⏳ M6 |' "M6：裁剪表界限突破行改判"
check "$DOC06" '| ADR-006 |' "M6：ADR-006 行仍在"
check "$DOC06" '**M6 收口还清三笔欠账**' "M6：ADR-008 行改判"
check "$DOC06" '**ADR-008 变更说明（依据 R1-Q4；M5 spec D15 再次改判；M6 收口还清' "M6：ADR-008 变更块改判"
check "$DOC06" '**技能三态 = 获得 / 失去 / 失效是三种状态，解析顺序固定**' "M6 账本：技能三态行"
check "$DOC06" '**限定技 = 整局一次的 per-instance 位' "M6 账本：限定技行"
check "$DOC06" '**【咆哮】②"下一次" = 触发后的第一个【杀】伤害事件**' "M6 账本：咆哮下一次行"
check "$DOC06" '**手牌上限 = 双轴：上限修正链 + 逐牌计数排除**' "M6 账本：双轴行"
check "$DOC06" '**标签 = 牌上的持久事实（区域无关）+ 类型登记表**' "M6 账本：标签行"
check "$DOC06" '**武将牌上的牌 = 真区域，按（座位, 技能实例）彼此独立**' "M6 账本：武将牌上的牌区行"
check "$DOC06" '**否定 = 四层、各自实现、只共用一张审计清单**' "M6 账本：否定四层行"
check "$DOC06" '**真名配将 = 两段抽样（真名 → 版本）' "M6 账本：真名配将行"
check "$DOC06" '**【集智】的「此牌」= 集智摸的那一张**' "M6 账本：集智读法行"
check "$DOC06" '**【奇才】② 的「宝物牌」半句无载体**' "M6 账本：奇才宝物半句行"
check "$DOC06" '**【博图】的 X = 存活角色数且至多 3' "M6 账本：轮次 / 额外回合行"
check "$DOC03" 'M6 落地注（界限突破 = 纯武将扩展' "M6：卡牌数据模型落地注"
check "$DOC03" '**宝物槽位自 M6 收口起不启用**' "M6：卡牌数据模型不再有宝物"
check "$DOC03" '| 限定技 | ✅ **落地（M6）** |' "M6：限定技落载体"
check "$DOC03" '| 觉醒技 | ✅ **落地（M6）** |' "M6：觉醒技落载体"
check "$DOC03" '**「界标准」29 名界武将**' "M6：内容包 = 界标准 29 名"
check "$DOC03" 'M6 内容包与版本（界限突破 = 纯武将扩展' "M6：内容包与版本注"
check "$DOC02" '**四槽**' "M6：装备区退回四槽"
check "$DOC02" '### 2.6 轮次与额外回合（M6 新增）' "M6：轮次小节"
check "$DOC02" '**额外回合**用**显式待执行栈**' "M6：额外回合栈"
check "$DOC01" '**后续里程碑**：国战' "M6：非目标清单"
check "$DOC01" '**界限突破里不做的两块**' "M6：非目标（宝物 / 2014 口径）"
check "$DOC01" '标准版 **25 名**（M6 P0 补底后）' "M6：武将范围 25 + 29"
check "$GLOSSARY" '**轮次**：' "M6 术语：轮次"
check "$GLOSSARY" '**额外回合**：' "M6 术语：额外回合"
check "$GLOSSARY" '**武将牌上的牌**：' "M6 术语：武将牌上的牌"
check "$GLOSSARY" '放置类技能必须声明' "M6 术语：武将牌上的牌只留定义（三项声明归账本）" absent
check "$DOC06" '放置类技能必须在数据里显式声明**可见性 / 归还时机 / 附加效果**三项' "M6 账本：武将牌上的牌三项声明（术语表只留定义）"
check "$GLOSSARY" '留作界限突破' "M6 术语：旧『手牌上限留作界限突破』已退役" absent

# ===========================================================================
# M7 票 32（内奸行从常量换成局面函数）：AI 适配契约 §3.2 的**第四类先例**。
# 口径同 M5 / M6 块：只钉"那句口径还在"（删掉前半句、或把它改回"读法变了"就判红）；
# 公式 / 数值表 / 代码落点分别由 tests/test_heuristic_ai.py 的票 32 那一节核。
# 文件路径走 `../docs/...`（同 GLOSSARY 的写法，`check` 的相对根是 开发文档/）。
# ===========================================================================
check "../docs/agents/ai-adaptation.md" '**第四类先例：档不变、取值从常量变成局面函数**' \
  "票 32：§3.2 的第四类先例（内奸行 = 局面函数）"
check "../docs/agents/ai-adaptation.md" '_identity_relation` 的 `mine == _RENEGADE` 分支**不查表**' \
  "票 32：§3.2 点名读它的那一处（_identity_relation 的内奸分支）"

# ===========================================================================
# M7 票 30（文档写回）：里程碑段 / 三条 ADR / GLOSSARY 新节 / `docs/agents` 两处登记，
# 以及票 25 交回的 `frontend-map` 四行。口径同 M5 / M6 块：只钉"那句口径还在"（改回旧说法、
# 删掉结论句就判红）；断言 / 数值 / 代码落点由 spec §Acceptance 的 A1–A9 与各自的测试函数核。
# `MILESTONE_WHITELIST` 的 06:M7 条消费者 = 下面那条 ai-adaptation 的里程碑交叉引用
# （覆盖元断言防死条目：白名单加一条就必须真的有人引用它）。
# 文件路径走 `../docs/...`（同 GLOSSARY 的写法，`check` 的相对根是 开发文档/）。
# ===========================================================================
check "$DOC06" '### M7 剧本模式' "M7：里程碑节标题"
check "$DOC06" '**剧本模式 = PvE 肉鸽闯关 + 剧本编辑器**' "M7：范围"
check "$DOC06" '**P0 PvE 引擎账（票 07–13 / 票 32）**' "M7：分期 P0"
check "$DOC06" '**P1 剧本数据层（票 14–15）**' "M7：分期 P1"
check "$DOC06" '**P2 运行状态机与存档（票 16–19）**' "M7：分期 P2"
check "$DOC06" '**P3 前端（票 20–25）**' "M7：分期 P3"
check "$DOC06" '**P4 技能与内容（票 26–28）**' "M7：分期 P4"
check "$DOC06" '**P5 收口（票 29–31）**' "M7：分期 P5"
check "$DOC06" '**A1 端到端一局（真 HTTP，含退出 → 继续）+ 不泄露**' "M7：A1 判据"
check "$DOC06" '**A2 可复现与确定性 + AI 批测**' "M7：A2 判据"
check "$DOC06" '**A3 金录像重基线与体积账 + 成长层 / 编辑器 / 存档三组构造断言**' "M7：A3 判据"
check "$DOC06" '**随机地图作废**' "M7：已裁定细化（随机地图作废）"
check "$DOC06" '**编辑器进范围**' "M7：已裁定细化（编辑器进范围）"
check "$DOC06" '**战斗界面零新增**' "M7：已裁定细化（战斗零新增）"
check "$DOC06" '**header v3 + 一次授权重基线**' "M7：注意项（header v3 与一次授权重基线）"
check "$DOC06" '**座位数不再是模式判据——人数由规则决定**' "M7：注意项（人数不是模式判据）"
check "$DOC06" 'M5 / M6 / M7 已完成' "M7：『后续（非 MVP）』那句已改齐"
check "$DOC06" '| 剧本模式 | ⏳ M7 | **PvE 肉鸽闯关 + 剧本编辑器**' "M7：§2 MVP 裁剪表登记剧本模式"
check "$DOC06" '| ADR-026 |' "M7：ADR-026 行（PvE 模式账）"
check "$DOC06" '| ADR-027 |' "M7：ADR-027 行（剧本路线与编辑器范围）"
check "$DOC06" '| ADR-028 |' "M7：ADR-028 行（剧本存档）"
check "$DOC06" '**`Mode.PVE` 成为第三种模式**' "M7/ADR-026：第三种模式"
check "$DOC06" '**`mode` 显式化**' "M7/ADR-026：mode 显式化"
check "$DOC06" '**60 条金录像一次授权重基线**' "M7/ADR-026：重基线一次授权"
check "$DOC06" '**身份全公开**' "M7/ADR-026：PvE 身份全公开"
check "$DOC06" '**人数不是模式判据，规则才是**' "M7/ADR-026：人数不是模式判据"
check "$DOC06" '**推翻地图 D2 的「每层随机生成地图」**' "M7/ADR-027：推翻随机地图"
check "$DOC06" '**边只许 `col` 增大**' "M7/ADR-027：边只许 col 增大"
check "$DOC06" '**固定对手 = 随机池为空的模板**' "M7/ADR-027：固定对手 = 空池模板"
check "$DOC06" '**编辑器与棋盘共用同一份节点图渲染器**' "M7/ADR-027：共用渲染器"
check "$DOC06" '**节点 = 一个事务**' "M7/ADR-028：节点 = 一个事务"
check "$DOC06" '**两次 rename + `.bak`**' "M7/ADR-028：两次 rename + .bak"
check "$DOC06" '**坏档不静默**' "M7/ADR-028：坏档不静默"
check "$DOC06" '`run_id` + `revision` **乐观锁**' "M7/ADR-028：run_id + revision 乐观锁"
check "$DOC06" '**纯函数住 `src/sgs/script/`**' "M7/ADR-028：规则纯函数落点"
check "$DOC06" '分层随机生成地图' "M7：旧说法『分层随机生成地图』已退役" absent
check "$DOC06" '剧本编辑器不在 v1 范围' "M7：旧说法『剧本编辑器不在 v1 范围』已退役" absent
check "$GLOSSARY" '## 剧本模式' "M7 术语：新节『剧本模式』"
check "$GLOSSARY" '**剧本**：' "M7 术语：剧本"
check "$GLOSSARY" '**大节**：' "M7 术语：大节"
check "$GLOSSARY" '**问号房**：' "M7 术语：问号房"
check "$GLOSSARY" '**剧本标签**：' "M7 术语：剧本标签（与牌上的『标签』区分）"
check "$GLOSSARY" '**敌人模板**：' "M7 术语：敌人模板"
check "$GLOSSARY" '**全局副本技能**：' "M7 术语：全局副本技能"
check "$GLOSSARY" '**技能背包**：' "M7 术语：技能背包"
check "$GLOSSARY" '**出战槽**：' "M7 术语：出战槽"
check "$GLOSSARY" '**价值表**：' "M7 术语：价值表"
check "$GLOSSARY" '**剧本存档**：' "M7 术语：剧本存档"
check "$GLOSSARY" '**坏档**：' "M7 术语：坏档"
check "$GLOSSARY" '**节点事务**：' "M7 术语：节点事务"
check "$GLOSSARY" '**「大层」统一为「大节」**' "M7 术语纪律：大层 → 大节"
check "$GLOSSARY" '**剧本存档**与**录像**互指' "M7 术语：剧本存档 ↔ 录像 互指"
check "$GLOSSARY" '_Avoid_: 录像、存档文件' "M7 术语：剧本存档的 _Avoid_ 列了录像"
check "$GLOSSARY" '**大层**：' "M7 术语：『大层』不立词条" absent
check "$GLOSSARY" '**小节**：' "M7 术语：『小节』这一层不存在" absent
check "../docs/agents/ai-adaptation.md" '| `PVE` |' "M7：§3.3 Mode 表的 PvE 行"
check "../docs/agents/ai-adaptation.md" '**PvE 开局全部身份公开**' "M7：§3.3 PvE 行的关系格理由"
check "../docs/agents/ai-adaptation.md" '`06` §M7' "M7：里程碑白名单 06:M7 的真实交叉引用"
check "../docs/agents/ai-versions.md" '| PvE 批测带 | `9000..9031`（32 局） |' "M7：§3 种子台账登记 9000–9031"
check "../docs/agents/ai-versions.md" '判决 / 趋势 / 实机派生批**主动跳过**这条带' "M7：PvE 带与其它带互斥的纪律句"
check "../docs/agents/frontend-map.md" '| `script-lobby.js` |' "M7/票 25：frontend-map 登记 script-lobby.js"
check "../docs/agents/frontend-map.md" '| `script-board.js` |' "M7/票 25：frontend-map 登记 script-board.js"
check "../docs/agents/frontend-map.md" '| `script-loadout.js` |' "M7/票 25：frontend-map 登记 script-loadout.js"
check "../docs/agents/frontend-map.md" '| `script-editor.js` |' "M7/票 25：frontend-map 登记 script-editor.js"

# 位置判据（spec 明文「在 M6 与『后续（非 MVP）』之间」「放『身份与模式』之后」）：
# 纯存在性 grep 挡不住"加到文件末尾"，故比一次标题行号。
section_line() { grep -n "$2" "$1" 2>/dev/null | head -1 | cut -d: -f1 || true; }
m6_at="$(section_line "$DOC_DIR/$DOC06" '^### M6 界限突破$')"
m7_at="$(section_line "$DOC_DIR/$DOC06" '^### M7 剧本模式$')"
tail_at="$(section_line "$DOC_DIR/$DOC06" '^### 后续（非 MVP）$')"
id_at="$(section_line "$DOC_DIR/$GLOSSARY" '^## 身份与模式$')"
script_at="$(section_line "$DOC_DIR/$GLOSSARY" '^## 剧本模式$')"
if [ -n "$m6_at" ] && [ -n "$m7_at" ] && [ -n "$tail_at" ] \
   && [ "$m6_at" -lt "$m7_at" ] && [ "$m7_at" -lt "$tail_at" ]; then
  echo "PASS: 06 的『M7 剧本模式』段在 M6 与『后续（非 MVP）』之间"
else
  echo "FAIL: 06 的『M7 剧本模式』段不在 M6 与『后续（非 MVP）』之间（M6=$m6_at M7=$m7_at 后续=$tail_at）"
  fail=1
fi
if [ -n "$id_at" ] && [ -n "$script_at" ] && [ "$id_at" -lt "$script_at" ]; then
  echo "PASS: GLOSSARY 的『剧本模式』节在『身份与模式』之后"
else
  echo "FAIL: GLOSSARY 的『剧本模式』节不在『身份与模式』之后（身份与模式=$id_at 剧本模式=$script_at）"
  fail=1
fi

# ===========================================================================
# 回写纪律（票 11）：两头钉 —— 每条回写同时断言「新串出现」与「退役旧串不出现」。
# 黑名单来自 spec 的「机械断言的形态」节；旧串在**开发文档/ 全六份**里都不得出现。
# 覆盖元断言 + 合成反例照 tests/test_timing.py 的「术语表计数纪律」姿态：
#   ① 每条声明都必须在**真实文档**里匹配得上（文件不存在 = 空转，直接判红）；
#   ② 把任一旧串临时写回副本，同一条 absent 断言**必须变红**。
# ===========================================================================

# 每条 = "文件|字面串|描述"。
WRITEBACK_NEW=(
  '06-里程碑与风险.md|判定阶段进行判定之前的 `RESOLVE_BEFORE_EFFECT`|ADR-001 改判 B'
  '06-里程碑与风险.md|**程序化约定**——官方无一手条文|新节三类来源：程序化约定'
  '06-里程碑与风险.md|**偏离一手**——有官方明文|新节三类来源：偏离一手'
  '06-里程碑与风险.md|**无一手源**——本机没有一手源|新节三类来源：无一手源'
  '02-规则引擎设计.md|priority_class{HERO, EQUIPMENT,|§3.5(3) 优先级枚举'
  '02-规则引擎设计.md|player_count == 2 ⇒ 无身份局|§8 模式由座位数派生'
  '03-数据模型与技能描述.md|SkillDef{skill_id, locked, carrier, hooks, modifiers}|§4 SkillDef 五元组'
  '03-数据模型与技能描述.md|sgs.effects.OPS|§5 op 注册表'
  '05-测试与验证策略.md|54 dispatch 白名单 / 11 空日志 / 18 枚举位|M3 三分区口径'
  '05-测试与验证策略.md|100 局 / 120 s|M2 fuzz 预算'
  '01-总体设计.md|只读依赖环 `data → effects → state → data`|§5 data 只读依赖环'
  '04-AI与交互设计.md|响应窗口是“收集式”|§1 无懈窗口收集式语义'
  '../GLOSSARY.md|**标识符冻结**：|术语表：标识符冻结纪律'
  '03-数据模型与技能描述.md|技能定义 / 实例 / 派发的冻结面|M3 冻结面提拔'
  '03-数据模型与技能描述.md|跨座位注入是合法用法|M3 冻结面约定'
  '03-数据模型与技能描述.md|限定技 / 觉醒技**改判界限突破**|M3 限定 / 觉醒改判（M5 再改判界限突破）'
  '04-AI与交互设计.md|武将牌 / 势力|M3 武将牌与势力公开'
  '04-AI与交互设计.md|改判 M4|M3 超时条款改判'
  '05-测试与验证策略.md|M3 登记为无载体、不建机制|M3 同一时点多技能登记'
  '06-里程碑与风险.md|阶段体等价|M3 账本增行：阶段体等价'
  '06-里程碑与风险.md|拼点 / 翻面 / 横置 / 标记零载体|M3 账本增行：零载体枚举位'
)

WRITEBACK_OLD=(
  '06-里程碑与风险.md|配置留开关|旧 ADR-001 的配置开关说法'
  '06-里程碑与风险.md|A 方案并留开关|旧风险表的 A 方案说法'
  '01-总体设计.md|存疑点开关|旧 §8 的存疑点开关条目'
  '05-测试与验证策略.md|200 局 / 30 s|旧 fuzz 预算'
  '05-测试与验证策略.md|47 dispatch 白名单|旧三分区计数'
  '01-总体设计.md|（MVP 首期 5 人）|旧人数口径'
  '05-测试与验证策略.md|判定阶段空过|旧回合环口径'
  '06-里程碑与风险.md|属性一并保留|旧 ADR-003 社区读法'
  '06-里程碑与风险.md|保留原牌属性|旧 ADR-003 结论'
  '06-里程碑与风险.md|10 武器|从未存在的武器计数表述'
  '03-数据模型与技能描述.md|限定技 / 觉醒技**归 M3**|旧 §6 限定 / 觉醒归 M3'
  '03-数据模型与技能描述.md|❌ 归 M3|旧 §6 表格归 M3'
  '03-数据模型与技能描述.md|主公技在 M2 **不可发动**|旧 §6 主公技不可发动'
  '04-AI与交互设计.md|超时则由引擎按|旧 §3.4 超时条款'
  '06-里程碑与风险.md|**焦点** / **判定**|手选：连带同步曾宣称已撤掉的「判定」词条'
  '06-里程碑与风险.md|宝物槽随界限突破一并延后，M2 预留不启用|旧 ADR-006 的宝物随界限突破说法'
  '03-数据模型与技能描述.md|进攻马（−1 坐骑）/ 宝物|旧 §2 五槽全名'
  '03-数据模型与技能描述.md|五槽全名|旧 §2 五槽说法'
  '01-总体设计.md|**宝物槽位**随界限突破|旧 §8 的宝物随界限突破说法'
  '01-总体设计.md|军争篇、界限突破、国战、暗置/明置（首期不做）|旧非目标清单'
  '06-里程碑与风险.md|线上 / 实体差异大，先做数据不做核心|旧裁剪表界限突破行的理由'
  '03-数据模型与技能描述.md|界武将 + 木牛流马（宝物）|旧内容包表的界限突破行'
  '03-数据模型与技能描述.md|装备区增加宝物槽位|旧内容包表的引擎影响'
)

writeback_check_claim() { # $1="文件|字面串|描述" $2=present|absent
  local file literal desc
  IFS='|' read -r file literal desc <<< "$1"
  check "$file" "$literal" "$desc" "$2"
}

for claim in "${WRITEBACK_NEW[@]}"; do writeback_check_claim "$claim" present; done
for claim in "${WRITEBACK_OLD[@]}"; do writeback_check_claim "$claim" absent; done

# 覆盖元断言：每条声明的目标文件必须真实存在（否则 grep 落空 ⇒ absent 空转也算通过）。
for claim in "${WRITEBACK_NEW[@]}" "${WRITEBACK_OLD[@]}"; do
  IFS='|' read -r file literal desc <<< "$claim"
  if [ ! -f "$DOC_DIR/$file" ]; then
    echo "FAIL: 回写纪律声明指向不存在的文档（$desc）：$file"
    fail=1
  fi
done
# 黑名单只许指向 `开发文档/` 内的文件：合成反例会把字面串写进副本，
# 指向 `..` 的目标（如 GLOSSARY）会**改到真实文件**——这是必须挡住的路径逃逸。
for claim in "${WRITEBACK_OLD[@]}"; do
  IFS='|' read -r file literal desc <<< "$claim"
  case "$file" in
    *..*) echo "FAIL: 回写纪律黑名单不得指向文档目录之外：$file"; fail=1;;
  esac
done
if [ "${#WRITEBACK_OLD[@]}" -lt 10 ]; then
  echo "FAIL: 回写纪律黑名单少于 10 条（覆盖元断言）"
  fail=1
fi

# 合成反例：把任一旧串临时写回**副本**，相同的 absent 断言必须变红。
writeback_absent_goes_red() { # $1=文件 $2=字面串；0 = 确实变红
  local probe out
  case "$1" in *..*) return 1;; esac   # 双保险：绝不写 `开发文档/` 之外
  probe="$(probe_mktemp)" || return 1
  if ! cp "$DOC_DIR/$1" "$probe/$1" 2>/dev/null; then
    rm -rf "$probe"
    return 1
  fi
  printf '\n%s\n' "$2" >> "$probe/$1"
  out="$(DOC_DIR="$probe" check "$1" "$2" "合成反例" absent 2>&1 || true)"
  rm -rf "$probe"
  case "$out" in *FAIL*) return 0;; *) return 1;; esac
}

REPO_TREE_BEFORE="$(repo_tree_snapshot)"
for claim in "${WRITEBACK_OLD[@]}"; do
  IFS='|' read -r file literal desc <<< "$claim"
  if ! writeback_absent_goes_red "$file" "$literal"; then
    echo "FAIL: 合成反例未变红：把『$literal』写回 $file 后 absent 断言仍通过"
    fail=1
  fi
done

# ===========================================================================
# 票 01（retro-m2doc）：两类文档漂移的确定性检查。
#   ① 交叉引用标题锚定：引用写成 `NN` §N「标题」——解析该文档必须存在 `## N.` 标题、
#      且标题文本包含所引「标题」串。裸 `NN` §N 会随「插入一节」静默错位，一律判红；
#      `§N.M` 子节与 `§M<数字>` 里程碑两种**合理形态**显式列白名单，未登记即红（不静默放过）。
#   ② 退役串全树 absent：在既有 per-file 断言之外，对 开发文档/*.md + GLOSSARY.md
#      + 参考资料/三国杀详细规则.txt 再扫一遍（「另一份文档」漏网也挡得住）。
# 两条都带覆盖元断言 + 合成反例，姿态同上面的回写纪律段。
# 语法边界：本扫描只认 `NN` §N（NN = 01–06 的文档号）。不带文档号的裸 `§N` 是票内小节
# 自引用或本地指针（如「票 14 §4.2」「依据研究 §5.3」），不属该语法，故不在此检查。
# 注意：本段自身会被扫描，故注释里不写 `NN` §N 的字面示例（用 `NN` / 「标题」这类占位）。
# ===========================================================================

# 文档号 → 文件名（标题锚定的解析目标）。用 case 而非 declare -A：脚本保持 bash 3.2 可跑。
doc_file_for_num() {
  case "$1" in
    01) echo "01-总体设计.md" ;;
    02) echo "02-规则引擎设计.md" ;;
    03) echo "03-数据模型与技能描述.md" ;;
    04) echo "04-AI与交互设计.md" ;;
    05) echo "05-测试与验证策略.md" ;;
    06) echo "06-里程碑与风险.md" ;;
    *) return 1 ;;
  esac
}

# 白名单 = 「合理但不能标题锚定」的形态，以 `|键|` 定界串存整键（bash 3.2 无关联数组）。
# 键 = 文档号:子节号 / 文档号:里程碑。每条都必须真的被命中（死条目即判红）。
# 04:3.2 = W4-4 的落账行引用「AI 分层设计」的启发式层（预发动落地块住那一子节）。
# huo-wolong-yanliang 票 01 / 02：账本 §5 第一次分出**按武将分组的子节**（§5.1 火包·OL
# 卧龙诸葛、§5.2 火包·OL 颜良文丑），代码与票面开始引用这两个子节号 ⇒ 登记它们。
# shan-baozuoci 票 01：`readings.md` 的「版本权威」段把「失去技能的清理」（§5.13）立成
# 2018 校订先例 ⇒ 登记该子节号。子节标题带「」与全角标点，锚定形态读不动，故走白名单。
# shiji-zhi-luotong-chenzhen 票 01：【勤政】的实现注释引用账本 §5.20（骆统那节）⇒ 登记。
# m7-script-mode 票 30：M7 的里程碑段第一次被**跨文件**引用（`ai-adaptation.md` §3.3 的 PvE
# 行点名"模式账见里程碑段"）⇒ 登记 06:M7；该条由本文件的 M7 票 30 块消费（防死条目）。
# yijiang-2011-chengong-masu 票 01 / 02：账本 §5.34（陈宫 / 马谡四行措辞）被英雄测试的
# 顺序断言点名（"制蛮与寒冰剑同档"那条的 docstring 指回 §5.34）⇒ 登记该子节号。
# shan-caiwenji 票 02：附随技能只随源头存亡的裁定住账本 §5.70，`shapes.md` /
# `shapes-registry.md` 的附随技能条点名它 ⇒ 登记该子节号。
SUBSECTION_WHITELIST="|01:1.2|02:2.2|02:2.5|02:3.3|02:3.5|04:3.2|06:5.1|06:5.2|06:5.13|06:5.20|06:5.34|06:5.53|06:5.67|06:5.70|06:5.86|"
MILESTONE_WHITELIST="|06:M1|06:M2|06:M3|06:M4|06:M5|06:M6|06:M7|"

# 绊线（tripwire）：锚定引用数塌到阈值以下即判红——它防的是「扫描失效 ⇒ 空转通过」，
# 不是覆盖目标；引用真的退役时随盘点下调。
ANCHOR_TRIPWIRE=20

# 引用扫描范围：承载「文档 §节」引用的仓库文本（不含 gitignored 的 .scratch/，任何 clone 都可跑）。
REF_FILES=()
while IFS= read -r f; do REF_FILES+=("$f"); done < <(
  find "$PWD/开发文档" "$PWD/docs" "$PWD/tests" "$PWD/src" -type f \
    \( -name '*.md' -o -name '*.py' -o -name '*.sh' \) -print 2>/dev/null | sort
  printf '%s\n' "$PWD/GLOSSARY.md" "$PWD/AGENTS.md" "$PWD/CODING_STANDARDS.md"
)

# 探针统一判定：输出里出现 FAIL 即「确实变红」。
output_has_fail() { case "$1" in *FAIL*) return 0;; *) return 1;; esac; }

scan_doc_refs() { # 标题锚定扫描；返回 1 = 有错
  local errors=0 anchored_total=0
  local f entry lineno line rest before after doc sec anchor docfile heading key trimmed
  local seen_sub="|" seen_mile="|"

  for f in "${REF_FILES[@]}"; do
    [ -f "$f" ] || continue
    while IFS= read -r entry; do
      lineno="${entry%%:*}"
      line="${entry#*:}"
      rest="$line"
      while [[ "$rest" =~ (0[1-6])\`?[[:space:]]*§[[:space:]]*([0-9]+|[A-Za-z][0-9]*) ]]; do
        doc="${BASH_REMATCH[1]}"
        sec="${BASH_REMATCH[2]}"
        local match="${BASH_REMATCH[0]}"
        # bash 不给匹配偏移：用字面串把 rest 切成 before / after（首次出现处）。
        before="${rest%%"$match"*}"
        after="${rest#"$before"}"
        after="${after#"$match"}"
        rest="$after"
        # 票号引用（票 NN 的 §M）不是文档交叉引用。
        # 这里用 glob + 参数展开而非 `=~`：C/POSIX locale 下多字节 `=~` 会失配（假红）。
        trimmed="$before"
        while [[ "$trimmed" == *[[:space:]] ]]; do trimmed="${trimmed%?}"; done
        if [[ "$trimmed" == *"票" ]]; then continue; fi
        if [[ "$sec" =~ ^[A-Za-z] ]]; then
          key="$doc:$sec"; seen_mile="$seen_mile$key|"
          if [[ "$MILESTONE_WHITELIST" != *"|$key|"* ]]; then
            echo "FAIL: 未登记的里程碑形态引用 \`$doc\`（§${sec}）（${f#"$PWD"/}:$lineno）"
            errors=$((errors+1))
          fi
          continue
        fi
        if [[ "$after" == .* ]]; then
          key="$doc:$sec"
          if [[ "$after" =~ ^\.([0-9]+) ]]; then key="$doc:$sec.${BASH_REMATCH[1]}"; fi
          seen_sub="$seen_sub$key|"
          if [[ "$SUBSECTION_WHITELIST" != *"|$key|"* ]]; then
            echo "FAIL: 未登记的子节形态引用 \`$doc\`（§${key#*:}）（${f#"$PWD"/}:$lineno）"
            errors=$((errors+1))
          fi
          continue
        fi
        # 标题锚定：`NN` §N「标题」。同样用 glob + 参数展开，避免 C locale 下多字节 `=~` 失配。
        if [[ "$after" == "「"* ]]; then
          if [[ "$after" != *"」"* ]]; then
            echo "FAIL: 锚点未闭合（缺 」）：\`$doc\`（§$sec）（${f#"$PWD"/}:$lineno）"
            errors=$((errors+1))
            continue
          fi
          anchor="${after#「}"
          anchor="${anchor%%」*}"
          anchored_total=$((anchored_total+1))
          if ! docfile="$(doc_file_for_num "$doc")"; then
            echo "FAIL: 锚定引用指向不存在的文档号 \`$doc\`（${f#"$PWD"/}:$lineno）"
            errors=$((errors+1))
            continue
          fi
          if [ ! -f "$DOC_DIR/$docfile" ]; then
            echo "FAIL: 锚定引用的目标文档不存在：$DOC_DIR/$docfile"
            errors=$((errors+1))
            continue
          fi
          heading="$(grep -m1 -E "^## ${sec}\." "$DOC_DIR/$docfile" || true)"
          if [ -z "$heading" ]; then
            echo "FAIL: \`$doc\` 没有 \`## $sec.\` 标题，引用却声称「$anchor」（${f#"$PWD"/}:$lineno）"
            errors=$((errors+1))
          elif [[ "$heading" != *"$anchor"* ]]; then
            echo "FAIL: \`$doc\` 的 \`## $sec.\` 标题不含「$anchor」（实际：$heading）"
            errors=$((errors+1))
          fi
          continue
        fi
        echo "FAIL: 交叉引用未标题锚定：\`$doc\`（§$sec）（${f#"$PWD"/}:$lineno）——请写成 \`$doc\`（§$sec「标题」）"
        errors=$((errors+1))
      done
    done < <(grep -nF '§' "$f" || true)
  done

  # 覆盖元断言：白名单条条命中（防死条目 / 扫描失效），锚定引用不得塌到绊线以下（防正则失效空转）。
  for key in ${SUBSECTION_WHITELIST//|/ }; do
    if [[ "$seen_sub" != *"|$key|"* ]]; then
      echo "FAIL: 子节白名单条目未被任何引用命中（白名单已死或扫描失效）：$key"
      errors=$((errors+1))
    fi
  done
  for key in ${MILESTONE_WHITELIST//|/ }; do
    if [[ "$seen_mile" != *"|$key|"* ]]; then
      echo "FAIL: 里程碑白名单条目未被任何引用命中（白名单已死或扫描失效）：$key"
      errors=$((errors+1))
    fi
  done
  if [ "$anchored_total" -lt "$ANCHOR_TRIPWIRE" ]; then
    echo "FAIL: 标题锚定引用只解析到 $anchored_total 处（< $ANCHOR_TRIPWIRE，扫描疑似失效）"
    errors=$((errors+1))
  fi
  if [ "$errors" -eq 0 ]; then
    echo "PASS: 交叉引用全部标题锚定（$anchored_total 处锚定 + 子节/里程碑白名单条条命中）"
  fi
  [ "$errors" -eq 0 ]
}

BLACKLIST_TREE_EXTRA=("$PWD/GLOSSARY.md" "$PWD/参考资料/三国杀详细规则.txt")

scan_blacklist_tree_absent() { # 退役串全树 absent；返回 1 = 有错
  local errors=0 claim file lit desc
  for claim in "${WRITEBACK_OLD[@]}"; do
    IFS='|' read -r _file lit desc <<< "$claim"
    for file in "$DOC_DIR"/*.md "${BLACKLIST_TREE_EXTRA[@]}"; do
      [ -f "$file" ] || continue
      if grep -qF -- "$lit" "$file"; then
        echo "FAIL: 退役串『$lit』（$desc）仍出现在 ${file#"$PWD"/}"
        errors=$((errors+1))
      fi
    done
  done
  if [ "$errors" -eq 0 ]; then
    echo "PASS: 退役串在 开发文档/ + GLOSSARY.md + 规则文档 全树 absent"
  fi
  [ "$errors" -eq 0 ]
}

# ===========================================================================
# GLOSSARY 定义-only（CODING_STANDARDS §2 / M5 retro）
#
# 词条 = 术语定义 + `_Avoid_`；票号、源码路径、`本项目的落点` 这类**行为落点**属于
# `06`（§5「程序化约定与偏离一手」）的账本，不属于术语表。判据只扫**词条正文**：
#   - `_Avoid_` 行放行（它约束的是措辞，冻结字段名 `owner` / `CardMoveDelta` 也常在那里）；
#   - 条目之间的空行 / 章节标题不归任何词条；
#   - 词条头 `**术语**：` 本身不扫，正文逐行扫票号 / `src/` / `tests/` / `tools/` / 落点短语。
# 09b（bc064f9）清掉的三条是这类漂移的前科；这条检查防它再长回来。
# ===========================================================================
GLOSSARY_FORBIDDEN_RE='M[0-9]+-[0-9]+|src/|tests/|tools/|本项目的落点'

scan_glossary_definition_only() { # $1=GLOSSARY 路径；返回 1 = 词条正文含实现细节
  local path="$1" errors=0 lineno=0 line entry=""
  if [ ! -f "$path" ]; then
    echo "FAIL: GLOSSARY 定义-only 检查找不到文件：$path"
    return 1
  fi
  while IFS= read -r line || [ -n "$line" ]; do
    lineno=$((lineno+1))
    case "$line" in
      _Avoid_:*) continue ;;
    esac
    # 词条头：整行只有 `**术语**：`（半角 / 全角冒号均可）。
    if [[ "$line" =~ ^\*\*[^*].*\*\*[：:]?[[:space:]]*$ ]]; then
      entry="$line"
      continue
    fi
    [ -n "$entry" ] || continue
    if printf '%s' "$line" | grep -qE "$GLOSSARY_FORBIDDEN_RE"; then
      echo "FAIL: GLOSSARY.md:${lineno} 词条『${entry}』含实现细节（票号 / 源码路径 / 『本项目的落点』）：${line}"
      errors=$((errors+1))
    fi
  done < "$path"
  if [ "$errors" -eq 0 ]; then
    echo "PASS: GLOSSARY.md 词条只写定义与 _Avoid_（$path）"
  fi
  [ "$errors" -eq 0 ]
}

glossary_probe() { # $1=词条正文 $2=red|green
  local probe out
  probe="$(probe_mktemp)" || return 1
  printf '# 假术语表\n\n**假术语**：\n%s\n_Avoid_: 不要叫法\n' "$1" > "$probe/GLOSSARY.md"
  out="$(scan_glossary_definition_only "$probe/GLOSSARY.md" 2>&1 || true)"
  rm -rf "$probe"
  if [ "$2" = red ]; then output_has_fail "$out"; else ! output_has_fail "$out"; fi
}

# 合成反例①a：把 06 的 `## 6.` 挪成 `## 7.`（= 前面插了一节把清单挤走），
# 引用它的锚定断言必须变红——这正是 §5/§6 那次静默错位的机械复现。
anchor_rename_goes_red() {
  local probe out
  probe="$(probe_mktemp)" || return 1
  if ! cp "$DOC_DIR"/*.md "$probe/" 2>/dev/null; then rm -rf "$probe"; return 1; fi
  if ! grep -q '^## 6\.' "$probe/06-里程碑与风险.md"; then rm -rf "$probe"; return 1; fi
  sed -i 's/^## 6\./## 7./' "$probe/06-里程碑与风险.md"
  out="$(DOC_DIR="$probe" scan_doc_refs 2>&1 || true)"
  rm -rf "$probe"
  output_has_fail "$out"
}

# 合成反例①b：节号不动、只把 `## 6.` 的**标题文字**改掉。只查「节号存在」的纯存在性
# 检查抓不到这一半（正是那节让位新节后错位的情形），锚定断言必须同样变红。
anchor_retitle_goes_red() {
  local probe out
  probe="$(probe_mktemp)" || return 1
  if ! cp "$DOC_DIR"/*.md "$probe/" 2>/dev/null; then rm -rf "$probe"; return 1; fi
  if ! grep -q '^## 6\. 进入实现前的检查清单' "$probe/06-里程碑与风险.md"; then
    rm -rf "$probe"; return 1
  fi
  sed -i 's/^## 6\. 进入实现前的检查清单.*/## 6. 另一份清单/' "$probe/06-里程碑与风险.md"
  out="$(DOC_DIR="$probe" scan_doc_refs 2>&1 || true)"
  rm -rf "$probe"
  output_has_fail "$out"
}

# 合成反例②：把任一退役串写进**另一份**开发文档的副本，全树 absent 必须变红。
blacklist_tree_goes_red() {
  local probe out lit
  IFS='|' read -r _f lit _d <<< "${WRITEBACK_OLD[0]}"
  probe="$(probe_mktemp)" || return 1
  if ! cp "$DOC_DIR"/*.md "$probe/" 2>/dev/null; then rm -rf "$probe"; return 1; fi
  printf '\n%s\n' "$lit" >> "$probe/01-总体设计.md"
  out="$(DOC_DIR="$probe" scan_blacklist_tree_absent 2>&1 || true)"
  rm -rf "$probe"
  output_has_fail "$out"
}

if ! scan_doc_refs; then fail=1; fi
if ! scan_blacklist_tree_absent; then fail=1; fi
if ! scan_glossary_definition_only GLOSSARY.md; then fail=1; fi
if ! anchor_rename_goes_red; then
  echo "FAIL: 合成反例未变红：把 06 的 \`## 6.\` 挪号后，引用它的锚定断言仍通过"
  fail=1
fi
if ! anchor_retitle_goes_red; then
  echo "FAIL: 合成反例未变红：只改 06 的 \`## 6.\` 标题文字后，引用它的锚定断言仍通过"
  fail=1
fi
if ! blacklist_tree_goes_red; then
  echo "FAIL: 合成反例未变红：把退役串写进另一份开发文档后，全树 absent 仍通过"
  fail=1
fi
if ! glossary_probe '见 M5-03 与本项目的落点。' red; then
  echo "FAIL: 合成反例未变红：GLOSSARY 词条带票号 / 『本项目的落点』未被判红"
  fail=1
fi
if ! glossary_probe '这条定义提到 src/sgs/effects/ops.py。' red; then
  echo "FAIL: 合成反例未变红：GLOSSARY 词条带源码路径未被判红"
  fail=1
fi
if ! glossary_probe '只写定义，不写落点。' green; then
  echo "FAIL: 合成反例未变绿：纯定义词条被判红"
  fail=1
fi
if ! glossary_probe '_Avoid_: 本项目的落点（这是禁用措辞，允许出现在 _Avoid_ 行）' green; then
  echo "FAIL: 合成反例未变绿：_Avoid_ 行里的实现细节被误判"
  fail=1
fi

# 防再漏（票 05）：探针不得改动仓库工作树，也不得在仓库根留 .wb_probe.* 残留。
# 断言本身也要有反面自检（覆盖元断言），防 find / 比较失效时空转通过。
if ! probe_discipline_check "$REPO_TREE_BEFORE"; then fail=1; fi
if ! probe_discipline_selftest; then fail=1; fi

if [ "$fail" -eq 0 ]; then
  echo "PASS: 开发文档校验全部通过"
fi
exit "$fail"

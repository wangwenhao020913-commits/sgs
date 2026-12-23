# 票面样例（一将一票的**填好的样子**）

`batch-ticket.md` 给的是骨架；本文件是从一张**已签、已落地**的票里裁出来的填法
（SP武将组12·王元姬，2026-12-16）。**它不承载任何口径**——读法 / 形状 / 边界以
`readings.md` / `shapes.md` / `edge-cases.md` 与账本为准，这里只示范"每一格填成什么样"。
工单正文住 `.scratch/<effort>/issues/NN-<slug>.md`（gitignored），故这张样例是仓内唯一的成品。

**样例里的账本引用按当时（2026-12-16）的口径抄**：「失去牌 = 一次操作结束后不在其手牌 / 装备区」
一条后来在 2026-12-19 改成路径判据（`06` §5.53），2026-12-22 又拆出「失去手牌（hand-loss）」
（`06` §5.86）；照抄 `Ruling:` 时以现行账本与 `GLOSSARY.md` 为准。

```markdown
# 01: SP武将组12：王元姬（2 条技能 + 2 条 ☆ 派生）

**What to build:** 按 OL 现行文本实现王元姬（魏 / 女 / 3 体力 / SP武将组12）的
【谦冲】【尚俭】与两条 ☆ 派生（【帷幕】【明哲】），逐条走六问流水线。
用户 2026-12-16 点名要**三个显示组件**：①「谦冲：帷幕」/「谦冲：明哲」；
②「<类型>：无次数距离限制」；③「尚俭：N」（恒显，含 0）。

Status: resolved
规范确认: 已签（2026-12-16；Q1 = 本阶段 / Q2 = 按本仓「失去牌」裁定 / Q3 = 按锁定技实现 /
  Q4 = 是 / Q5 = 空装备区触发②不触发①，并一句「同意」）
Touches: src/sgs/data/files/heroes.sp12.json (new), src/sgs/data/loader.py,
  src/sgs/skills/hero_sp12.py (new), src/sgs/skills/catalog.py, src/sgs/skills/__init__.py,
  src/sgs/skills/reuse.py, src/sgs/skills/move_after.py, src/sgs/skills/ink_announce.py,
  src/sgs/agents/heuristic.py, tools/sgs_web/descriptions.json, tools/sgs_web/projection.py,
  tests/test_hero_sp12.py (new), tests/test_hero_catalog.py, tests/test_hero_dealing.py,
  tests/test_hero_skill_state_bits.py, tests/test_skill_reuse.py, tests/test_web.py,
  tests/test_heuristic_ai.py, tests/support/ui_smoke.mjs, 开发文档/06-里程碑与风险.md
规则原文: 三国杀详细规则.txt §4.1 L264–L272（距离）、§17.3 L1693–L1709（「无距离限制」）、
  §17.2（「无次数限制」= ② 档）、§17.10 A2 L1836（出牌阶段的次数限制）
Ruling: 账本「失去牌 = 一次操作结束后不在其手牌 / 装备区」（§5.53，用户 2026-12-09 签认）、
  「无次数限制 = ② 档」、「无距离限制 = 跳过距离 + 攻击范围」、「视为拥有技能 = 派生技能来源」
Human: 过

## 0. 结论摘要（一张表看完全票）

| 项 | 结论 |
|---|---|
| 数据面 | 新包 `sp12`；两条 ☆ 写 `granted_by: "qianchong"` |
| 谦冲① 形状 | `derived_skills` 两条（谓词 = 装备区非空且全黑 / 非空且全红）；样板 `hero.xiahouba.baobian` |
| 谦冲② 形状 | `Hook(PHASE_PLAY_START, flow=…)` + `PickOption(三选一, optional=False)` + `COUNT_LIMIT` / `TARGET_RANGE_EXEMPT` |
| 尚俭 形状 | `Hook(PHASE_FINISH, forced=True)` + 计数 / 清零两条簿记段 |
| 硬停 | **0 条**；两处一手差异按 §0.2 的 Q 随签 |
| 素材 | 立绘有；语音见 §Answer（缺的写人话，不接错素材） |

### 0.2 随签的口径（用户逐条答，写回这里才算签）

| Q | 问题 | 裁定（逐字）/ 落点 |
|---|---|---|
| Q1 | 作用域「本阶段」还是「本回合」？ | **本阶段** ⇒ `PHASE_PLAY_END` 簿记段清零 |
| Q2 | 「失去牌」用本仓判据还是移动版攻略口径？ | **按本仓裁定**（顶替算一次、上装备不算）⇒ `lost_cards` |
| Q3 | 尚俭是锁定技吗？ | **按锁定技实现**（实机：非锁定 + 强制摸牌）⇒ `locked=True` + `forced` |
| Q4 | 「无次数限制」是否解【酒】？ | **是** ⇒ `COUNT_LIMIT` 返回 `None` |
| Q5 | 空装备区？ | **触发②、不触发①** |

### 0.3 复用表（C 档同文对；没有就不写这一节）

| 技能 id | 档 | 源 id | 差异 | 断言 |
|---|---|---|---|---|
| `hero.wangyuanji.weimu` | 同文对 | `hero.jiaxu_mobile.weimu` | 仅 id | `tests/test_skill_reuse.py` 参数化 |
| `hero.wangyuanji.mingzhe` | 同文对 | `hero.zhugejin.mingzhe` | 仅 id（flow 名另起） | 同上 |

## §1 【谦冲】

### 读法表（五行）
| 行 | 结论 | 依据 |
|---|---|---|
| 回合 / 阶段 | ① 连续型（无时机）；② 仅自己的出牌阶段开始时评估一次 | 默认读法（二）④；一手攻略 |
| 来源区域 | ① 装备区**实体牌**（非空）；② 不取牌 | 默认读法（一）② |
| 指代 | 「你」= 持有者；「上述条件」= ① 两条；「此类型的牌」= 牌的大类 | 牌面 |
| 数值与次数 | 两条查询期豁免（不是加数） | 账本「无距离 / 无次数」两行 |
| 触发粒度 | ① 不是事件；② 每出牌阶段一次 | 默认读法（三）不适用 |

### 六元组 / 形状 / 相似技能
- 六元组：时机 `PHASE_PLAY_START` ∧ 无代价 ∧ 无目标池 ∧ 两条豁免 ∧ 每阶段一次。
- 形状：`shapes.md` §2「视为拥有技能」+「帧外时机钩子 + 单步选项」+「钩子 + 修饰器」。
- 相似技能（`similar_skills.py` 实跑）：`hero.xiahouba.baobian`（派生源）/
  `hero.dongzhuo_mobile.bengkuai`（锁定 + 选项步）/ `hero.lukang_mobile.duanyan`（豁免回调）。

### 询问剧本（签了才写码）
| 步 / 段 | 询问文本（逐字） | 文案槽位 | 实现方式 | 套用模板 | 兜底 |
|---|---|---|---|---|---|
| 预发动 | ——（锁定技，无此问） | `requirement` | —— | 崩坏 | ① 成立 ⇒ 条件判假、连选项步都不产生 |
| 第 1 步 | 「选择一种牌的类型」+「基本牌」「锦囊牌」「装备牌」 | `step_requirements["type"]` | 小选项按钮组（无 Pass） | `hero.jie_xushu.jianyan` | 三项恒在；被【乐】跳过 ⇒ 不派发 |
| 效果段 | 不询问 | —— | 两条修饰器 | `duanyan` / `paoxiao` | 阶段结束即失效 |

### UI 触点 / 边界 / 断言 / AI 打分登记
- 触点：座位标签（`players[].hero_tags`）+ `BADGE_PROVIDERS`；无新 DOM ⇒ 不命中 C3。
- 边界：`[G9]` 阶段中途变色 ⇒ ② 不补发、① 立刻变；`[第 2.3 组]` 三选一恒可执行、不给 Pass。
- 断言：每条边界一个测试名（「空装备 ⇒ 两个条件都不成立」→ `test_..._equip_zone_is_empty`）。
- AI：常量档 `SKILL_VALUES` 写值 + 说明「不读任何字段」；选项分进 `_OPTION_VALUES`。

## 摘出记录
| 技能 | 命中判据 | 裁定票 |
|---|---|---|
| （无） | | |

## Answer
实现了什么 / 门禁结果（`check_goldens.sh` 逐字节不变、票档绿）/ 遗留（缺的素材写人话）。
```

## 从样例里学到的四条"填法"

1. **票头第一行之后就是 `Status` / `规范确认` / `Touches` / `Human`**，`规范确认` 写**日期 + 五问的答案**
   ——它是"签了才动工"的物证，不是装饰。
2. **§0.2 那张表是签字面**：一问一行、写裁定 + 落点（哪个函数 / 哪条断言）。截图、聊天记录都不算。
3. **询问剧本六列缺一列不动工**；「兜底」必须是"这一步在任何状态下都有下一步"，不是"应该不会发生"。
4. **Answer 要能回答"哪条门禁证明它对"**：金录像逐字节、票档退出码、`pool_census --check` 的 0。
   留一句"哪里没做 / 为什么"（缺素材、既有红）比写"全部完成"有用。

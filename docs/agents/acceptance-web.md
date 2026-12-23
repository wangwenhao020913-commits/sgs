# Web 实机验收配方（Acceptance: Web）

**何时用**：**每做完一个武将技能票 / 每个新功能**就开一个窗口（§0），由用户实机验收。
三条机械锚（**进入处理区 / 舞台卡更新 / 弃牌**）住在 `tests/support/ui_smoke.mjs`，在全量档跑；
**agent 不再自己走浏览器当验收**（用户 2026-12-02 裁定 R3）。需要某个具体局面时用 §6 注入。
这是**配方**，不是规格：验收判据住各 effort 的 spec，结论住 `.scratch/<effort>/acceptance.md`
（见 `docs/agents/domain.md`），票面写 `## 验收窗口` 与 `## Answer`（旧票的 `## 复现配方` 保留）。

## 0 · 验收窗口协议（用户 2026-12-02 裁定 R1 / R2 / R3）

**每个武将 / 每个新功能做完就开一个窗口**，由用户**自由玩**。窗口是**提交前**的、跑在
**工作树**上的一次验收；**验收通过之前不提交、不跑全量**。

| 步骤 | agent 做 | 用户做 |
|---|---|---|
| 开窗口 | ① 起服务（**受管后台任务**，见 §2）；② 发**窗口卡**（下三字段）；③ 结束 turn | 打开 URL 玩 |
| 窗口内 | **冻结**：不改任何被跟踪文件（只许写 `.scratch/`），不提交、不重录、不重启 | 玩；发现问题就描述现象 |
| 关窗口 | 收服务；结论写进票面 `## 验收窗口` 与 `.scratch/<effort>/acceptance.md` | 回「过 / 不过 + 现象」 |

**窗口卡三字段**（缺一不算交付）：

1. **URL**：实际打印的 `http://127.0.0.1:<port>/`；
2. **这票要看的面**：3–5 条，例如「技能按钮在出牌阶段出现 / 询问面文案逐字 / 触发时机在伤害后」；
3. **你要判什么**：这一票的**主观判据**（版式 / 手感 / 设计是否符合预期）。

**不写快照指纹、不贴 `precommit-screen` 状态、不附截图**：agent 的自检与浏览器自动化都不进这张卡
（裁定 R2 / R3）——验收靠人看。

**用户回什么**：「过」= 本窗口关、可以提交；「不过」+ 现象（座位 / 第几轮 / 期望 vs 实际）。
不转述，agent 自己把现象落成票面的断言与 `## Answer`。

**为什么窗口内要冻结**：静态脚本是**每请求从磁盘读**的（§2），agent 一边改、用户一边刷，看到的
就是一个正在变的版本；Python 改动要重启才生效，会让"用户看的那版"与"agent 心里的那版"分叉。
要修 bug ⇒ 本窗口结束，改完再出**新卡**。

**验收服必须与门禁隔离**：起服务时给**独立的 runs 目录**，例如
`.venv/bin/python tools/sgs_web/serve.py --port <port> --runs-dir runs/accept --quiet`。
`tests/run_all.sh` / 冒烟会写 `runs/script-save.json`，会把用户正在玩的档覆盖掉（本仓已发生两次）。
旧进程可能占着端口杀不掉（重启会 `EADDRINUSE`），换一个新端口起服务即可，不要与它纠缠。

**UI 移植任务**（用户说“照抄 / 按 index 来 / 和原型一致”）：验收口径按 `docs/agents/ui-port.md`
——整段复制粘贴、不问实现细节，交用户实机核验。

---

## 1 · 环境预检

```bash
bash tools/check_env.sh
```

- 共享 `.git/config` 被污染（`core.bare=true` 或 `probe` 身份）是**硬失败**：先按它打印的
  修复清单恢复，再继续——否则全仓 git 都不可用（`SGS-retro` 是共用配置的 linked worktree）。
- `bsk` 缺失 = browser-skill 不可用：**agent 不驱动浏览器**，准备好服务器 + 本配方后
  **结束 turn**，交给用户手动验收；不要用 `ask_user_question` 阻塞等结果。
- `bsk` 可用：由 agent 自己驱动（第 3 节）。

## 2 · 起服务

在 SGS 仓根起。优先用生命周期脚本（M5 retro；pid / log 在 gitignored 的 `runs/`）：

```bash
bash tools/serve-dev.sh start 8080        # 起并等到端口可连；打印 URL
bash tools/serve-dev.sh status 8080       # 在跑？pid / URL
bash tools/serve-dev.sh stop 8080         # 收尾
```

它底层就是 `.venv/bin/python tools/sgs_web/serve.py --host 0.0.0.0 --port 8080 --quiet`，
log 在 `runs/serve-8080.log`。需要 effort 专属录像目录时再用原始命令：

```bash
.venv/bin/python tools/sgs_web/serve.py --port 8080 --quiet \
  --runs-dir .scratch/<effort>/runs > .scratch/<effort>/serve.log 2>&1 &
```

- 启动行形如 `http://127.0.0.1:8080/`；以实际打印的地址为准。缺省端口是 **8100**，
  8080 只是习惯用法。端口被占就用 `--port 0`（内核分配）或换一个，不要杀未知进程。
- `--quiet`（别名 `--no-access-log`）只关逐请求访问日志，启动行与行为不变。
- **agent 沙箱里改用受管后台任务**：`serve-dev.sh start` / `nohup` / `setsid` 起的进程会随
  命令退出一起被回收（跨调用看不到 pid，`status` 报 stale）。改用
  `exec .venv/bin/python tools/sgs_web/serve.py --host 0.0.0.0 --port 8100 --quiet` 作为
  **受管后台任务**（`run_in_background`），验收结束用 `job_kill`；此时 pid / log 不落
  `runs/`，`serve-dev.sh status|stop` 管不到它。
- 静态脚本是**每请求从磁盘读**的：改 `static/*.js` 后浏览器强刷即可，不必重启；只有改了
  `serve.py` / `projection.py` / `visibility.py` 等接入层 Python 才重启服务。
- **同一个 `runs/` 只许一个 `serve.py`**（M7 票 19 的隐含前提 / 票 29 落成文字）：剧本存档
  走「两次 rename + `.bak`」与进程内一把锁，`run_id` + `revision` 的乐观锁只兜并发写，**不兜
  两个进程各持一份内存态**。换端口调试前先 `bash tools/serve-dev.sh status`（或确认旧进程已
  停），别让两个服务同时对着一份 `runs/script-save.json` 写。

## 3 · 浏览器自动化（**只用于排障**）

**验收不用它**（用户 2026-12-02 裁定 R3）：验收一律由人做，agent 不用 `browser_*` 走流程、
不截图当证据。只有用户说「去看看」，或出现白屏 / 点不动这类硬故障时才动：

```text
browser_session start            # 打开 Agent Window（可带初始 URL）
browser_page navigate            # 到 http://127.0.0.1:8080/
browser_inspect observe          # 读当前可达节点与文本
browser_interact click|fill|press # 点座位 / 手牌 / 按钮，填输入框
```

- 每次页面有实质变化后**重新 observe**，再用新的 ref 操作。
- **`browser_inspect html` 会序列化整页**（含全部座位 / 手牌 / 覆盖层，几百 KB，常被截断）：
  只在必须读 DOM 属性 / 类名时用，并尽量带 ref 或选择器做**有界**读取；日常观察用
  `observe` / `screenshot`。
- `#t-skill-ink` 与 `#t-target-lines` 是**非交互覆盖层**（`pointer-events: none`，
  技能墨字 / 目标线的动画层），不要试图点它们；它们的窗口只有 0.4–2 秒（墨字整段 1.8s），
  **截图**比读 DOM 可靠。墨字画布上没有文字：名字与座位读 `data-skill-ink-name` /
  `data-skill-ink-seat`。
- 排障时的截图放 `.scratch/<effort>/screenshots/`；**它不是验收证据**（验收由人看，裁定 R3）。

## 4 · 示例：种子 12 配方（范式，按票替换）

下表是 U3 那次为周瑜【英姿】/【反间】写的一条完整配方——**它就是"一条好验收"的样子**：
种子固定、武将点名、起始手牌实测一致、每一步点哪里、看什么。新武将按同样的密度写自己那条
（种子用 `tools/acceptance_seed.py` 扫），写进票面 `## 验收窗口` 的"要看的面"。

| 项 | 值 |
|---|---|
| 人数 | 4 |
| 种子 | `12` |
| 牌堆档位 | `standard_ex_160`（军争 160） |
| 我的武将 | 周瑜（`zhouyu`），勾「开局点将」；其余随机 |
| 思考时限 | `0`（主流程）；超时代答项另开一局，`10` 秒 |

起始手牌（`acceptance_seed.py --players 4 --card fire_attack --deck-profile standard_ex_160`
扫得，实测一致）：**♦Q 火攻、♠2 寒冰剑、♦8 闪、♣4 过河拆桥**。

操作顺序：

1. 按上表开局，进入牌桌。
2. 摸牌阶段点「提交」发动【英姿】（多摸一张），手牌 7。
3. 点【火攻】→ 点孙权 → 提交 → 无懈窗口点「放弃」。种子 12 的孙权可能对火攻用无懈
   （可先耗掉，或直接观察无懈进入处理中组）。
4. 点【反间】→ 预发动清单选孙权 → 确认发动；观察技能名 / 白光 / 技能目标线，以及孙权获得
   一张手牌并展示（展示组）。
5. 点【过河拆桥】→ 选孙权 → 提交 → 无懈窗口放弃 → 在「座位1 手牌（牌面未知，共 4 张）」
   中**盲选**一张；观察弃牌组与底行 `1·孙权·手牌`。
6. 点【寒冰剑】→ 提交装备；自己的武器槽应立即出现（live view）。
7. 点「结束出牌」→ 弃牌阶段选 2 张提交；观察弃牌组 1s 停留 + 1s 淡出。让 AI 行动，
   观察 AI 的多目标牌（如【南蛮入侵】）逐目标画线。
8. 静默轮询：出牌阶段点一张手牌但**不提交**，停 3–5 秒（短于时限）；选择 / 焦点 / 预发动
   本地态不应被清掉。
9. 超时代答：另开一局同种子、思考时限 `10` 秒；初始【英姿】询问**不操作**，等 10–15 秒，
   观察询问自动推进；出牌 / 弃牌阶段同理（本局实测会自动结束出牌、自动弃 2 张）。

### 整局阵容（API-only）

开局的「开局点将」只钉**人类座位**一个，其余座位仍从默认将池随机发。要复跑一条
**种子型 tape**（`tests/support/web_client.py` 的 `--tape fire_attack` / `--tape wine`），
或任何要求"8 席都可复现"的配方，给 `POST /api/sessions` 加可选的
`heroes`（**座位序**的武将 id 数组，长度 = `player_count`）：建局响应的 `heroes`
会逐位回显，证明没走随机池。示例：

```json
{"player_count": 8, "ai": "heuristic", "seed": 4, "human_seat": 0,
 "deck_profile": "standard_ex_160", "timeout_seconds": null,
 "heroes": ["guanyu", "zhangfei", "zhaoyun", "machao",
            "huangyueying", "sunquan", "huatuo", "lvbu"]}
```

它是**测试用 API-only 字段**：开局页不下发、不进本地将池存档，也不改变"不传时从默认池
随机发"的旧口径。上面的 id 只是复刻一份可读示例，**真源**是
`tests/support/web_client.py` 的 `_TAPE_HEROES`；改那份名单等于换了对局面——种子型 tape
要按同一份脚本、同一组判据重扫。

## 5 · 证据与记录

本次 U3 的示例截图（可直接按同样场景复拍）：

- `.scratch/u3-stage-and-pacing/screenshots/07-nanman-multitarget-lines.png`
  （孙权【南蛮入侵】→ 三目标各一条金线 + 处理中底行）
- `.scratch/u3-stage-and-pacing/screenshots/07-dismantle-line-processing.png`
  （自己【过河拆桥】→ 孙权一条线 + 处理中底行）
- `.scratch/u3-stage-and-pacing/screenshots/07-wuxie-processing.png`
  （无懈可击入处理中组 + 底行）

把复现结果写进票的 `## Answer`（配方留在 `## 验收窗口` / `## 复现配方`），结论按
`docs/agents/domain.md` 汇总到 `.scratch/<effort>/acceptance.md`；不要在 spec / 设计稿里复制结论。

## 6 · 构造局面注入（需要某个具体局面时）

用户说过「必要构造场景注入服务时我会和你说的」——**他说了才用，不要主动起**。
`tools/serve-position.py` 把一份 JSON 变成"从那个局面开始"的牌桌：局面构造复用测试侧的
`SeatSpec` / `build_state`（同一份真源），只把建局那一处换成"按这份局面建局"；每步询问仍走
产品 HTTP 路径（`POST /api/sessions/<id>/answer`）。

```bash
.venv/bin/python tools/serve-position.py --position tools/positions/one-hp-two-cards.json --port 0
# 打印：局面 / 座位一行（`0:zhangchunhua_mobile 1/3 [dodge+peach] | …`）/
#       `sgs-position listening on http://127.0.0.1:<port>/`
.venv/bin/python tools/serve-position.py --position <file>.json --check   # 只解析，不起服务
```

- 局面文件字段：`seats[].{hero, hp, hp_max, hand, equip, judge, identity, kingdom, chained}`、
  `deck` / `discard`（牌名数组）、`turn_seat` / `phase` / `human_seat` / `seed` / `deck_profile`。
  `hp` / `hp_max` **必填**（不替你猜武将上限）。
- 牌名用数据表 `type_id`（`slash` / `dodge` / `peach` / `crossbow`…），不是中文名；军争牌
  （如 `fire_attack`）只在 `standard_ex_160` 档里——写错档位会当场报"牌堆里没有牌名"。
- 示例两份：`tools/positions/one-hp-two-cards.json`（1 血 2 手牌、轮到敌方出手）、
  `tools/positions/play-phase-armed.json`（4 人身份局、出牌阶段、手里有【杀】+ 武器）。
- 它不动产品路径：与 §2 的正常服务并行，各用各的端口与 `--runs-dir`；窗口结束时一起收掉。

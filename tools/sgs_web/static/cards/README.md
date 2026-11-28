# 牌面插图（用户素材）

**每种牌名一张整图**，尺寸固定 **88×124**（= 卡面设计单位），卡框与插图由你**自己合成在同一张
图里** —— 前端只负责把这它贴满牌面，**不拆**"图 + 框"两层，也不缩进窗口。

## 放一张图要做的两件事

1. 合成好的 **88×124 PNG**，命名成 `<牌型 id>.png` 放进本目录；
2. 在 `tools/sgs_web/static/card-view.js` 的 `CARD_ART_TYPES` 里加一行那个 id。

只做第 1 件不会报错（也不会画）：判据是**清单驱动**的，缺图时不发请求（fail-closed）。
`tests/test_web_static.py::test_the_card_art_manifest_matches_the_files_on_disk` 核两件事：
**有文件却没声明**判红（永远画不出来）；已放下的每张必须是 88×124 PNG。"声明了还没放图"不判红
（公开仓 / CI 没有素材也能绿）。

## 牌名 ↔ 牌型 id ↔ 文件名

| 牌名 | `card.type` | 文件 |
|---|---|---|
| 杀 | `slash` | `slash.png` |
| 火杀 | `fire_slash` | `fire_slash.png` |
| 雷杀 | `thunder_slash` | `thunder_slash.png` |
| 闪 | `dodge` | `dodge.png` |
| 桃 | `peach` | `peach.png` |
| 酒 | `wine` | `wine.png` |
| 决斗 | `duel` | `duel.png` |
| 南蛮入侵 | `barbarian_invasion` | `barbarian_invasion.png` |
| 万箭齐发 | `arrow_barrage` | `arrow_barrage.png` |
| 无中生有 | `ex_nihilo` | `ex_nihilo.png` |
| 桃园结义 | `peach_garden` | `peach_garden.png` |
| 五谷丰登 | `harvest` | `harvest.png` |
| 过河拆桥 | `dismantlement` | `dismantlement.png` |
| 顺手牵羊 | `snatch` | `snatch.png` |
| 乐不思蜀 | `indulgence` | `indulgence.png` |
| 兵粮寸断 | `supply_shortage` | `supply_shortage.png` |
| 闪电 | `lightning` | `lightning.png` |
| 铁索连环 | `iron_chain` | `iron_chain.png` |
| 火攻 | `fire_attack` | `fire_attack.png` |
| 无懈可击 | `nullify` | `nullify.png`（**待放**） |
| 借刀杀人 | `borrowed_sword` | `borrowed_sword.png`（**待放**） |

装备牌与虚拟牌没有插图入口（清单里没有 id ⇒ 不发请求、也不留空框）。

素材来源：用户 2026-11-26 提供的 `D:/素材`（基本牌 / 锦囊牌插图 + `卡牌框.png`）。
本目录现有的 19 张是**临时合成件**（卡框 + 插图按 88×124 拼好），你调好正式图后直接覆盖同名文件即可。

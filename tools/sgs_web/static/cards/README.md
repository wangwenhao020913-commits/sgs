# 牌面卡图（用户素材 + 生成卡底）

**每种牌名一张整图**，尺寸固定 **228×322**（= 卡面 114×161 的 **2×** 密度，用户 2026-11-30 定）。

2026-12-04 卡面 v2 起，这一张是**烘好的卡底**（宣纸框 + 画窗 + 金色装裱角 / 金色内线 +
顶边分类色条），**牌名 / 花色点数 / 类别朱印 / 底行由前端 DOM 叠上去**——文字永远是矢量字，
不随图缩放发糊。卡底由 `python3 tools/build-card-art.py` 从 `D:/素材/<牌名>.png|.jpg`
（无框原型图）生成；**不要手工缩**。

## 放一张图要做的两件事

1. 生成好的 **228×322 PNG**，命名成 `<牌型 id>.png` 放进本目录（由
   `python3 tools/build-card-art.py` 从 `D:/素材/<牌名>.png|.jpg` 生成）；
2. 在 `tools/sgs_web/static/card-view.js` 的 `CARD_ART_TYPES` 里加一行那个 id。

**只补一张时点名**：`python3 tools/build-card-art.py --only chouli`。纸纹是随机烘的——不带
`--only` 重跑一次会把清单里**全部**卡图重写一遍（已跟踪的 PNG 全变，真发生过一次只补一张、
顺手改了 37 张的未遂事故），所以不带 `--only` 时会先打印一句提醒。

只做第 1 件不会报错（也不会画）：判据是**清单驱动**的，缺图时不发请求（fail-closed）。
`tests/test_web_static.py::test_the_card_art_manifest_matches_the_files_on_disk` 核两件事：
**有文件却没声明**判红（永远画不出来）；已放下的每张必须是「`--card-w` × 2」的 PNG。
`python3 tools/build-card-art.py --check` 是同一口径的手工版（还会核素材 ↔ 牌名映射）。"声明了还没放图"不判红
（公开仓 / CI 没有素材也能绿）。

## 牌名 ↔ 牌型 id ↔ 文件名

### 基本牌 / 锦囊牌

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
| 无懈可击 | `nullify` | `nullify.png` |
| 借刀杀人 | `borrowed_sword` | `borrowed_sword.png` |

### 装备牌（武器 / 防具 / 坐骑）

| 牌名 | `card.type` | 文件 |
|---|---|---|
| 诸葛连弩 | `crossbow` | `crossbow.png` |
| 青釭剑 | `qinggang_sword` | `qinggang_sword.png` |
| 雌雄双股剑 | `double_sword` | `double_sword.png` |
| 青龙偃月刀 | `green_dragon_blade` | `green_dragon_blade.png` |
| 丈八蛇矛 | `serpent_spear` | `serpent_spear.png` |
| 贯石斧 | `axe` | `axe.png` |
| 方天画戟 | `halberd` | `halberd.png` |
| 麒麟弓 | `qilin_bow` | `qilin_bow.png` |
| 寒冰剑 | `ice_sword` | `ice_sword.png` |
| 朱雀羽扇 | `vermilion_feather_fan` | `vermilion_feather_fan.png` |
| 八卦阵 | `eight_diagrams` | `eight_diagrams.png` |
| 仁王盾 | `renwang_shield` | `renwang_shield.png` |
| 藤甲 | `vine_armor` | `vine_armor.png` |
| 绝影 | `jueying` | `jueying.png` |
| 的卢 | `dilu` | `dilu.png` |
| 爪黄飞电 | `zhuahuang_feidian` | `zhuahuang_feidian.png` |
| 赤兔 | `chitu` | `chitu.png` |
| 大宛 | `dawan` | `dawan.png` |
| 紫骍 | `zixing` | `zixing.png` |
| 骅骝 | `hualiu` | `hualiu.png` |

**缺图**：【白银狮子】`silver_lion`、【古锭刀】`ancient_scimitar`（素材里没有 ⇒ 清单里也没声明，
不画、不发请求）。虚拟 / 转化牌沿用产物的 `type`，命中清单就画同一张牌名图。

## 素材来源与合成口径

- 用户 2026-11-28 / 2026-12-04 提供的 `D:/素材/<牌名>.png|.jpg`（**41 种无框原型图**），
  原图尺寸不统一（300×360 / 320×400 / 480×600 等，比例 0.80~0.83）。
- 生成器裁掉原型图约 4.5% 的手绘毛边，按画窗比例铺满，再烘上宣纸卡底；分类只影响
  **顶边细色条**：基本朱 / 锦囊靛 / 延时紫 / 装备铜（`standard.json` 的
  `category` / `subcategory` 是唯一判据）。
- 入库时统一缩放到 **228×322**（LANCZOS ×2 密度；`tools/build-card-art.py`），原图留在素材目录、
  不随仓走。显示尺寸的唯一真源是 `style.css` 的 `--card-w` / `--card-h`，密度倍数住在脚本里
  （`DENSITY = 2`）——两边不一致时 `--check` 会喊。
- 素材里的**写法差异**：`青钢剑` = 项目牌名 `青釭剑`（`qinggang_sword`，源图是 `.jpg`）；
  【八卦阵】的源图文件是 `八卦阵.png`。加新图时先照 `src/sgs/data/files/standard.json` 的
  `card_types[].name` 对一遍牌名。

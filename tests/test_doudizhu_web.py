"""斗地主变体（doudizhu 票 10）：活牌桌 / 终局 / 回放的 主 / 民 标签（spec §2.6 / Q11）。

落点 = 三条**公开缝**（都不碰私有实现）：

1. **活牌桌载荷**（`sgs_web.projection.visible_snapshot`）：`display.py` 的同一映射把
   `ALLY → 民`、`ENEMY → 主` 落进两张标签——`seat_display` 的 `identity_label` 与
   `pve_seat_display` 的 `side_label`；
2. **终局重算分支**（同一函数在 ``engine.finished`` 之后那段）：`projection` 会重查
   `IDENTITY_LABELS` 覆盖 ``identity_label``，它也必须走同一条映射（否则终局闪回 友 / 敌）；
3. **回放**（`sgs_web.replay.load_run` 的 ``pve_variant`` + `static/replay.js:replayIdentityLabel`）：
   按 header 的 ``rule_config.pve.variant`` 用同一映射显示 民 / 主。

反面两条同批钉住：非斗地主 PVE 仍是 友 / 敌，身份局四身份一个都不动。

票 09（本文件第 5 节）接着写**入口与两拍协议**（spec §1.5–1.6、§3.1–3.4）：候选拍
`GameRegistry.doudizhu_draft`（`POST /api/doudizhu/draft`，不建局）+ 提交拍
`GameRegistry.create`（`POST /api/sessions` + `player_count=3` + `chosen_hero`）。
缝 = 接入层公开面与提交后会话的 `rule_config` / header / 记录流；`5+1+1` 数量门、
点将首位 / 禁将 / AI 两席 / 身份与地主 +1 都在那一节。``_doudizhu_rule_config`` /
``_doudizhu_session`` / ``_play_to_end`` 仍是公共夹具（地主座位可参数化）。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    """把 ``tools/`` 与 ``src/`` 放进 ``sys.path``（幂等；与 ``test_web.py`` 同一份引导）。"""
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import (  # noqa: E402
    DataLoadError,
    Identity,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
    enabled_hero_ids,
    hero_by_id,
    load_hero_tables,
    validate_rule_config,
)
from sgs.engine import RandomSource, dump_journal, record_json  # noqa: E402
from sgs_web.descriptions import display_skill_description  # noqa: E402
from sgs_web.projection import (  # noqa: E402
    build_skills,
    seat_skill_display,
    visible_snapshot,
)
from sgs_web.replay import load_run, save_run  # noqa: E402
from sgs_web.serve import GameRegistry, hero_catalog  # noqa: E402
from sgs_web.session import Session  # noqa: E402

ALLY = Identity.ALLY
ENEMY = Identity.ENEMY

PEASANT_LABEL = "民"
LANDLORD_LABEL = "主"


# ---------------------------------------------------------------------------
# 夹具：最小合法斗地主局（票 04 的 PveConfig(variant="doudizhu", ...)）
# ---------------------------------------------------------------------------


def _doudizhu_rule_config(*, landlord: int = 2) -> RuleConfig:
    """3 座斗地主的最小合法规则配置：2 农民（友）+ 1 地主（敌），地主 = 先手座位。

    ``principal`` 是占位（Q20：斗地主求解器不读它），取最低座号的农民；地主可以在任意
    一座 ⇒ ``identities`` 逐座跟着走（映射读身份，不写死座位）。
    """
    identities = tuple(ENEMY if seat == landlord else ALLY for seat in range(3))
    return RuleConfig(
        player_count=3,
        mode=Mode.PVE,
        first_seat=landlord,
        pve=PveConfig(
            variant="doudizhu",
            identities=identities,
            principal=min(seat for seat, side in enumerate(identities) if side is ALLY),
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def _doudizhu_session(*, seed: int = 0xD0D2, landlord: int = 2) -> Session:
    """一局 3 人斗地主（启用池随机配 3 将 + 随机 AI）：纯显示用例，不测规则语义。"""
    return Session(
        seed=seed,
        rule_config=_doudizhu_rule_config(landlord=landlord),
        ai="random",
        timeout_seconds=None,
    )


def _plain_pve_rule_config() -> RuleConfig:
    """普通（非斗地主）PVE：1 友 + 1 敌、全歼获胜——**没有** ``variant``。"""
    return RuleConfig(
        player_count=2,
        mode=Mode.PVE,
        pve=PveConfig(
            identities=(ALLY, ENEMY),
            principal=0,
            victory=PveVictory(kind=PveVictoryKind.ROUT),
        ),
    )


def _play_to_end(session: Session) -> int:
    """用 ``Session`` 的挂起驱动把一局走完，返回应答次数（与 ``test_web.py`` 同一姿态）。"""
    session.drive()
    answers = 0
    for _ in range(10_000):
        pending = session.pending
        if pending is None:
            if session.finished:
                return answers
            session.drive()
            continue
        session.submit_answer(pending.legal_actions[0])
        answers += 1
    raise AssertionError("挂起驱动没有把这一局走完（活锁）")


def _labels_of(snapshot: dict) -> tuple[list[str], list[str]]:
    """(逐席位 ``side_label``, 逐席位 ``identity_label``) —— 两张标签通常要一起看。"""
    players = snapshot["players"]
    return (
        [player["side_label"] for player in players],
        [player["identity_label"] for player in players],
    )


# ---------------------------------------------------------------------------
# 1) 活牌桌：identity_label / side_label = 民 / 主（其余模式不动）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("landlord", [0, 1, 2])
def test_a_live_doudizhu_table_shows_min_and_zhu_on_both_labels(landlord: int) -> None:
    """活牌桌（spec §2.6）：农民（友）显示「民」、地主（敌）显示「主」——两处都罩。

    - ``identity_label`` 来自 ``seat_display``（座位身份徽标）；
    - ``side_label`` 来自 ``pve_seat_display``（PvE 阵营显示，也是副本全局技能标签用的那一格）；
    - 身份**值**不动（Q11：农民 = 友、地主 = 敌），映射只落显示。
    """
    snapshot = visible_snapshot(_doudizhu_session(landlord=landlord))
    players = snapshot["players"]

    expected_sides = ["enemy" if seat == landlord else "ally" for seat in range(3)]
    expected_labels = [
        LANDLORD_LABEL if seat == landlord else PEASANT_LABEL for seat in range(3)
    ]
    assert [player["side"] for player in players] == expected_sides, "身份值域不变"
    assert _labels_of(snapshot) == (expected_labels, expected_labels)


def test_a_plain_pve_table_still_shows_you_and_enemy() -> None:
    """反面：非斗地主 PVE 的两个标签仍是 友 / 敌（映射只认 ``variant == "doudizhu"``）。"""
    session = Session(
        seed=0x5EED,
        rule_config=_plain_pve_rule_config(),
        ai="random",
        timeout_seconds=None,
    )
    snapshot = visible_snapshot(session)

    assert [player["side"] for player in snapshot["players"]] == ["ally", "enemy"]
    assert _labels_of(snapshot) == (["友", "敌"], ["友", "敌"])


def test_an_identity_game_keeps_its_four_identity_labels_and_no_pve_side() -> None:
    """反面：身份局的四身份不动，``side`` / ``side_label`` 仍是空（那一格只属 PvE）。"""
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=4)
    players = visible_snapshot(session)["players"]

    assert all(player["side"] is None and player["side_label"] is None for player in players)
    visible = [player for player in players if player["identity"] is not None]
    assert visible, "夹具失效：开局一个可见身份都没有"
    for player in visible:
        assert player["identity_label"] in {"主公", "忠臣", "反贼", "内奸"}, player


# ---------------------------------------------------------------------------
# 2) 终局：亮身份的重算分支也得走同一映射（否则闪回 友 / 敌）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("landlord", [0, 1, 2])
def test_a_finished_doudizhu_table_still_shows_min_and_zhu(landlord: int) -> None:
    """终局后 ``projection`` 会从 `IDENTITY_LABELS` 重算 ``identity_label``——斗地主仍 民 / 主。

    这条盯的正是票面点名的第三个落点：``visible_snapshot`` 在 ``engine.finished`` 之后
    覆盖 ``identity_label``；那一段若不认 ``variant``，活牌桌的 主 / 民 会在终局闪回
    友 / 敌。``side_label`` 同批核（它不经过终局重算，两条路径必须一致）。
    """
    session = _doudizhu_session(landlord=landlord)
    _play_to_end(session)
    assert session.finished, "驱动没把这一局走完"

    snapshot = visible_snapshot(session)
    expected_sides = ["enemy" if seat == landlord else "ally" for seat in range(3)]
    expected_labels = [
        LANDLORD_LABEL if seat == landlord else PEASANT_LABEL for seat in range(3)
    ]
    assert [player["identity"] for player in snapshot["players"]] == expected_sides, (
        "终局亮出来的是身份值（未改值域）"
    )
    assert _labels_of(snapshot) == (expected_labels, expected_labels)


def test_a_finished_plain_pve_table_still_shows_you_and_enemy() -> None:
    """反面：普通 PVE 终局后仍是 友 / 敌（终局重算只跟着 ``variant`` 走）。"""
    session = Session(
        seed=0x5EED,
        rule_config=_plain_pve_rule_config(),
        ai="random",
        timeout_seconds=None,
    )
    _play_to_end(session)
    assert session.finished, "驱动没把这一局走完"

    snapshot = visible_snapshot(session)
    assert [player["identity"] for player in snapshot["players"]] == ["ally", "enemy"]
    assert _labels_of(snapshot) == (["友", "敌"], ["友", "敌"])


def test_a_finished_identity_game_keeps_its_four_identity_labels() -> None:
    """反面：身份局终局亮身份仍是四值（主公 / 忠臣 / 反贼 / 内奸），不因为新映射而变。"""
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=4)
    _play_to_end(session)
    assert session.finished, "驱动没把这一局走完"

    snapshot = visible_snapshot(session)
    for player in snapshot["players"]:
        assert player["identity"] in {"lord", "loyalist", "rebel", "renegade"}, player
        assert player["identity_label"] in {"主公", "忠臣", "反贼", "内奸"}, player
        assert player["side"] is None and player["side_label"] is None, player


# ---------------------------------------------------------------------------
# 3) 回放：载荷带 header 的 pve.variant，前端按它把 友 / 敌 显示成 民 / 主
# ---------------------------------------------------------------------------


def _saved_run(tmp_path: Path, session: Session) -> dict:
    """打完一局 → 落一份录像 → 读回回放载荷（走 `save_run` / `load_run` 的真实产出路径）。

    回来读的是 `save_run` **自己返回的那条路径**（同目录多局时 `glob` 的第一个不一定是它）。
    """
    _play_to_end(session)
    assert session.finished, "驱动没把这一局走完"
    journal = save_run(tmp_path, session)
    return load_run(tmp_path, journal.name[: -len(".jsonl")])


def test_a_doudizhu_replay_payload_carries_the_pve_variant(tmp_path: Path) -> None:
    """回放载荷的 ``pve_variant`` = header 的 ``rule_config.pve.variant``（spec §2.6）。

    这是回放页显示 民 / 主 的唯一输入：录像文件与侧车一字不动，回放载荷多一格派生。
    身份**值**照旧是 ``ally`` / ``enemy``（`identity_deal` 记录不变）。
    """
    run = _saved_run(tmp_path, _doudizhu_session(landlord=2))

    assert run["pve_variant"] == "doudizhu"
    header = run["records"][0]
    assert header["kind"] == "header"
    assert header["rule_config"]["pve"]["variant"] == "doudizhu"
    assert run["meta"]["rule_config"]["pve"]["variant"] == "doudizhu"
    deals = {
        record["seat"]: record["identity"]
        for record in run["records"]
        if record.get("delta_type") == "identity_deal"
    }
    assert deals == {0: "ally", 1: "ally", 2: "enemy"}, "身份值域不变（映射只在显示层）"


def test_a_plain_pve_replay_payload_has_no_variant(tmp_path: Path) -> None:
    """非斗地主 PVE：``pve_variant`` 是 ``None``（没有 ``variant`` 键 ⇒ 不猜模式）。"""
    session = Session(
        seed=0x5EED,
        rule_config=_plain_pve_rule_config(),
        ai="random",
        timeout_seconds=None,
    )
    run = _saved_run(tmp_path, session)

    assert run["pve_variant"] is None
    assert "variant" not in (run["meta"]["rule_config"]["pve"] or {})


def test_an_identity_replay_payload_has_no_pve_variant(tmp_path: Path) -> None:
    """身份局 / 无 PvE 的回放：``pve_variant`` 也是 ``None``（不是按人数猜出来的）。"""
    session = Session(seed=61, ai="random", timeout_seconds=None, player_count=4)
    run = _saved_run(tmp_path, session)

    assert run["pve_variant"] is None
    assert run["meta"]["rule_config"]["pve"] is None


# ---------------------------------------------------------------------------
# 4) 前端：回放页走**真** `openReplay`（fetch 垫片喂 `load_run` 的真载荷）
#
# 判据链 = `load_run` 的 `pve_variant` → `openReplay` 收进 `state.replay.variant` →
# `renderReplay` → `renderReplaySeats` 的 `replayIdentityLabel`。**不手造回放对象**：
# 载荷由服务端 `load_run` 真实产出，前端跑真 `interaction.js` + `replay.js` 的
# `openReplay`（`api` 换成取这份载荷的 fetch 垫片）；回归（`openReplay` 忘传 variant，
# 或座位行不走 `replayIdentityLabel`）都会让斗地主退回 `ally` / `enemy` 而红。
# 与身份标签无关的叶子渲染器（舞台 / 叙事 / 日志）在探针里换空实现——它们不在这条链上，
# 真 DOM 行为归 `tests/support/ui_smoke.mjs`。
# ---------------------------------------------------------------------------

_REPLAY_LABEL_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* doudizhu 票 10 / spec §2.6：回放页走真 `openReplay`。参数 = 三个真回放载荷的 JSON 文件
 * （由服务端 `load_run` 产出：`doudizhu` / `plainPve` / `identity`）。
 *
 * DOM 垫片只够回放页用：`innerHTML = …` 按真 DOM 语义清空子树（`renderReplaySeats` 每次
 * `box.innerHTML = ""` 重铺座位 ⇒ 否则两次渲染的座位会叠在一起），`$()` 对未知 id 自动造
 * 一个空节点（`renderReplay` 会写 `#r-name` / `#r-pos` 这些文本行）。
 */
function makeEl(tag) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    className: "",
    textContent: "",
    _html: "",
    value: "",
    style: {},
    attrs: {},
    children: [],
    classList: {
      add() {},
      remove() {},
      contains: () => false,
      toggle() {},
    },
    appendChild(child) { el.children.push(child); child.parentNode = el; return child; },
    removeChild(child) { el.children = el.children.filter((item) => item !== child); },
    setAttribute(name, value) { el.attrs[name] = String(value); },
    getAttribute(name) { return el.attrs[name]; },
    removeAttribute(name) { delete el.attrs[name]; },
    addEventListener() {},
    removeEventListener() {},
    querySelector: () => null,
    querySelectorAll: () => [],
    focus() {},
    blur() {},
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 0, height: 0 }),
    scrollTop: 0,
    scrollHeight: 0,
  };
  Object.defineProperty(el, "innerHTML", {
    get: () => el._html,
    set: (value) => { el._html = String(value); el.children = []; },
  });
  return el;
}

const payloads = JSON.parse(readFileSync(process.argv[2], "utf8"));
const byId = new Map();
let seatsBox = makeEl("div");
const context = vm.createContext({
  console,
  setTimeout: () => 0,
  clearTimeout: () => {},
  document: {
    getElementById: (id) => {
      if (id === "r-seats") return seatsBox;
      if (!byId.has(id)) byId.set(id, makeEl("div"));
      return byId.get(id);
    },
    createElement: makeEl,
    querySelector: () => null,
    querySelectorAll: () => [],
    documentElement: { setAttribute() {} },
    body: makeEl("body"),
  },
  location: { search: "" },
});
context.globalThis = context;
context.window = context;
context.$ = (id) => context.document.getElementById(id);
context.state = { runs: [], replay: null, eventDelayMs: 100, heroCatalog: [] };
context.show = () => {};
context.showPageNotice = (message) => { throw new Error(`showPageNotice: ${message}`); };
context.api = async (path) => {
  const match = String(path).match(/^\/api\/runs\/(.+)$/);
  if (!match) throw new Error(`api 垫片只认 /api/runs/<name>：${path}`);
  const name = decodeURIComponent(match[1]);
  if (!(name in payloads)) throw new Error(`载荷里没有这局录像：${name}`);
  return payloads[name];
};

for (const name of ["interaction.js", "replay.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, {
    filename: name,
  });
}

/* 与身份标签无关的叶子渲染器 / 舞台层换空实现（真 DOM 行为归 ui_smoke）。 */
const noop = () => {};
context.heroDisplayName = (id) => (id ? `武将:${id}` : "");
context.cardChip = () => makeEl("div");
context.actionLabel = () => "";
context.stageNow = () => 0;
context.nextStageDeadline = () => null;
context.applyEffectDelta = (record, cards) => cards;
context.applyRevealDelta = (record, cards) => cards;
context.stageCardItems = () => [];
context.renderEffectCards = noop;
context.describeStageGroups = () => "";
context.appendNarrativeEntry = noop;
context.appendLog = noop;
context.resetWindowLogs = noop;
context.scrollLogToBottom = noop;
context.recordHoldMs = () => 0;

const openCase = async (name) => {
  byId.clear();
  seatsBox = makeEl("div");
  context.state.replay = null;
  await vm.runInContext(`openReplay(${JSON.stringify(name)})`, context);
  const opened = context.state.replay;
  if (!opened) throw new Error(`openReplay(${name}) 没有建出 state.replay`);
  // 走到末尾：回放页的用户操作同一个入口（`state.replay.index = 最后一条` + `renderReplay()`）。
  context.state.replay.index = context.state.replay.records.length - 1;
  vm.runInContext("renderReplay()", context);
  return {
    variant: opened.variant === undefined ? null : opened.variant,
    seats: opened.seats.length,
    labels: Array.from(seatsBox.children).map((node) => {
      const match = String(node.innerHTML).match(/身份 ([^<]*)/);
      return match ? match[1].trim() : "?";
    }),
  };
};

const out = {};
for (const name of Object.keys(payloads)) out[name] = await openCase(name);
process.stdout.write(JSON.stringify(out));
"""


def _replay_label_probe(tmp_path: Path) -> dict[str, dict]:
    """把**服务端 `load_run` 产出的真回放载荷**喂进真脚本的 `openReplay`，读回座位行。"""
    payloads = {
        "doudizhu": _saved_run(tmp_path, _doudizhu_session(landlord=2)),
        "plainPve": _saved_run(
            tmp_path,
            Session(
                seed=0x5EED,
                rule_config=_plain_pve_rule_config(),
                ai="random",
                timeout_seconds=None,
            ),
        ),
        "identity": _saved_run(
            tmp_path, Session(seed=61, ai="random", timeout_seconds=None, player_count=4)
        ),
    }
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "replay_label_probe.mjs"
        probe.write_text(_REPLAY_LABEL_PROBE, encoding="utf-8")
        payload_file = Path(workdir) / "payloads.json"
        payload_file.write_text(json.dumps(payloads, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run(
            [node, str(probe), str(payload_file)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    assert result.returncode == 0, (
        f"回放标签探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_replay_page_shows_min_and_zhu_through_the_real_open_replay(tmp_path: Path) -> None:
    """回放页走**真** `openReplay`（fetch 垫片 = 真 `load_run` 载荷）⇒ 斗地主座位行 民 / 主。

    这条盯的是整条读取链，而不是任何一格源码串：`load_run` 的 `pve_variant` →
    `openReplay` 收进 `state.replay.variant` → `renderReplay` → `renderReplaySeats` 的
    `replayIdentityLabel`。回归（`openReplay` 忘传 `variant`、或座位行不走变体映射）会让
    斗地主回放退回 `identityLabel` 的旧回落（`ally` / `enemy`），这里当场红。

    反面同批核：普通 PVE 仍走旧回落（映射不外溢——活牌桌的 友 / 敌 由服务端
    ``identity_label`` 给，回放这一格本票只加斗地主那一档），身份局四身份一个都不动。
    """
    probe = _replay_label_probe(tmp_path)

    dou = probe["doudizhu"]
    assert dou["variant"] == "doudizhu", "回放状态必须收到载荷的 pve_variant"
    assert dou["seats"] == 3, "3 座斗地主"
    assert dou["labels"] == ["民", "民", "主"], "斗地主回放：两个农民 民、地主 主"

    plain = probe["plainPve"]
    assert plain["variant"] is None
    assert plain["labels"] == ["ally", "enemy"], "映射只认 variant == doudizhu（普通 PVE 旧回落）"

    ident = probe["identity"]
    assert ident["variant"] is None
    assert sorted(ident["labels"]) == sorted(["主公", "忠臣", "反贼", "内奸"]), "身份局四身份不动"


# ---------------------------------------------------------------------------
# 5) 入口（doudizhu 票 09 / spec §1.5–1.6、§3.1–3.4）：两拍协议 / 5+1+1 / 5 选 1
#
# 缝 = 接入层公开面：查询拍 `GameRegistry.doudizhu_draft`（`POST /api/doudizhu/draft`）、
# 提交拍 `GameRegistry.create`（`POST /api/sessions` + `player_count=3` + `chosen_hero`）、
# 以及提交后会话的 `rule_config` / header / 记录流。候选 / 身份全部是种子的纯函数，
# 故断言取**独立重算**（`RandomSource(seed)` 的 `identity` / `hero` 子流）或显式字面量。
# ---------------------------------------------------------------------------

FIVE_ONE_ONE = "数量不足（5+1+1）"
"""spec §1.5 / Q18 的原话（全角括号）：服务端的拒绝理由必须逐字含这一串。"""


def _registry() -> GameRegistry:
    return GameRegistry(runs_dir="/tmp/unused")


def _true_name_groups() -> list[tuple[str, list[str]]]:
    """`GET /api/heroes` 那份目录（= 启用池按真名分组）→ (真名, 版本 id 列表)。"""
    return [
        (group["true_name"], [version["id"] for version in group["versions"]])
        for group in hero_catalog()
    ]


def _ban_outside(groups: list[tuple[str, list[str]]], keep: int) -> list[str]:
    """把真名池缩到**恰好前 `keep` 个真名**：第 keep 个真名起全部版本都禁掉。"""
    return [hero_id for _name, versions in groups[keep:] for hero_id in versions]


def _draft_body(**overrides: object) -> dict:
    body: dict[str, object] = {
        "player_count": 3,
        "ai": "random",
        "human_seat": 0,
        "seed": 0xD0D2,
        "timeout_seconds": None,
    }
    body.update(overrides)
    return body


def _submit_body(request: dict, draft: dict, chosen_hero: str) -> dict:
    """提交拍 = 候选拍的同一份输入 + 候选拍返回的种子 + 选中的那一个版本 id。"""
    return {**request, "seed": draft["seed"], "chosen_hero": chosen_hero}


def _true_names(hero_ids: list[str]) -> list[str]:
    return [hero_by_id(hero_id).true_name for hero_id in hero_ids]


def _seed_with_landlord(landlord: int) -> int:
    """找一粒让地主席位恰为 `landlord` 的种子（地主席位 = `identity` 子流的纯函数）。"""
    for seed in range(1, 500):
        if RandomSource(seed).substream("identity").randbelow(3) == landlord:
            return seed
    raise AssertionError(f"前 500 粒种子里找不到地主席位 {landlord}")


def _post_with_the_real_handler(
    registry: GameRegistry, path: str, body: dict
) -> tuple[int, dict]:
    """把一条 POST 交给真的 `serve._Handler`（进程内；请求 / 状态码 / JSON 都是产品代码）。"""
    import io

    from sgs_web.serve import _Handler

    payload = json.dumps(body).encode("utf-8")
    raw = (
        f"POST {path} HTTP/1.1\r\nHost: test\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(payload)}\r\n\r\n"
    ).encode("ascii") + payload

    class _Buffer(io.BytesIO):
        def close(self) -> None:  # handler.finish() 会关流；响应还要读，故忽略关闭
            pass

    class _Socket:
        def __init__(self, data: bytes) -> None:
            self._reader = _Buffer(data)
            self._writer = _Buffer()

        def makefile(self, mode: str, *args: object, **kwargs: object) -> io.BytesIO:
            return self._reader if "r" in mode else self._writer

        def sendall(self, data: bytes) -> None:
            self._writer.write(data)

    socket = _Socket(raw)
    handler_cls = type("_BoundHandler", (_Handler,), {"registry": registry, "quiet": True})
    handler_cls(socket, ("127.0.0.1", 0), None)
    head, _, response_body = socket._writer.getvalue().partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    return status, json.loads(response_body.decode("utf-8"))


def test_the_draft_beat_returns_five_candidates_and_two_ai_heroes_without_a_session() -> None:
    """候选拍（spec §3.2 第 1 拍）：回身份 + 5 候选 + 2 个 AI 将 + 种子，**不建局**。"""
    registry = _registry()
    draft = registry.doudizhu_draft(_draft_body())

    assert registry.sessions == {}, "候选拍不建局"
    assert draft["seed"] == 0xD0D2, "给了种子就原样用"
    assert draft["landlord_seat"] in {0, 1, 2}
    assert len(draft["candidates"]) == 5, draft
    assert len(draft["ai_heroes"]) == 2, draft
    assert len(set(_true_names(draft["candidates"]))) == 5, "5 个候选是 5 个不同真名"
    ai_names = _true_names(draft["ai_heroes"])
    assert len(set(ai_names)) == 2, "两 AI 不同真名"
    assert set(ai_names).isdisjoint(set(_true_names(draft["candidates"]))), "AI 从 5 之外抽"
    enabled = set(enabled_hero_ids())
    assert set(draft["candidates"]) | set(draft["ai_heroes"]) <= enabled, "全部来自启用池"


def test_the_draft_beat_generates_a_seed_when_none_is_given_and_the_submit_reuses_it() -> None:
    """种子留空 ⇒ 候选拍生成并随响应返回；提交拍用同一粒种子建局（spec §3.4）。"""
    registry = _registry()
    request = _draft_body()
    request.pop("seed")
    draft = registry.doudizhu_draft(request)

    assert isinstance(draft["seed"], int) and not isinstance(draft["seed"], bool)
    assert 0 <= draft["seed"] < 1 << 64
    again = registry.doudizhu_draft({**request, "seed": draft["seed"]})
    assert again["candidates"] == draft["candidates"]
    assert again["landlord_seat"] == draft["landlord_seat"]
    assert again["ai_heroes"] == draft["ai_heroes"]

    session = registry.create(
        _submit_body({**request, "seed": draft["seed"]}, draft, draft["candidates"][0])
    )
    assert session.seed == draft["seed"], "两拍共用同一粒种子"
    assert len(registry.sessions) == 1


def test_the_same_seed_and_inputs_draw_the_same_candidates_and_identity() -> None:
    """同种子同输入 ⇒ 同一地主席位、同一 5 个候选、同一 2 个 AI 将（spec §1.5）。"""
    registry = _registry()
    body = _draft_body(my_hero="jie_guanyu", banned_heroes=["guanyu"])
    first = registry.doudizhu_draft(body)
    second = registry.doudizhu_draft(body)

    assert first == second, "两拍 / 两次候选拍必须抽到同一份签"


def test_the_landlord_seat_comes_from_the_identity_substream_uniformly() -> None:
    """地主席位 = 本局种子的 `identity` 子流（spec §1.1 / §3.4）——均匀随机、不写死座位。"""
    registry = _registry()
    drawn: set[int] = set()
    for seed in range(1, 41):
        draft = registry.doudizhu_draft(_draft_body(seed=seed))
        expected = RandomSource(seed).substream("identity").randbelow(3)
        assert draft["landlord_seat"] == expected, f"种子 {seed} 的地主席位要走 identity 子流"
        expected_identities = [
            "enemy" if seat == expected else "ally" for seat in range(3)
        ]
        assert draft["identities"] == expected_identities
        drawn.add(draft["landlord_seat"])
    assert drawn == {0, 1, 2}, f"40 粒种子只抽到 {sorted(drawn)}：地主席位不是均匀随机"


def test_the_five_one_one_gate_needs_seven_true_names_without_a_pick() -> None:
    """点将关：真名池 ≥ 7 才够 5 候选 + 2 AI；6 个 ⇒ 「数量不足（5+1+1）」（Q18）。"""
    groups = _true_name_groups()
    registry = _registry()

    seven = _draft_body(banned_heroes=_ban_outside(groups, 7))
    draft = registry.doudizhu_draft(seven)
    assert len(draft["candidates"]) == 5 and len(draft["ai_heroes"]) == 2
    assert registry.sessions == {}

    six = _draft_body(banned_heroes=_ban_outside(groups, 6))
    with pytest.raises(ValueError) as caught:
        registry.doudizhu_draft(six)
    assert FIVE_ONE_ONE in str(caught.value), str(caught.value)
    assert "真名" in str(caught.value), "拒绝理由要说得清是哪一份池不够"
    assert registry.sessions == {}, "拒绝路径不得留下半局会话"

    status, payload = _post_with_the_real_handler(registry, "/api/doudizhu/draft", six)
    assert status == 400
    assert FIVE_ONE_ONE in payload["error"], payload


def test_the_five_one_one_gate_with_a_pick_needs_six_other_true_names() -> None:
    """点将开：`|真名池 \\ {被点真名}| ≥ 6`（被点真名占 7 个名额里的 1 个，Q12 / Q18）。"""
    groups = _true_name_groups()
    registry = _registry()
    picked = groups[0][1][0]

    # 7 个真名，被点真名在池里 ⇒ 池 \ {被点真名} = 6 ⇒ 收。
    enough = _draft_body(my_hero=picked, banned_heroes=_ban_outside(groups, 7))
    draft = registry.doudizhu_draft(enough)
    assert draft["candidates"][0] == picked, "被点版本固定为第 1 个候选"
    assert len(_true_name_groups()) > 7

    # 6 个真名，被点真名在池里 ⇒ 池 \ {被点真名} = 5 ⇒ 拒。
    short = _draft_body(my_hero=picked, banned_heroes=_ban_outside(groups, 6))
    with pytest.raises(ValueError) as caught:
        registry.doudizhu_draft(short)
    assert FIVE_ONE_ONE in str(caught.value), str(caught.value)


def test_a_point_pick_that_is_fully_banned_still_takes_slot_one_and_counts_its_own_slot() -> None:
    """点将忽略禁将（被点的真名全禁也照发），且它占 7 个名额里的 1 个（Q12 / Q18）。

    被点真名**不在**真名池里 ⇒ `|真名池 \\ {被点真名}| = |真名池|`；6 个可用真名就够
    （被点占第 7 格），4 个随机候选 + 2 个 AI 将其余 6 个真名正好分完。
    """
    groups = _true_name_groups()
    registry = _registry()
    picked_group = groups[0]
    picked = picked_group[1][0]
    groups = groups[1:]  # 真名池从第 2 个真名起算
    ban = list(picked_group[1]) + _ban_outside(groups, 6)
    body = _draft_body(my_hero=picked, banned_heroes=ban)
    draft = registry.doudizhu_draft(body)

    assert draft["candidates"][0] == picked, "被点版本（哪怕全禁）固定为第 1 候选"
    assert picked_group[0] not in _true_names(draft["candidates"][1:]), "其余 4 个避开被点真名"
    names = _true_names(draft["candidates"][1:]) + _true_names(draft["ai_heroes"])
    assert len(names) == 6 and len(set(names)) == 6
    assert set(names) == {name for name, _versions in groups[:6]}, "6 个可用真名刚好分完"
    assert len(draft["candidates"]) == 5 and len(draft["ai_heroes"]) == 2

    # 只剩 5 个可用真名 ⇒ |真名池 \ {被点真名}| = 5 ⇒ 拒。
    too_short = _draft_body(my_hero=picked, banned_heroes=list(picked_group[1]) + _ban_outside(groups, 5))
    with pytest.raises(ValueError) as caught:
        registry.doudizhu_draft(too_short)
    assert FIVE_ONE_ONE in str(caught.value), str(caught.value)


def test_the_bans_pick_the_versions_and_never_the_banned_ones() -> None:
    """禁将是**版本粒度**（spec §1.5）：每个可用真名只留一版时，候选 / AI 只能落到那一版。"""
    groups = _true_name_groups()
    registry = _registry()
    kept: dict[str, str] = {}
    ban: list[str] = []
    for name, versions in groups[:7]:
        kept[name] = versions[0]
        ban.extend(versions[1:])
    ban.extend(_ban_outside(groups, 7))
    draft = registry.doudizhu_draft(_draft_body(banned_heroes=ban))

    dealt = draft["candidates"] + draft["ai_heroes"]
    assert set(dealt) == set(kept.values()), "7 个真名各留一版 ⇒ 候选 + AI 正好是那 7 版"
    assert len(set(_true_names(draft["candidates"]))) == 5
    assert set(_true_names(draft["ai_heroes"])).isdisjoint(_true_names(draft["candidates"]))
    assert set(_true_names(draft["candidates"]) + _true_names(draft["ai_heroes"])) == set(kept)


def test_an_unknown_ban_or_pick_is_refused_before_any_draw() -> None:
    """未知禁将 / 未知点将 ⇒ 可读的 400，抽签一个数都不取（与既有建局同一条 fail-closed）。"""
    registry = _registry()

    with pytest.raises(ValueError) as banned:
        registry.doudizhu_draft(_draft_body(banned_heroes=["nobody"]))
    assert "nobody" in str(banned.value)

    with pytest.raises(ValueError) as picked:
        registry.doudizhu_draft(_draft_body(my_hero="nobody"))
    assert "nobody" in str(picked.value)

    # 点将只能点**启用池**里的版本（沿用既有「手选必须在可发的池里」口径）。
    enabled = set(enabled_hero_ids())
    all_heroes = [hero.id for table in load_hero_tables() for hero in table.heroes]
    disabled = next(hero_id for hero_id in all_heroes if hero_id not in enabled)
    with pytest.raises(ValueError) as unavailable:
        registry.doudizhu_draft(_draft_body(my_hero=disabled))
    assert disabled in str(unavailable.value)


@pytest.mark.parametrize("landlord", [0, 1, 2])
@pytest.mark.parametrize("human_seat", [0, 1, 2])
def test_the_submitted_table_takes_its_shape_from_the_draft(
    landlord: int, human_seat: int
) -> None:
    """提交拍（spec §3.2 第 2 拍）：身份 / `first_seat` / `principal` / 地主 +1 / grants / 3 将。

    地主席位与人类座位互相独立地参数化（玩家可能在任一席、可能是地主也可能是农民）。
    """
    seed = _seed_with_landlord(landlord)
    registry = _registry()
    request = _draft_body(seed=seed, human_seat=human_seat)
    draft = registry.doudizhu_draft(request)
    assert draft["landlord_seat"] == landlord
    chosen = draft["candidates"][2]
    session = registry.create(_submit_body(request, draft, chosen))
    config = session.rule_config

    assert config.mode is Mode.PVE, "斗地主是 PvE 的变体，不新开 Mode"
    assert config.player_count == 3
    assert config.pve is not None and config.pve.variant == "doudizhu"
    assert config.first_seat == landlord, "地主座位 = 先手座位（spec §1.1）"
    expected_identities = tuple(
        ENEMY if seat == landlord else ALLY for seat in range(3)
    )
    assert config.pve.identities == expected_identities, "恰 1 地主（敌）+ 2 农民（友）"
    allies = [seat for seat in range(3) if expected_identities[seat] is ALLY]
    assert config.pve.principal == min(allies), "principal = 最低座号友（占位；Q20）"
    assert config.pve.protected_ally is None
    assert config.pve.victory.kind is PveVictoryKind.ROUT
    assert config.pve.victory.rounds is None
    assert config.pve.boss is None

    ai_seats = [seat for seat in range(3) if seat != human_seat]
    expected_heroes = [""] * 3
    expected_heroes[human_seat] = chosen
    for seat, hero_id in zip(ai_seats, draft["ai_heroes"]):
        expected_heroes[seat] = hero_id
    assert [seat_spec.hero for seat_spec in config.pve.seats] == expected_heroes
    assert session.hero_assignments == tuple(expected_heroes), "最终 3 将就是 header 里的 3 席"

    for seat, seat_spec in enumerate(config.pve.seats):
        hero = hero_by_id(seat_spec.hero)
        base_hp = hero.hp_max if hero.hp is None else hero.hp
        assert seat_spec.hp_max == hero.hp_max
        if seat == landlord:
            assert seat_spec.hp_max_bonus == 1, "地主体力上限 +1（spec §1.2 / Q3）"
            assert seat_spec.hp == base_hp + 1, "地主初始体力 +1"
        else:
            assert seat_spec.hp_max_bonus == 0
            assert seat_spec.hp == base_hp

    grants = {grant.id: grant for grant in config.pve.grants}
    assert set(grants) == {"mode.doudizhu.feiyang", "mode.doudizhu.bahu"}
    assert {grant.seat for grant in grants.values()} == {landlord}
    assert {grant.kind for grant in grants.values()} == {"global"}, "模式规则技能走 global 档"

    landlord_player = session.engine.state.player(landlord)
    landlord_hero = hero_by_id(expected_heroes[landlord])
    landlord_hp = landlord_hero.hp_max if landlord_hero.hp is None else landlord_hero.hp
    assert landlord_player.identity is ENEMY
    assert landlord_player.hp == landlord_hp + 1, "引擎里地主初始体力 +1"
    assert landlord_player.hp_max == landlord_hero.hp_max + 1, "引擎里地主上限 +1"
    assert landlord_player.global_skills == ["mode.doudizhu.feiyang", "mode.doudizhu.bahu"]
    for seat in allies:
        assert session.engine.state.player(seat).identity is ALLY
        assert session.engine.state.player(seat).global_skills == []


def test_the_submitted_header_and_journal_carry_the_three_heroes_and_their_identities() -> None:
    """header 进最终 3 将 + 身份；身份照发 `identity_deal`（spec §1.6 / §3.2）。"""
    registry = _registry()
    request = _draft_body()
    draft = registry.doudizhu_draft(request)
    chosen = draft["candidates"][0]
    session = registry.create(_submit_body(request, draft, chosen))
    header = json.loads(record_json(session.records()[0]))

    assert header["kind"] == "header"
    pve = header["rule_config"]["pve"]
    assert pve["variant"] == "doudizhu"
    assert [seat["hero"] for seat in pve["seats"]] == list(session.hero_assignments)
    assert header["rule_config"]["first_seat"] == draft["landlord_seat"]
    assert header["rule_config"]["pve"]["identities"] == draft["identities"]

    deals = {
        record.seat: record.identity.value
        for record in session.records()
        if getattr(record, "delta_type", None) == "identity_deal"
    }
    assert deals == {
        seat: ("enemy" if seat == draft["landlord_seat"] else "ally") for seat in range(3)
    }, "身份由配置给出，记录流照发 identity_deal（全员明置）"


def test_the_candidate_list_never_lands_in_the_header_or_the_journal() -> None:
    """5 个候选名单**不落** header / 记录流（spec §1.5 / §3.2 / Q13）：只有最终 3 将进 header。"""
    registry = _registry()
    request = _draft_body()
    draft = registry.doudizhu_draft(request)
    chosen = draft["candidates"][0]
    session = registry.create(_submit_body(request, draft, chosen))

    header_text = record_json(session.records()[0])
    journal_text = dump_journal(session.records())
    final_three = {chosen, *draft["ai_heroes"]}
    assert len(final_three) == 3
    for candidate in draft["candidates"]:
        if candidate in final_three:
            continue
        assert candidate not in header_text, f"落选的候选 {candidate} 不该进 header"
        assert candidate not in journal_text, f"落选的候选 {candidate} 不该进记录流"
    assert '"candidates"' not in header_text
    for hero_id in final_three:
        assert f'"{hero_id}"' in header_text, f"最终 3 将 {hero_id} 要进 header"


def test_create_session_is_not_passed_the_pick_or_the_bans_on_the_doudizhu_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """建局时**不传** `my_hero` / `banned_heroes` 给 `create_session`（`pve.seats` 非空会拒收）。

    两个输入已在候选拍被服务端消化；`create_session` 只收 `rule_config=...` + 种子 /
    人类座位 / AI 档位那套公共参数（spec §3.2 末条）。
    """
    from sgs_web import serve as serve_module

    seen: dict[str, object] = {}
    real_create_session = serve_module.create_session

    def spy(**kwargs: object):
        seen.update(kwargs)
        return real_create_session(**kwargs)

    monkeypatch.setattr(serve_module, "create_session", spy)
    registry = _registry()
    request = _draft_body(my_hero="jie_guanyu", banned_heroes=["guanyu"])
    draft = registry.doudizhu_draft(request)
    chosen = draft["candidates"][0]
    registry.create(_submit_body(request, draft, chosen))

    assert "my_hero" not in seen, "候选拍已经消化了 my_hero，建局不得再传"
    assert "banned_heroes" not in seen, "候选拍已经消化了 banned_heroes，建局不得再传"
    assert "hero_pool" not in seen and "heroes" not in seen
    rule_config = seen["rule_config"]
    assert isinstance(rule_config, RuleConfig)
    assert len(rule_config.pve.seats) == 3, "3 个座位由 PveConfig.seats 点名"
    assert seen["seed"] == draft["seed"]
    assert seen["human_seat"] == request["human_seat"]
    assert seen["ai"] == request["ai"]


def test_the_three_seat_entry_replaces_only_the_old_rejection() -> None:
    """`player_count == 3` 走斗地主分支，但 `validate_rule_config` 仍拒 3 人身份 / 无身份局。

    - 提交拍没有 `chosen_hero` / 没带候选拍的种子 ⇒ 可读的 400，不建局；
    - `chosen_hero` 不在同一份签的 5 个候选里 ⇒ 拒（服务端自己重抽，不信客户端名单）；
    - `validate_rule_config({"player_count": 3})` 仍拒（spec §3.1）。
    """
    registry = _registry()

    without_choice = _draft_body()
    with pytest.raises(ValueError) as no_choice:
        registry.create(without_choice)
    assert "chosen_hero" in str(no_choice.value)
    assert registry.sessions == {}

    request = _draft_body()
    draft = registry.doudizhu_draft(request)
    with pytest.raises(ValueError) as no_seed:
        registry.create(
            {**request, "chosen_hero": draft["candidates"][0], "seed": None}
        )
    assert "seed" in str(no_seed.value) or "种子" in str(no_seed.value)
    with pytest.raises(ValueError) as not_candidate:
        registry.create(_submit_body(request, draft, draft["ai_heroes"][0]))
    assert "候选" in str(not_candidate.value)
    assert registry.sessions == {}

    with pytest.raises(DataLoadError):
        validate_rule_config({"player_count": 3})
    with pytest.raises(DataLoadError):
        validate_rule_config({"player_count": 3, "mode": "identity"})
    with pytest.raises(ValueError) as wrong_count:
        registry.doudizhu_draft(_draft_body(player_count=2))
    assert "3" in str(wrong_count.value)


def test_the_draft_endpoint_answers_over_http_and_the_submit_creates_the_session() -> None:
    """端到端：`POST /api/doudizhu/draft` 200（无 session_id）→ `POST /api/sessions` 200（3 人）。"""
    registry = _registry()
    request = _draft_body()
    status, draft = _post_with_the_real_handler(registry, "/api/doudizhu/draft", request)
    assert status == 200, draft
    assert "session_id" not in draft, "候选拍不建局"
    assert len(draft["candidates"]) == 5 and len(draft["ai_heroes"]) == 2
    assert registry.sessions == {}

    status, view = _post_with_the_real_handler(
        registry, "/api/sessions", _submit_body(request, draft, draft["candidates"][0])
    )
    assert status == 200, view
    assert view["player_count"] == 3
    assert view["heroes"][request["human_seat"]] == draft["candidates"][0]
    assert len(registry.sessions) == 1


# ---------------------------------------------------------------------------
# 6) 评审修复（票 09）：JS 安全种子 / 点将可改选 / 地主的模式技能进技能清单与详情
#
# 缝同第 5 节：候选拍 / 提交拍的公开面、会话的 `rule_config` / header / 记录流，以及
# 接入层的技能载荷（`build_skills` = 按钮区清单；`seat_skill_display` = 详情清单，
# `visible_snapshot` 的 `players[].skills` 就是它）。全部走真实生产路径。
# ---------------------------------------------------------------------------


def test_a_generated_seed_survives_the_js_number_round_trip() -> None:
    """候选拍现生成的种子 < 2**53（评审修复 1 / spec §3.4）：浏览器数字往返不取整。

    `doudizhu_draft` 留空种子时用 `new_seed()` 的熵，但回包要经 `JSON.parse` →
    提交拍 `JSON.stringify` 走一遭——JS 的数字是 IEEE-754 双精度，`2**53` 及以上的整数
    会被取整，两拍就不是同一粒种子（候选重抽对不上 ⇒ `chosen_hero ∉ 候选`）。故生成时
    掩到 53 位；`int(float(seed))` 就是 JS 数字往返的语义。
    """
    registry = _registry()
    request = _draft_body()
    request.pop("seed")
    draft = registry.doudizhu_draft(request)
    seed = draft["seed"]

    assert isinstance(seed, int) and not isinstance(seed, bool)
    assert 0 <= seed < 2**53, f"服务端现生成的种子要落在 JS 安全整数区间：{seed}"
    js_seed = int(float(seed))
    assert js_seed == seed, "JS 数字往返（JSON.parse / JSON.stringify）不得取整这粒种子"
    assert json.loads(json.dumps(seed)) == seed

    again = registry.doudizhu_draft({**request, "seed": js_seed})
    assert again["candidates"] == draft["candidates"], "JS 往返后的种子仍抽同一份候选"
    assert again["landlord_seat"] == draft["landlord_seat"]
    assert again["ai_heroes"] == draft["ai_heroes"]

    session = registry.create(
        _submit_body({**request, "seed": js_seed}, draft, draft["candidates"][0])
    )
    assert session.seed == seed, "提交拍拿到的就是候选拍那粒种子"


def test_a_caller_supplied_seed_still_takes_the_full_64_bit_range() -> None:
    """调用方给的种子仍按 `[0, 2**64)` 的完整值域收（评审修复 1 的另一半）。

    只有**现生成**的种子被掩到 53 位；用户手填的 64 位种子照旧原样用（两拍都带同一粒），
    `2**64` 越界仍然 400。
    """
    registry = _registry()
    seed = (1 << 64) - 1
    request = _draft_body(seed=seed)
    draft = registry.doudizhu_draft(request)
    assert draft["seed"] == seed, "调用方给的种子不得被掩 / 改写"

    session = registry.create(_submit_body(request, draft, draft["candidates"][-1]))
    assert session.seed == seed
    assert session.rule_config.pve.variant == "doudizhu"

    with pytest.raises(ValueError) as too_big:
        registry.doudizhu_draft(_draft_body(seed=1 << 64))
    assert "2**64" in str(too_big.value)


def test_a_point_pick_can_be_swapped_for_another_candidate_at_submit() -> None:
    """点将开 = 第 1 候选固定为被点版本，但玩家仍 5 选 1、**可改选**（spec §1.5 / Q12）。

    这是「点将首位可改选」的后半：候选拍回包里第 1 位是被点版本（`jie_guanyu`），提交拍
    选第 3 位 ⇒ 玩家席 / header 的 3 将带的是改选后的那一个；被点但没选的版本不落进这一局。
    """
    registry = _registry()
    request = _draft_body(my_hero="jie_guanyu")
    draft = registry.doudizhu_draft(request)
    assert draft["candidates"][0] == "jie_guanyu", "被点版本固定为第 1 个候选"

    chosen = draft["candidates"][2]
    assert chosen != "jie_guanyu", "夹具失效：第 3 个候选不能还是被点的那一版"
    session = registry.create(_submit_body(request, draft, chosen))
    human_seat = request["human_seat"]

    assert session.hero_assignments[human_seat] == chosen, "玩家席 = 改选后的那一个版本"
    assert "jie_guanyu" not in session.hero_assignments, "被点但改选的版本不落进这一局"
    header = json.loads(record_json(session.records()[0]))
    seats = header["rule_config"]["pve"]["seats"]
    assert [seat["hero"] for seat in seats] == list(session.hero_assignments)
    assert seats[human_seat]["hero"] == chosen, "header 的玩家席也带改选后的那一版"


def test_the_landlord_sees_the_two_mode_skills_in_his_skill_list_and_detail() -> None:
    """§1.3「在地主的技能清单 / 详情里出现」：地主两条模式技能在两个清单里都在，农民没有。

    走**真实生产路径**：提交拍建局 → `registry.view(...)` 的整份载荷（HTTP 层发的就是它）：

    - 技能清单（按钮区）= `build_skills(session, seat)`（载荷顶层 `skills` 是查看者那一位）；
    - 详情清单 = `seat_skill_display(session, seat)`——`payload["snapshot"]["players"][seat]["skills"]`
      就是它（详情模态读的就是这一格；这一格正是评审修复 1 往 `seat_skill_display` 补的
      `GLOBAL` 实例）。

    地主席两条都在（`mode.doudizhu.feiyang` / `mode.doudizhu.bahu`），短名走
    `descriptions.json:skill_names` 的 飞扬 / 跋扈，描述是 `display_skill_description`
    的全文（不是短名、不是占位）；两个农民一个都没有（地主专属，不挂武将牌）。
    """
    seed = _seed_with_landlord(2)
    registry = _registry()
    request = _draft_body(seed=seed, human_seat=0)
    draft = registry.doudizhu_draft(request)
    landlord = draft["landlord_seat"]
    assert landlord == 2
    session = registry.create(_submit_body(request, draft, draft["candidates"][0]))

    payload = registry.view(session, after=-1, logs_after=0)
    detail_by_seat = [player["skills"] for player in payload["snapshot"]["players"]]
    assert detail_by_seat == [
        seat_skill_display(session, seat) for seat in range(3)
    ], "载荷里的详情技能就是 seat_skill_display（详情模态读这一格）"
    viewer_skills = payload["skills"]
    assert viewer_skills == build_skills(session, request["human_seat"]), (
        "载荷顶层 skills = 查看者（人类座位）的按钮区清单"
    )
    expected = {
        "mode.doudizhu.feiyang": "飞扬",
        "mode.doudizhu.bahu": "跋扈",
    }
    free_text = {
        "mode.doudizhu.feiyang": "判定阶段开始时",
        "mode.doudizhu.bahu": "准备阶段开始时",
    }
    for seat in range(3):
        lists = (
            ("技能清单", build_skills(session, seat)),
            ("详情清单", seat_skill_display(session, seat)),
            ("载荷详情", detail_by_seat[seat]),
        )
        for label, entries in lists:
            found = {entry["skill_id"]: entry for entry in entries}
            if seat != landlord:
                assert set(found).isdisjoint(expected), (
                    f"农民座位 {seat} 的{label}不该有地主的模式技能：{sorted(found)}"
                )
                continue
            for skill_id, short_name in expected.items():
                assert skill_id in found, (
                    f"地主座位 {seat} 的{label}缺模式技能 {skill_id}：{sorted(found)}"
                )
                entry = found[skill_id]
                assert entry["name"] == short_name, f"{skill_id} 的显示短名要是「{short_name}」"
                assert entry["description"] == display_skill_description(skill_id), (
                    f"{skill_id} 的描述要是服务端那一条全文（与 /api/heroes 同源）"
                )
                assert free_text[skill_id] in entry["description"], (
                    f"{skill_id} 的描述全文里要读得到规则要点：{entry['description']!r}"
                )
            # 载体是 MODE（不挂武将牌）；飞扬非锁定 / 跋扈锁定，与技能定义一致。
            assert found["mode.doudizhu.feiyang"]["carrier"] == "MODE"
            assert found["mode.doudizhu.bahu"]["carrier"] == "MODE"
            assert found["mode.doudizhu.feiyang"]["locked"] is False
            assert found["mode.doudizhu.bahu"]["locked"] is True
    # 查看者是人类座位 0（这一粒种子的农民）：载荷顶层 skills 里同样没有地主的模式技能。
    assert {entry["skill_id"] for entry in viewer_skills}.isdisjoint(expected)


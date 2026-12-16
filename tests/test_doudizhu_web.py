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

票 09 会接着在这份文件上写入口 / 5 选 1：``_doudizhu_rule_config`` /
``_doudizhu_session`` / ``_play_to_end`` 是给那批用例留的公共夹具（地主座位可参数化）。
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
    Identity,
    Mode,
    PveConfig,
    PveVictory,
    PveVictoryKind,
    RuleConfig,
)
from sgs_web.projection import visible_snapshot  # noqa: E402
from sgs_web.replay import load_run, save_run  # noqa: E402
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
    """打完一局 → 落一份录像 → 读回回放载荷（走 `save_run` / `load_run` 的真实产出路径）。"""
    _play_to_end(session)
    assert session.finished, "驱动没把这一局走完"
    save_run(tmp_path, session)
    name = next(path.stem for path in tmp_path.glob("*.jsonl"))
    return load_run(tmp_path, name)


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
# 4) 前端：回放页按 `pve_variant` 把 友 / 敌 显示成 民 / 主
# ---------------------------------------------------------------------------

_STATIC_DIR = REPO_ROOT / "tools" / "sgs_web" / "static"

_REPLAY_LABEL_PROBE = r"""
import { readFileSync } from "node:fs";
import vm from "node:vm";

/* doudizhu 票 10 / spec §2.6：回放页座位行的身份标签（真 `interaction.js` + `replay.js`）。
 *
 * 只起一个够 `renderReplaySeats` 用的最小 DOM 垫片（createElement / classList /
 * setAttribute / innerHTML / appendChild），两份脚本从 `static/` 读**真文件**。
 * 每个座位画成什么由服务端那份回放对象（`variant` + 逐座 `identity`）决定。
 */
function makeEl(tag) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    className: "",
    textContent: "",
    innerHTML: "",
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
  };
  return el;
}

let seatsBox = makeEl("div");
const context = vm.createContext({
  console,
  document: {
    getElementById: (id) => (id === "r-seats" ? seatsBox : null),
    createElement: makeEl,
    documentElement: { setAttribute() {} },
  },
  location: { search: "" },
});
context.globalThis = context;
context.window = context;
context.$ = (id) => context.document.getElementById(id);
context.heroDisplayName = (id) => (id ? `武将:${id}` : "");
for (const name of ["interaction.js", "replay.js"]) {
  vm.runInContext(readFileSync(`tools/sgs_web/static/${name}`, "utf8"), context, {
    filename: name,
  });
}

const seat = (identity) => ({
  hand: [], equip: [], judge: [],
  hp: 4, hpMax: 4, armor: 0, alive: true, identity,
});

const render = (variant, identities) => {
  seatsBox = makeEl("div");
  context.__replay = {
    meta: { heroes: identities.map(() => null), human_seat: 0 },
    variant,
    seats: identities.map(seat),
  };
  vm.runInContext("renderReplaySeats(__replay)", context);
  return Array.from(seatsBox.children).map((node) => {
    const match = String(node.innerHTML).match(/身份 ([^<]*)/);
    return match ? match[1].trim() : "?";
  });
};

process.stdout.write(JSON.stringify({
  doudizhu: render("doudizhu", ["ally", "ally", "enemy"]),
  identity: render(null, ["lord", "loyalist", "rebel", "renegade"]),
  plainPve: render(null, ["ally", "enemy"]),
  doudizhuKeeps4: render("doudizhu", ["lord"]),
}));
"""


def _replay_label_probe() -> dict[str, list[str]]:
    """跑真 `interaction.js` + `replay.js` 画三个座位的回放行，返回逐座的「身份 X」。"""
    node = shutil.which("node")
    assert node is not None, "本测试需要 node（门禁的 ui_smoke 同源依赖）"
    with tempfile.TemporaryDirectory() as workdir:
        probe = Path(workdir) / "replay_label_probe.mjs"
        probe.write_text(_REPLAY_LABEL_PROBE, encoding="utf-8")
        result = subprocess.run(
            [node, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert result.returncode == 0, (
        f"回放标签探针失败（exit {result.returncode}）：\nstdout:\n{result.stdout}\n"
        f"stderr:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_the_replay_page_shows_min_and_zhu_for_a_doudizhu_run() -> None:
    """回放页（真脚本）：``variant == "doudizhu"`` 的 友 / 敌 显示 民 / 主。

    - 斗地主：两个农民 民、地主 主（与活牌桌同一映射，spec §2.6）；
    - 身份局四身份不动（``identityLabel`` 仍是那一份）；
    - 没有 ``variant`` 的普通 PVE 保持旧回落（映射不外溢——活牌桌的 友 / 敌 由服务端
      ``identity_label`` 给，回放这一格本票只加斗地主那一档）。
    """
    lines = _replay_label_probe()

    assert lines["doudizhu"] == ["民", "民", "主"]
    assert lines["identity"] == ["主公", "忠臣", "反贼", "内奸"], "身份局四身份不动"
    assert lines["plainPve"] == ["ally", "enemy"], "映射只认 variant == doudizhu"
    assert lines["doudizhuKeeps4"] == ["主公"], "斗地主变体只改 PvE 的友 / 敌两格"


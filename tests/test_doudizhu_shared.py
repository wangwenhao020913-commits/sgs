"""斗地主共享发牌器 + 命名批次（ai-qeval 票 02 / spec §2.2–2.3、§2.9）。

落点 = 两个公开面：

1. **共享发牌器**（`tools/sgs_doudizhu`）：一份无网页依赖的产品发牌 / 建局纯函数；
   `tools/sgs_web/serve.py` 只 re-export 同一对象（不再定义第二份）。同种子同输入的网页
   两拍（`GameRegistry.doudizhu_draft` / `create`）与新函数**逐字段相等**。
2. **命名批次**（`tools/ai_eval/seeds.py`）：`qeval-train-1` 500 / `qeval-dev-1` 128 /
   `qeval-gold-1` 25 / `qeval-sealed-1` 768 / `qeval-sealed-2` 768（票 06 换卷）；名字派生、
   固定、可复现、与已登记种子带互斥；名字与种子批 sha256 登记在
   `docs/agents/ai-qeval.md` §1（并抄进 `ai-versions.md` §3）。

夹具语义（`tests/test_doudizhu.py` 的 `seed % 3` 机械批）不改，也不在本文件里测。
"""

from __future__ import annotations

import ast
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    """把 ``tools/`` 与 ``src/`` 放进 ``sys.path``（幂等；与 `test_doudizhu_web.py` 同一份）。"""
    for entry in (ROOT / "tools", ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

from sgs.data import (  # noqa: E402
    Identity,
    Mode,
    PveVictoryKind,
    SkillGrant,
    enabled_hero_ids,
    hero_by_id,
)
from sgs_doudizhu import (  # noqa: E402
    ALL_AI_SEAT,
    DOUDIZHU_AI_COUNT,
    DOUDIZHU_CANDIDATE_COUNT,
    DOUDIZHU_DECK_PROFILE,
    DOUDIZHU_FIVE_ONE_ONE,
    DOUDIZHU_MODE_SKILLS,
    DOUDIZHU_PLAYER_COUNT,
    doudizhu_all_ai_config,
    doudizhu_draw,
    doudizhu_rule_config,
)
import sgs_doudizhu  # noqa: E402
import sgs_web.serve as web_serve  # noqa: E402
from ai_eval import (  # noqa: E402
    AiEvalSpecError,
    QEVAL_BATCHES,
    REGISTERED_SEED_BANDS,
    TEACHER_BATCHES,
    VEVAL_BATCHES,
    derive_qeval_batch,
    derive_teacher_batch,
    derive_veval_batch,
    is_registered_band_seed,
)
from sgs_web.serve import GameRegistry  # noqa: E402

DRAW_FIELDS = ("seed", "landlord_seat", "identities", "candidates", "ai_heroes")

QEVAL_SIZES = {
    "qeval-train-1": 500,
    "qeval-dev-1": 128,
    "qeval-gold-1": 25,
    "qeval-sealed-1": 768,
    "qeval-sealed-2": 768,
}
"""spec §2.3 / §8.1 签收的命名批次与副数（写死，不由调用方给；sealed-2 = 票 06 换卷）。"""

QEVAL_SHA256 = {
    "qeval-train-1": "071f2ae1969fc0e46ec4048b6024b43563c365e3442c53becbea0d6eee40fd1c",
    "qeval-dev-1": "5da6c7e15e9d52a40b80f6043631ee312201d1010ed9121373610c72b4752e25",
    "qeval-gold-1": "d05546586cd8cfd92a6ea01a3f092372e0e9dd9f432b397b1a2ae2627043a0f9",
    "qeval-sealed-1": "aaa310fd59a712fd2bed11baf6895a0f294e7cf306ca34577f1560c314b64f8b",
    "qeval-sealed-2": "26570714dd9072eb67a6cfc1c03eac56da3c12c340845c8ffaf3546d4c166273",
}
"""各批的种子批 sha256 金值（排序后逐行 ``"<seed>\\n"`` 的 SHA-256；改派生即红）。"""

VVAL_SIZES = {"vval-1": 256}
"""V 读数独立验证批（ai-value 票 02 / spec §2.4；256 副、全参照；副数写死）。"""

VVAL_SHA256 = {
    "vval-1": "f8f6a6d0a9a89e02e8c379a1bb01388e5924236104a82983e447b4b26ff22d6a",
}
"""V 验证批的种子批 sha256 金值（与 Q 批同一摘要口径；改派生即红）。"""

TEACHER_SIZES = {
    "ddz-teacher-pilot-2": 600,
    "ddz-teacher-pilot-3": 600,
}
"""教师训练专用命名批（ai-v18-pilot2 票 02 / ai-v18-v-teacher 票 03；600 副、名字派生、单独闭集）。"""

TEACHER_SHA256 = {
    "ddz-teacher-pilot-2": "db4e3298e247a831c1824ac6cb0c3fbcf49d4caf1b0f595d8525fb3a72181eac",
    "ddz-teacher-pilot-3": "3e96e9babcfbd11d28394e3a33c1922c32966eff28d3db6a91712f9bf5c2deb3",
}
"""训练批的种子批 sha256 金值（spec §4.1 的当前派生核对值；改派生 / 改种子带即红）。"""


def _true_name_groups() -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for hero_id in enabled_hero_ids():
        hero = hero_by_id(hero_id)
        assert hero is not None
        groups.setdefault(hero.true_name, []).append(hero_id)
    return groups


def _draw_request(seed: int) -> dict[str, object]:
    """候选拍的请求体（seed 固定；不含点将 / 禁将的默认形态）。"""
    return {
        "player_count": DOUDIZHU_PLAYER_COUNT,
        "ai": "random",
        "human_seat": 0,
        "seed": seed,
        "timeout_seconds": None,
    }


# ---------------------------------------------------------------------------
# 1) 共享发牌器：一份、无网页依赖、网页重新导出同一对象
# ---------------------------------------------------------------------------


def test_the_shared_dealer_is_defined_once_and_the_web_layer_re_exports_it() -> None:
    """spec §2.2：一份纯函数；`serve` 只 re-export 同一对象（网页不再有第二份定义）。"""
    assert web_serve.doudizhu_draw is sgs_doudizhu.doudizhu_draw
    assert web_serve._doudizhu_rule_config is sgs_doudizhu.doudizhu_rule_config

    defined: dict[str, list[str]] = {}
    for path in sorted((ROOT / "tools").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in (
                "doudizhu_draw",
                "doudizhu_rule_config",
            ):
                defined.setdefault(node.name, []).append(
                    path.relative_to(ROOT).as_posix()
                )
    assert defined == {
        "doudizhu_draw": ["tools/sgs_doudizhu/__init__.py"],
        "doudizhu_rule_config": ["tools/sgs_doudizhu/__init__.py"],
    }, f"抽签 / 建局在 tools/ 里只能有一份定义，实得 {defined}"


def test_the_shared_dealer_has_no_web_dependency() -> None:
    """spec §2.2 / 票 02 验收：共享函数无网页依赖，可在 tool 侧单独跑。"""
    code = """
import sys

class _BlockWeb:
    def find_spec(self, name, path=None, target=None):
        if name == "sgs_web" or name.startswith("sgs_web."):
            raise AssertionError(f"shared dealer imports the web layer: {name}")
        return None

sys.meta_path.insert(0, _BlockWeb())
import sgs_doudizhu

draw = sgs_doudizhu.doudizhu_draw(seed=7)
config = sgs_doudizhu.doudizhu_all_ai_config(seed=7)
assert draw["seed"] == 7
assert config.player_count == 3
assert not any(n == "sgs_web" or n.startswith("sgs_web.") for n in sys.modules)
print("ok")
"""
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(ROOT / "tools"), str(ROOT / "src")]),
    }
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "ok"


def test_the_shared_dealer_keeps_the_product_shape() -> None:
    """产品口径：身份子流 `randbelow(3)`、5 候选 + 2 AI、地主 +1、飞扬 / 跋扈、先手 = 地主。"""
    assert (DOUDIZHU_PLAYER_COUNT, DOUDIZHU_CANDIDATE_COUNT, DOUDIZHU_AI_COUNT) == (3, 5, 2)
    assert DOUDIZHU_DECK_PROFILE == "standard_ex_160"
    assert DOUDIZHU_FIVE_ONE_ONE == "数量不足（5+1+1）"
    assert DOUDIZHU_MODE_SKILLS == ("mode.doudizhu.feiyang", "mode.doudizhu.bahu")
    assert ALL_AI_SEAT == 0

    enabled = set(enabled_hero_ids())
    for seed in (0, 1, 7, 0xD0D2, 123456789):
        draw = doudizhu_draw(seed=seed)
        assert set(draw) == set(DRAW_FIELDS)
        landlord = draw["landlord_seat"]
        assert landlord == _identity_landlord(seed), "地主席位 = identity 子流 randbelow(3)"
        assert draw["identities"] == tuple(
            "enemy" if seat == landlord else "ally" for seat in range(DOUDIZHU_PLAYER_COUNT)
        )
        assert len(draw["candidates"]) == DOUDIZHU_CANDIDATE_COUNT
        assert len(draw["ai_heroes"]) == DOUDIZHU_AI_COUNT
        assert set(draw["candidates"]) | set(draw["ai_heroes"]) <= enabled
        candidate_names = [hero_by_id(hero_id).true_name for hero_id in draw["candidates"]]
        ai_names = [hero_by_id(hero_id).true_name for hero_id in draw["ai_heroes"]]
        assert len(set(candidate_names)) == DOUDIZHU_CANDIDATE_COUNT, "5 候选 5 个不同真名"
        assert len(set(ai_names)) == DOUDIZHU_AI_COUNT, "2 个 AI 将不同真名"
        assert set(ai_names).isdisjoint(candidate_names), "AI 从 5 个候选真名之外抽"


def _identity_landlord(seed: int) -> int:
    from sgs.engine import RandomSource

    return RandomSource(seed).substream("identity").randbelow(DOUDIZHU_PLAYER_COUNT)


# ---------------------------------------------------------------------------
# 2) 网页 / 新函数同种子同输出逐字段相等（候选拍 + 提交拍的 RuleConfig）
# ---------------------------------------------------------------------------


def test_same_seed_web_draft_and_shared_draw_agree_field_by_field(tmp_path) -> None:
    """spec §2.2：同种子同输入，候选拍（`GameRegistry.doudizhu_draft`）逐字段 = 新函数。"""
    registry = GameRegistry(runs_dir=str(tmp_path))
    groups = _true_name_groups()
    picked = sorted(groups)[0]
    picked_hero = groups[picked][0]
    banned = [hero_id for name in sorted(groups)[10:] for hero_id in groups[name]]

    requests = (
        {},
        {"my_hero": picked_hero},
        {"banned_heroes": banned},
    )
    for seed in (0, 1, 7, 0xD0D2, 9100, 9131):
        for overrides in requests:
            body = {**_draw_request(seed), **overrides}
            web = registry.doudizhu_draft(body)
            shared = doudizhu_draw(
                seed=seed,
                my_hero=overrides.get("my_hero"),
                banned_heroes=overrides.get("banned_heroes", ()),
            )
            for field in DRAW_FIELDS:
                expected = shared[field]
                if isinstance(expected, tuple):
                    expected = list(expected)
                assert web[field] == expected, (seed, overrides, field)
            assert web_serve.doudizhu_draw(
                seed=seed,
                my_hero=overrides.get("my_hero"),
                banned_heroes=overrides.get("banned_heroes", ()),
            ) == shared, "网页公开面 re-export 的仍是同一份输出"


def test_same_seed_web_submit_beat_and_shared_rule_config_agree(tmp_path) -> None:
    """提交拍（`GameRegistry.create`）的 `rule_config` = 新函数的 `RuleConfig`（逐字段）。"""
    registry = GameRegistry(runs_dir=str(tmp_path))
    for seed in (0, 1, 0xD0D2):
        draw = doudizhu_draw(seed=seed)
        chosen = draw["candidates"][0]
        shared = doudizhu_rule_config(draw=draw, chosen_hero=chosen, human_seat=0)
        session = registry.create({**_draw_request(seed), "chosen_hero": chosen})

        assert session.rule_config.model_dump() == shared.model_dump()
        assert session.rule_config == shared

        pve = session.rule_config.pve
        assert session.rule_config.mode is Mode.PVE
        assert session.rule_config.player_count == DOUDIZHU_PLAYER_COUNT
        assert session.rule_config.first_seat == draw["landlord_seat"]
        assert pve is not None and pve.variant == "doudizhu"
        assert pve.identities == tuple(Identity(value) for value in draw["identities"])
        assert pve.principal == min(
            seat for seat, side in enumerate(pve.identities) if side is Identity.ALLY
        )
        assert pve.victory.kind is PveVictoryKind.ROUT
        assert [seat.hero for seat in pve.seats] == [
            chosen,
            *draw["ai_heroes"],
        ], "玩家席 = 选中的版本，两个 AI 席按座位升序拿 ai_heroes"
        landlord = draw["landlord_seat"]
        for seat, spec in enumerate(pve.seats):
            hero = hero_by_id(spec.hero)
            base_hp = hero.hp_max if hero.hp is None else hero.hp
            bonus = 1 if seat == landlord else 0
            assert spec.hp_max_bonus == bonus
            assert spec.hp == base_hp + bonus
        assert pve.grants == tuple(
            SkillGrant(seat=landlord, kind="global", id=skill_id)
            for skill_id in DOUDIZHU_MODE_SKILLS
        )


def test_all_ai_config_is_the_seat_0_draw_convention() -> None:
    """spec §2.2 / §8.3：全 AI 抽签席 = seat 0（`candidates[0]`），seat 1 / 2 按序拿 `ai_heroes`。"""
    for seed in (0, 1, 7, 0xD0D2, 9100, 9131):
        draw = doudizhu_draw(seed=seed)
        config = doudizhu_all_ai_config(seed)

        assert config == doudizhu_rule_config(
            draw=draw, chosen_hero=draw["candidates"][0], human_seat=ALL_AI_SEAT
        )
        pve = config.pve
        assert pve is not None
        assert [seat.hero for seat in pve.seats] == [
            draw["candidates"][0],
            draw["ai_heroes"][0],
            draw["ai_heroes"][1],
        ]
        assert config.first_seat == draw["landlord_seat"], "地主先手"
        assert pve.variant == "doudizhu"
        assert pve.victory.kind is PveVictoryKind.ROUT


# ---------------------------------------------------------------------------
# 3) 命名批次：名字派生、副数固定、可复现、与已登记种子带互斥、登记在台账
# ---------------------------------------------------------------------------


def test_qeval_named_batches_are_fixed_reproducible_and_pinned() -> None:
    """五个命名批：副数 / 摘要写死；同一名字两次派生逐字段相等。"""
    assert QEVAL_BATCHES == QEVAL_SIZES
    for name, deals in QEVAL_SIZES.items():
        first = derive_qeval_batch(name)
        second = derive_qeval_batch(name)
        assert first == second, f"{name} 同名字两次派生不一致"
        assert (first.name, first.deals) == (name, deals)
        assert len(first.seeds) == deals
        assert first.seeds == tuple(sorted(first.seeds))
        assert len(set(first.seeds)) == deals
        assert all(0 <= seed < 1 << 64 for seed in first.seeds)
        assert min(first.seeds) >= 97, "下界 97 与判决批同一口径"
        gaps = [b - a for a, b in zip(first.seeds, first.seeds[1:])]
        assert min(gaps) >= 97, "批内间距 ≥ 97 与判决批同一口径"
        digest = hashlib.sha256(
            "".join(f"{seed}\n" for seed in first.seeds).encode("utf-8")
        ).hexdigest()
        assert first.sha256 == digest == QEVAL_SHA256[name]
        assert first.to_dict() == {
            "kind": "named",
            "name": name,
            "deals": deals,
            "sha256": QEVAL_SHA256[name],
        }


def test_qeval_batches_miss_every_registered_seed_band_and_each_other() -> None:
    """与 `ai-versions.md` §3 的每条登记带互斥；各批两两不交。"""
    bands = {
        "趋势带 104..231": range(104, 232),
        "趋势带 1000..1511": range(1000, 1512),
        "趋势带 2000..2319": range(2000, 2320),
        "趋势带 3000..3211": range(3000, 3212),
        "趋势带 4000..4127": range(4000, 4128),
        "趋势带 5000..5127": range(5000, 5128),
        "实机带 7001..7099": range(7001, 7100),
        "PvE 基准种子 6101..6106": range(6101, 6107),
        "PvE 批测带 9000..9031": range(9000, 9032),
        "斗地主批测带 9100..9131": range(9100, 9132),
    }
    assert bands == dict(REGISTERED_SEED_BANDS), "镜像与已登记种子带不一致"

    batches = {name: set(derive_qeval_batch(name).seeds) for name in QEVAL_SIZES}
    for name, seeds in batches.items():
        for label, band in bands.items():
            assert seeds.isdisjoint(band), f"{name} 与 {label} 重叠"
    names = list(batches)
    for index, left in enumerate(names):
        for right in names[index + 1 :]:
            assert batches[left].isdisjoint(batches[right]), f"{left} 与 {right} 重叠"

    sample = next(iter(batches["qeval-gold-1"]))
    assert is_registered_band_seed(sample) is False
    for band in bands.values():
        assert is_registered_band_seed(band.start) is True


def test_unknown_qeval_batch_names_fail_closed() -> None:
    """名字必须在 `QEVAL_BATCHES` 登记；未知名字点名叫错，不静默派生。"""
    with pytest.raises(AiEvalSpecError, match="未知的 Q 尺子命名批"):
        derive_qeval_batch("qeval-train-2")
    with pytest.raises(AiEvalSpecError, match="Q 尺子命名批"):
        derive_qeval_batch("")


def test_vval_batch_is_fixed_reproducible_and_pinned() -> None:
    """V 验证批：名字派生、副数写死 256、可复现、与 Q 批同一口径（下界 / 间距 / sha）。"""
    assert VEVAL_BATCHES == VVAL_SIZES
    assert "vval-1" not in QEVAL_BATCHES, "V 验证批不混进 Q 尺子五批"
    for name, deals in VVAL_SIZES.items():
        first = derive_veval_batch(name)
        second = derive_veval_batch(name)
        assert first == second, f"{name} 同名字两次派生不一致"
        assert (first.name, first.deals) == (name, deals)
        assert len(first.seeds) == deals
        assert first.seeds == tuple(sorted(first.seeds))
        assert len(set(first.seeds)) == deals
        assert all(0 <= seed < 1 << 64 for seed in first.seeds)
        assert min(first.seeds) >= 97, "下界 97 与命名批同一口径"
        gaps = [b - a for a, b in zip(first.seeds, first.seeds[1:])]
        assert min(gaps) >= 97, "批内间距 ≥ 97 与命名批同一口径"
        digest = hashlib.sha256(
            "".join(f"{seed}\n" for seed in first.seeds).encode("utf-8")
        ).hexdigest()
        assert first.sha256 == digest == VVAL_SHA256[name]
        assert first.to_dict() == {
            "kind": "named",
            "name": name,
            "deals": deals,
            "sha256": VVAL_SHA256[name],
        }


def test_vval_batch_misses_every_registered_seed_band_and_each_q_batch() -> None:
    """`vval-1` 与全部已登记种子带、Q 五批两两不交（ai-value 票 02 验收）。"""
    bands = dict(REGISTERED_SEED_BANDS)
    assert len(bands) >= 10, "已登记种子带镜像不应缩水"
    v_seeds = {name: set(derive_veval_batch(name).seeds) for name in VVAL_SIZES}
    for name, seeds in v_seeds.items():
        for label, band in bands.items():
            assert seeds.isdisjoint(band), f"{name} 与 {label} 重叠"
        for q_name in QEVAL_SIZES:
            assert seeds.isdisjoint(
                set(derive_qeval_batch(q_name).seeds)
            ), f"{name} 与 {q_name} 重叠"
    assert is_registered_band_seed(next(iter(v_seeds["vval-1"]))) is False


def test_unknown_vval_batch_names_fail_closed() -> None:
    """V 验证批名字必须在 `VEVAL_BATCHES` 登记；两个注册表互不串名。"""
    with pytest.raises(AiEvalSpecError, match="未知的 V 验证批"):
        derive_veval_batch("vval-2")
    with pytest.raises(AiEvalSpecError, match="未知的 V 验证批"):
        derive_veval_batch("")
    with pytest.raises(AiEvalSpecError, match="Q 尺子命名批"):
        derive_qeval_batch("vval-1")  # vval-1 不属于 Q 尺子命名批
    with pytest.raises(AiEvalSpecError, match="未知的 V 验证批"):
        derive_veval_batch("qeval-dev-1")


def test_teacher_training_batch_is_fixed_reproducible_and_pinned() -> None:
    """训练专用命名批：名字派生、600 副写死、可复现、与命名批同一套派生口径（ai-v18-pilot2 票 02）。"""
    assert TEACHER_BATCHES == TEACHER_SIZES
    assert "ddz-teacher-pilot-2" not in QEVAL_BATCHES, "训练批不并入 Q 五批"
    assert "ddz-teacher-pilot-2" not in VEVAL_BATCHES, "训练批不并入 V 验证批"
    for name, deals in TEACHER_SIZES.items():
        first = derive_teacher_batch(name)
        second = derive_teacher_batch(name)
        assert first == second, f"{name} 同名字两次派生不一致"
        assert (first.name, first.deals) == (name, deals)
        assert first.seeds == tuple(sorted(first.seeds))
        assert len(first.seeds) == len(set(first.seeds)) == deals
        assert all(0 <= seed < 1 << 64 for seed in first.seeds)
        assert min(first.seeds) >= 97, "下界 97 与命名批同一口径"
        gaps = [b - a for a, b in zip(first.seeds, first.seeds[1:])]
        assert min(gaps) >= 97, "批内间距 ≥ 97 与命名批同一口径"
        digest = hashlib.sha256(
            "".join(f"{seed}\n" for seed in first.seeds).encode("utf-8")
        ).hexdigest()
        assert first.sha256 == digest == TEACHER_SHA256[name]
        assert first.to_dict() == {
            "kind": "named",
            "name": name,
            "deals": deals,
            "sha256": TEACHER_SHA256[name],
        }


def test_teacher_batch_misses_registered_bands_and_every_other_batch() -> None:
    """训练批与全部已登记种子带、Q 五批、`vval-1` 两两不交（spec §4.1）。"""
    bands = dict(REGISTERED_SEED_BANDS)
    teacher = {name: set(derive_teacher_batch(name).seeds) for name in TEACHER_SIZES}
    for name, seeds in teacher.items():
        for label, band in bands.items():
            assert seeds.isdisjoint(band), f"{name} 与 {label} 重叠"
        for q_name in QEVAL_SIZES:
            assert seeds.isdisjoint(
                set(derive_qeval_batch(q_name).seeds)
            ), f"{name} 与 {q_name} 重叠"
        for v_name in VVAL_SIZES:
            assert seeds.isdisjoint(
                set(derive_veval_batch(v_name).seeds)
            ), f"{name} 与 {v_name} 重叠"
        assert is_registered_band_seed(next(iter(seeds))) is False
    # 教师批之间也两两互斥（pilot-3 是新训练专用批，不借旧 pilot-2 的点）
    for name, seeds in teacher.items():
        for other_name, other in teacher.items():
            if name >= other_name:
                continue
            assert seeds.isdisjoint(other), f"{name} 与 {other_name} 重叠"


def test_unknown_teacher_batch_names_fail_closed() -> None:
    """训练批名字必须在 `TEACHER_BATCHES` 登记；与 Q / V 注册表互不串名。"""
    with pytest.raises(AiEvalSpecError, match="未知的教师训练批"):
        derive_teacher_batch("ddz-teacher-pilot-4")
    with pytest.raises(AiEvalSpecError, match="未知的教师训练批"):
        derive_teacher_batch("")
    with pytest.raises(AiEvalSpecError, match="未知的教师训练批"):
        derive_teacher_batch("qeval-train-1")
    with pytest.raises(AiEvalSpecError, match="未知的 Q 尺子命名批"):
        derive_qeval_batch("ddz-teacher-pilot-3")
    with pytest.raises(AiEvalSpecError, match="未知的 V 验证批"):
        derive_veval_batch("ddz-teacher-pilot-3")


def test_the_teacher_batch_is_recorded_in_the_ledger_and_seed_band_table() -> None:
    """训练批的名字 / 副数 / 摘要记入 `ai-qeval.md` 与 `ai-versions.md` §3（文档补行）。"""
    ledger = (ROOT / "docs" / "agents" / "ai-qeval.md").read_text(encoding="utf-8")
    versions = (ROOT / "docs" / "agents" / "ai-versions.md").read_text(encoding="utf-8")
    for name, deals in TEACHER_SIZES.items():
        row = next(
            (
                line
                for line in ledger.splitlines()
                if line.startswith(f"| `{name}`")
            ),
            None,
        )
        assert row is not None, f"台账缺 {name} 的批次行"
        assert str(deals) in row, f"台账行 {name} 缺副数 {deals}"
        assert TEACHER_SHA256[name] in row, f"台账行 {name} 缺种子批 sha256"
        assert name in versions, f"ai-versions.md §3 缺 {name} 登记"
    assert "derive_teacher_batch" in versions


def test_the_qeval_ledger_and_seed_band_registry_record_every_batch() -> None:
    """spec §2.3 / 票 02 验收：名字与种子批 sha256 记入台账 + 种子带表。"""
    ledger = (ROOT / "docs" / "agents" / "ai-qeval.md").read_text(encoding="utf-8")
    versions = (ROOT / "docs" / "agents" / "ai-versions.md").read_text(encoding="utf-8")

    for name, deals in QEVAL_SIZES.items():
        row = next(
            (line for line in ledger.splitlines() if line.startswith(f"| `{name}`")),
            None,
        )
        assert row is not None, f"台账缺 {name} 的批次行"
        assert str(deals) in row, f"台账 {name} 行缺副数 {deals}"
        assert QEVAL_SHA256[name] in row, f"台账 {name} 行缺种子批 sha256"
    assert "Q 尺子命名批" in versions, "ai-versions.md §3 缺 Q 尺子命名批登记"
    assert "qeval-sealed-1" in versions
    assert "qeval-sealed-2" in versions
    assert "docs/agents/ai-qeval.md" in versions

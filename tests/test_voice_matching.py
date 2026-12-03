"""技能语音的**匹配规则**回归（skills-voice 匹配修复，2026-12-04）。

真机上抓到两类错，都是从"名字怎么对上素材盘"这条规则里长出来的，而且都**静默**（听感上只是
"这武将声音不对 / 没声音"）：

1. **少了"去版字尾"这一档**：仓里显示名是 ``界徐盛移动版``、素材盘键是 ``界徐盛``，旧解析在
   显示名失配后**直接掉到真名** ``徐盛`` ⇒ 界版用了标版的嗓（全仓一次错 15 条技能对）。
2. **皮肤兜底的变量名遮蔽**：``pick(key)`` 的 ``key`` 是**技能名**，兜底循环里同名变量写成了
   武将键，于是"原皮一条都没有时用皮肤线"永远取不到（标黄月英【集智】因此静音）。

本文件把这两条钉成可执行的判据：**显示名 → 去版字尾 → 真名**，逐技能解析；皮肤线只补空档。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "tools" / "build-skill-voices.py"


def _load_tool():
    """把脚本当模块载入（文件名带连字符，只能走 importlib；注册进 sys.modules 供 dataclass 用）。"""
    spec = importlib.util.spec_from_file_location("build_skill_voices", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_skill_voices"] = module
    spec.loader.exec_module(module)
    return module


def _hero(hero_id: str, name: str, true_name: str, skills: tuple[str, ...]) -> dict:
    return {
        "id": hero_id,
        "name": name,
        "true_name": true_name,
        "skills": [{"id": skill, "name": skill} for skill in skills],
    }


def _source(tmp_path: Path, names: tuple[str, ...]) -> Path:
    src = tmp_path / "skill_audio"
    src.mkdir()
    for name in names:
        (src / name).write_bytes(b"ID3fake")
    return src


def test_candidate_keys_try_display_name_then_version_stripped_then_true_name() -> None:
    """解析顺序是硬口径：显示名 → 去版字尾 → 真名（去重保序）。"""
    tool = _load_tool()

    assert tool._candidate_keys("界徐盛移动版", "徐盛")[:2] == [
        ("显示名", "界徐盛移动版"),
        ("去版字尾", "界徐盛"),
    ]
    assert tool._candidate_keys("界徐盛移动版", "徐盛")[-1] == ("真名", "徐盛")
    # 无版字尾 + 真名相同 ⇒ 只有一个候选，不重复试。
    assert tool._candidate_keys("黄月英", "黄月英") == [("显示名", "黄月英")]


def test_a_version_suffixed_hero_takes_its_own_key_not_the_base_heros(tmp_path: Path) -> None:
    """界徐盛移动版 ⇒ ``界徐盛_破军``，**不是** ``徐盛_破军``（旧实现错 15 条技能对的那一条）。"""
    tool = _load_tool()
    src = _source(tmp_path, ("界徐盛_破军_1.mp3", "徐盛_破军_1.mp3"))
    original, skins = tool.scan_source(src)

    plans = tool.plan_for(
        [_hero("jie_xusheng_mobile", "界徐盛移动版", "徐盛", ("破军",))], original, skins
    )

    assert [(plan.skill, plan.via, plan.source.name) for plan in plans] == [
        ("破军", "去版字尾", "界徐盛_破军_1.mp3")
    ]


def test_a_base_version_hero_still_takes_its_own_key(tmp_path: Path) -> None:
    """标徐盛移动版 ⇒ ``徐盛_破军``（不能被界版的匹配抢走）。"""
    tool = _load_tool()
    src = _source(tmp_path, ("界徐盛_破军_1.mp3", "徐盛_破军_1.mp3"))
    original, skins = tool.scan_source(src)

    plans = tool.plan_for(
        [_hero("xusheng_mobile", "徐盛移动版", "徐盛", ("破军",))], original, skins
    )

    assert [plan.source.name for plan in plans] == ["徐盛_破军_1.mp3"]
    assert plans[0].via == "去版字尾"


def test_skin_lines_only_fill_the_gap_where_no_original_line_exists(tmp_path: Path) -> None:
    """原皮优先：有原皮线时**绝不**拿皮肤线（界黄月英）；没有原皮线时才兜底（标黄月英）。"""
    tool = _load_tool()
    src = _source(
        tmp_path,
        (
            "黄月英_阵亡_1.mp3",
            "黄月英_奇智女杰_集智_1.mp3",
            "界黄月英_集智_1.mp3",
        ),
    )
    original, skins = tool.scan_source(src)

    base = tool.plan_for([_hero("huangyueying", "黄月英", "黄月英", ("集智",))], original, skins)
    assert [(plan.skill, plan.via) for plan in base] == [
        ("阵亡", "显示名"),
        ("集智", "皮肤兜底（奇智女杰）"),
    ]

    jie = tool.plan_for(
        [_hero("jie_huangyueying", "界黄月英", "黄月英", ("集智",))], original, skins
    )
    assert [(plan.skill, plan.via, plan.source.name) for plan in jie] == [
        # 界黄月英自己没有阵亡线 ⇒ 回落到真名（黄月英）那一条：这是"真名复用"，不是借嗓。
        ("阵亡", "真名", "黄月英_阵亡_1.mp3"),
        ("集智", "显示名", "界黄月英_集智_1.mp3"),
    ]


def test_a_case_folded_key_still_matches(tmp_path: Path) -> None:
    """大小写不敏感：素材盘里是 ``sp庞统_展骥``，仓里显示名是 ``SP庞统``。"""
    tool = _load_tool()
    src = _source(tmp_path, ("sp庞统_展骥_1.mp3",))
    original, skins = tool.scan_source(src)

    plans = tool.plan_for([_hero("pangtong_sp", "SP庞统", "庞统", ("展骥",))], original, skins)

    assert [plan.source.name for plan in plans] == ["sp庞统_展骥_1.mp3"]

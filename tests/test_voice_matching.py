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


# ---------------------------------------------------------------------------
# homebrew-voice-awakened 票 01：自制包的"整段录音"命名 + 觉醒变体 + 优先级
# ---------------------------------------------------------------------------


def _folder_lines(tmp_path: Path, hero_dir: str, names: tuple[str, ...]) -> Path:
    """造一个 ``<包>/<武将>√/台词/`` 素材目录（与用户素材盘同形）。"""
    pack = tmp_path / "包"
    lines = pack / hero_dir / "台词"
    lines.mkdir(parents=True)
    for name in names:
        (lines / name).write_bytes(b"ID3fake")
    return pack


def test_hero_folder_lines_parse_both_namings_and_the_awakened_tag(tmp_path: Path) -> None:
    """两种命名都认；``觉醒前`` / ``觉醒后`` 落变体、其它标签当台词文本忽略；整段录音打标。"""
    tool = _load_tool()
    pack = _folder_lines(
        tmp_path,
        "锋·关羽√",
        (
            "锋关羽_阵亡_01_觉醒前.mp3",
            "锋关羽_阵亡_02_觉醒后.mp3",
            "锋关羽_单骑_01.mp3",
            "单骑_02_我台词里的标签.mp3",
        ),
    )

    table = tool.scan_hero_folders(tmp_path)
    rows = table["锋·关羽"]["阵亡"]
    assert [(row.index, row.variant, row.recorded) for row in rows] == [
        (1, "觉醒前", True),
        (2, "觉醒后", True),
    ]
    # 整段录音不带标签 ⇒ 平铺（variant 为空）；散装那条 `recorded=False`（只补空档）。
    # 行序 = 文件名的字典序（扫描口径），故按序号比内容、不比扫描顺序。
    assert sorted(
        (row.index, row.variant, row.recorded) for row in table["锋·关羽"]["单骑"]
    ) == [(1, None, True), (2, None, False)]
    assert pack.is_dir()


def test_recorded_lines_override_skill_audio_and_fall_into_variant_dirs(tmp_path: Path) -> None:
    """整段录音**压过** ``skill_audio`` 的同技能旧录音（换嗓 = 整份换，不许新旧混播）。

    落点 = ``<显示名>/voice/<技能>/<变体>/<显示名>_<技能>_<n>.mp3``；``真名``（关羽）那一条旧录音
    因此**不再出现在计划里**——这正是"删掉 6 个过期旧文件"的机械判据。
    """
    tool = _load_tool()
    src = _source(tmp_path, ("关羽_阵亡_1.mp3", "关羽_单骑_1.mp3"))
    original, skins = tool.scan_source(src)
    _folder_lines(
        tmp_path,
        "锋·关羽√",
        ("锋关羽_阵亡_01_觉醒前.mp3", "锋关羽_阵亡_02_觉醒后.mp3", "锋关羽_单骑_01.mp3"),
    )
    folders = tool.scan_hero_folders(tmp_path)

    plans = tool.plan_for(
        [_hero("feng_guanyu", "锋·关羽", "关羽", ("单骑",))], original, skins, folders
    )

    assert [(plan.skill, plan.via, plan.source.name, plan.target.relative_to(tool.OUT).as_posix()) for plan in plans] == [
        (
            "阵亡",
            "整段录音",
            "锋关羽_阵亡_01_觉醒前.mp3",
            "关羽/锋·关羽/voice/阵亡/觉醒前/锋·关羽_阵亡_1.mp3",
        ),
        (
            "阵亡",
            "整段录音",
            "锋关羽_阵亡_02_觉醒后.mp3",
            "关羽/锋·关羽/voice/阵亡/觉醒后/锋·关羽_阵亡_2.mp3",
        ),
        (
            "单骑",
            "整段录音",
            "锋关羽_单骑_01.mp3",
            "关羽/锋·关羽/voice/单骑/锋·关羽_单骑_1.mp3",
        ),
    ]
    assert not [plan for plan in plans if plan.via == "真名"], "整段录音在 ⇐ 旧录音必须整格让位"


def test_scattered_folder_lines_still_only_fill_the_gap(tmp_path: Path) -> None:
    """散装 ``<技能>_<n>_<文本>``（其它 116 个武将）**不**抢 ``skill_audio`` 的位（搬法不变）。"""
    tool = _load_tool()
    src = _source(tmp_path, ("黄忠_烈弓_1.mp3",))
    original, skins = tool.scan_source(src)
    _folder_lines(tmp_path, "黄忠√", ("烈弓_02_看我射穿他.mp3", "阵亡_01_死亦无妨.mp3"))
    folders = tool.scan_hero_folders(tmp_path)

    plans = tool.plan_for([_hero("huangzhong", "黄忠", "黄忠", ("烈弓",))], original, skins, folders)

    assert [(plan.skill, plan.via, plan.source.name) for plan in plans] == [
        # 阵亡：skill_audio 没有 ⇒ 素材目录兜底（老口径；计划行按类别在前、技能在后）。
        ("阵亡", "武将素材目录", "阵亡_01_死亦无妨.mp3"),
        # 烈弓：skill_audio 那条照旧优先（素材目录那条只补空档，这里已被占）。
        ("烈弓", "显示名", "黄忠_烈弓_1.mp3"),
    ]


# ---------------------------------------------------------------------------
# script-batch-2 票 05：素材别名（SP徐庶 → 徐庶）
# ---------------------------------------------------------------------------


def test_the_alias_arm_hangs_off_the_true_name_after_it() -> None:
    """解析顺序的末档 = **素材别名**：按真名挂、排在真名之后、只服务那一个真名。"""
    tool = _load_tool()

    assert tool._candidate_keys("界徐庶", "徐庶") == [
        ("显示名", "界徐庶"),
        ("真名", "徐庶"),
        ("素材别名", "SP徐庶"),
    ]
    # 别名按**真名**挂：别的武将一点不吃这一档（界徐盛不该被 SP徐庶 沾上）。
    assert tool._candidate_keys("界徐盛移动版", "徐盛")[-1] == ("真名", "徐盛")


def test_the_alias_arm_fills_qianxue_after_the_true_name_misses(tmp_path: Path) -> None:
    """界徐庶【诛害】走真名、【潜心】落到别名那一条（真名优先，别名只补空档）。

    素材盘把【潜心】归档在 ``SP徐庶`` 名下（用户 2026-12-09 裁定界徐庶照用这一份）；
    落点目录用**武将数据**里的技能名，文件名沿用源名（``skill_audio`` 那一档的老搬法）。
    """
    tool = _load_tool()
    src = _source(tmp_path, ("SP徐庶_潜心_1.mp3", "徐庶_诛害_1.mp3"))
    original, skins = tool.scan_source(src)

    plans = tool.plan_for(
        [_hero("jie_xushu", "界徐庶", "徐庶", ("诛害", "潜心"))], original, skins
    )

    assert [
        (plan.skill, plan.via, plan.source.name, plan.target.relative_to(tool.OUT).as_posix())
        for plan in plans
    ] == [
        ("诛害", "真名", "徐庶_诛害_1.mp3", "徐庶/界徐庶/voice/诛害/徐庶_诛害_1.mp3"),
        (
            "潜心",
            "素材别名",
            "SP徐庶_潜心_1.mp3",
            "徐庶/界徐庶/voice/潜心/SP徐庶_潜心_1.mp3",
        ),
    ]


# ---------------------------------------------------------------------------
# mo-guanyu 票 04：魔·关羽的语音命名（用户 2026-12-15 供材）
# ---------------------------------------------------------------------------


def test_the_glued_name_arm_matches_the_dotless_folder(tmp_path: Path) -> None:
    """显示名带 `·`、素材目录不带（`魔·关羽` ↔ `魔关羽√`）：中间加一档「去间隔号」。"""
    tool = _load_tool()

    assert tool._candidate_keys("魔·关羽", "关羽") == [
        ("显示名", "魔·关羽"),
        ("去间隔号", "魔关羽"),
        ("真名", "关羽"),
    ]

    src = _source(tmp_path, ("魔·关羽_毒侵_1.mp3",))
    original, skins = tool.scan_source(src)
    _folder_lines(tmp_path, "魔关羽√", ("毒侵_01_无妨.mp3",))
    folders = tool.scan_hero_folders(tmp_path)

    plans = tool.plan_for(
        [_hero("mo_guanyu", "魔·关羽", "关羽", ("毒侵",))], original, skins, folders
    )
    assert [(plan.skill, plan.via, plan.source.name) for plan in plans] == [
        ("毒侵", "显示名", "魔·关羽_毒侵_1.mp3")
    ], "目录名去间隔号后命中素材目录；`skill_audio` 那条照旧优先"


def test_the_mo_guanyu_naming_splits_realm_variants_circled_numbers_and_death(tmp_path: Path) -> None:
    """三条新命名各归各格：`鸷烈境_开启_01` / `鸷烈境②_01` / `凶变①_02` / `阵亡_[…]`。

    - `<类别>_<子效果>_<n>` 与整段录音 `<武将>_<技能>_<n>` **同形**，靠"首段是不是本武将
      目录名"分开（`鸷烈境` ≠ `魔关羽` ⇒ 子效果 `开启`）；
    - 圈号写在技能名尾（`鸷烈境②` / `凶变①`）⇒ 子效果 `②` / `①`；鸷烈境的圈号 = 牌面效果
      编号（② 出刀、③ 清算——用户 2026-12-15 把原 ①/② 顺延成 ②/③）；
    - 带表演提示的 `阵亡_[…]` 算**整段录音**（压过借真名借来的 `关羽_阵亡_1`）。
    """
    tool = _load_tool()
    _folder_lines(
        tmp_path,
        "魔关羽√",
        (
            "鸷烈境_开启_01_B_神谕叠声.mp3",
            "鸷烈境②_01_B_神谕叠声.mp3",
            "鸷烈境③_01_B_神谕叠声.mp3",
            "凶变①_02_何人敢前！.mp3",
            "阵亡_[阴沉而悲怆地]-退身永堕阎罗狱，罪业难逃几多秋.mp3",
        ),
    )
    table = tool.scan_hero_folders(tmp_path)
    rows = table["魔关羽"]

    assert sorted((row.variant, row.index, row.recorded) for row in rows["鸷烈境"]) == [
        ("②", 1, False),
        ("③", 1, False),
        ("开启", 1, False),
    ]
    assert [(row.variant, row.index, row.recorded) for row in rows["凶变"]] == [
        ("①", 2, False)
    ]
    assert [(row.index, row.recorded) for row in rows["阵亡"]] == [(0, True)]

    src = _source(tmp_path, ("关羽_阵亡_1.mp3",))
    original, skins = tool.scan_source(src)
    plans = tool.plan_for(
        [_hero("mo_guanyu", "魔·关羽", "关羽", ("凶变",))], original, skins, table
    )
    assert [
        (plan.skill, plan.via, plan.source.name, plan.target.relative_to(tool.OUT).as_posix())
        for plan in plans
    ] == [
        (
            "阵亡",
            "整段录音",
            "阵亡_[阴沉而悲怆地]-退身永堕阎罗狱，罪业难逃几多秋.mp3",
            "关羽/魔·关羽/voice/阵亡/魔·关羽_阵亡_0.mp3",
        ),
        (
            "鸷烈境",
            "武将素材目录",
            "鸷烈境②_01_B_神谕叠声.mp3",
            "关羽/魔·关羽/voice/鸷烈境/②/魔·关羽_鸷烈境_1.mp3",
        ),
        (
            "鸷烈境",
            "武将素材目录",
            "鸷烈境③_01_B_神谕叠声.mp3",
            "关羽/魔·关羽/voice/鸷烈境/③/魔·关羽_鸷烈境_1.mp3",
        ),
        (
            "鸷烈境",
            "武将素材目录",
            "鸷烈境_开启_01_B_神谕叠声.mp3",
            "关羽/魔·关羽/voice/鸷烈境/开启/魔·关羽_鸷烈境_1.mp3",
        ),
        (
            "凶变",
            "武将素材目录",
            "凶变①_02_何人敢前！.mp3",
            "关羽/魔·关羽/voice/凶变/①/魔·关羽_凶变_2.mp3",
        ),
    ], "借真名的 关羽_阵亡_1 被整段录音顶掉；三个子效果各落自己的变体目录"

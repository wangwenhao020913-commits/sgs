"""技能语音的资源索引与 ``/art/`` 服务（skills-voice 票 03）。

两条缝，与 ``tests/test_portrait_serving.py`` 同一手法：

- **模块缝** :func:`sgs_web.voice_index.voice_index`：``voice/`` 目录树 → 载荷（真数据文件里的
  武将 × 现扫的目录），一律用 ``SGS_ART_DIR`` 指到 ``tmp_path``，不读本机 ``pic/``；
- **HTTP 缝**：真的 ``serve._Handler``（进程内假 socket）——``/api/skill_voices`` 的载荷与
  ``/art/`` 发 mp3 的 MIME。

判据来自 ``.scratch/skills-voice/issues/03-web-derivation.md`` §验收：现扫（无缓存）、
目录即归属、``/art/`` 仍然只发白名单媒体（图片 + 音频，文本照旧 404）。
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parent.parent


def _bootstrap() -> None:
    """把 ``tools/`` 与 ``src/`` 放进 ``sys.path``（与 ``tests/test_web.py`` 同一手法）。"""
    for entry in (REPO_ROOT / "tools", REPO_ROOT / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))


_bootstrap()

MP3_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x00fake-mp3-tail"
MP3_NO_TAG = b"\xff\xfb\x90\x00fake-mp3-without-id3"


def _voice_dir(root: Path, true_name: str, name: str) -> Path:
    directory = root / true_name / name / "voice"
    directory.mkdir(parents=True)
    return directory


def _write(directory: Path, name: str, data: bytes = MP3_BYTES) -> Path:
    target = directory / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


# ---------------------------------------------------------------------------
# 1. 模块缝：目录树 → 载荷
# ---------------------------------------------------------------------------


def test_index_groups_skills_variants_and_the_two_categories(
    tmp_path: Path, monkeypatch
) -> None:
    """一技能一目录；变体再下一层；``阵亡`` / ``胜利`` 与技能目录同级、不混进 ``skills``。"""
    from sgs_web.voice_index import voice_index

    root = tmp_path / "portraits"
    voice = _voice_dir(root, "皇甫嵩", "皇甫嵩")
    _write(voice / "整军" / "成功", "皇甫嵩_整军_1.mp3")
    _write(voice / "整军" / "成功", "皇甫嵩_整军_2.mp3")
    _write(voice / "整军" / "失败", "皇甫嵩_整军_3.mp3")
    _write(voice / "阵亡", "皇甫嵩_阵亡_1.mp3")
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    assert voice_index()["皇甫嵩"] == {
        "skills": {
            "整军": {
                "成功": ["皇甫嵩/皇甫嵩/voice/整军/成功/皇甫嵩_整军_1.mp3", "皇甫嵩/皇甫嵩/voice/整军/成功/皇甫嵩_整军_2.mp3"],
                "失败": ["皇甫嵩/皇甫嵩/voice/整军/失败/皇甫嵩_整军_3.mp3"],
            }
        },
        # homebrew-voice-awakened 票 02：类别目录与技能**同形**（变体 → 文件表），平铺那层是 ""。
        "阵亡": {"": ["皇甫嵩/皇甫嵩/voice/阵亡/皇甫嵩_阵亡_1.mp3"]},
    }


def test_index_groups_the_awakened_death_variants(tmp_path: Path, monkeypatch) -> None:
    """``voice/阵亡/觉醒前/`` 与 ``觉醒后/`` 与【整军】同一种形状（用户 2026-12-07 签）。

    这是"觉醒前、觉醒后播不同语音"的**目录侧**判据：两个子目录各成一组，前端按座位的
    `awakened` 选组、没有这一组就回退 `""`。
    """
    from sgs_web.voice_index import voice_index

    root = tmp_path / "portraits"
    voice = _voice_dir(root, "关羽", "锋·关羽")
    _write(voice / "阵亡" / "觉醒前", "锋·关羽_阵亡_1.mp3")
    _write(voice / "阵亡" / "觉醒后", "锋·关羽_阵亡_2.mp3")
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    assert voice_index()["锋·关羽"]["阵亡"] == {
        "觉醒前": ["关羽/锋·关羽/voice/阵亡/觉醒前/锋·关羽_阵亡_1.mp3"],
        "觉醒后": ["关羽/锋·关羽/voice/阵亡/觉醒后/锋·关羽_阵亡_2.mp3"],
    }


def test_index_keeps_flat_files_under_the_empty_variant_key(
    tmp_path: Path, monkeypatch
) -> None:
    """不分变体的技能把文件直接放技能目录 ⇒ 载荷里的键是空串（前端据此走 `voice/<技能>/`）。"""
    from sgs_web.voice_index import voice_index

    root = tmp_path / "portraits"
    voice = _voice_dir(root, "关羽", "关羽")
    _write(voice / "武圣", "关羽_武圣_1.mp3")
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    assert voice_index()["关羽"]["skills"]["武圣"] == {"": ["关羽/关羽/voice/武圣/关羽_武圣_1.mp3"]}


def test_index_ignores_non_audio_files_and_empty_directories(
    tmp_path: Path, monkeypatch
) -> None:
    """``.txt`` / 空技能目录不进载荷（用户可能往同一层丢说明文件）。"""
    from sgs_web.voice_index import voice_index

    root = tmp_path / "portraits"
    voice = _voice_dir(root, "关羽", "关羽")
    _write(voice / "武圣", "关羽_武圣_1.mp3")
    _write(voice / "武圣", "说明.txt", b"not audio")
    (voice / "空技能").mkdir()
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    assert voice_index()["关羽"]["skills"] == {"武圣": {"": ["关羽/关羽/voice/武圣/关羽_武圣_1.mp3"]}}


def test_index_omits_heroes_without_any_voice(tmp_path: Path, monkeypatch) -> None:
    """没有语音的武将不出现在载荷里（查不到 = 没声音；不猜、不填空表）。"""
    from sgs_web.voice_index import voice_index

    root = tmp_path / "portraits"
    _voice_dir(root, "关羽", "关羽")
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    assert voice_index() == {}


def test_index_rescans_on_every_call_so_a_dropped_file_shows_up(
    tmp_path: Path, monkeypatch
) -> None:
    """无缓存：丢一个 mp3 再调一次就出现（用户不跑工具、不重启）。"""
    from sgs_web.voice_index import voice_index

    root = tmp_path / "portraits"
    voice = _voice_dir(root, "关羽", "关羽")
    _write(voice / "武圣", "关羽_武圣_1.mp3")
    monkeypatch.setenv("SGS_ART_DIR", str(root))
    assert voice_index()["关羽"]["skills"]["武圣"] == {"": ["关羽/关羽/voice/武圣/关羽_武圣_1.mp3"]}

    _write(voice / "武圣", "关羽_武圣_2.mp3")
    assert voice_index()["关羽"]["skills"]["武圣"] == {
        "": ["关羽/关羽/voice/武圣/关羽_武圣_1.mp3", "关羽/关羽/voice/武圣/关羽_武圣_2.mp3"]
    }


def test_the_qianxue_lines_are_in_the_repo() -> None:
    """【潜心】的两条台词进仓（script-batch-2 票 05）：界徐庶【潜心】因此真的能出声。

    素材盘把它们归档在「SP徐庶」名下（``tools/build-skill-voices.py`` 的
    :data:`HERO_ALIASES` 就是为这条嗓子加的），落点仍按**武将数据**：真名 ``徐庶`` /
    显示名 ``界徐庶`` / 技能中文名 ``潜心``。**目录即归属**：文件名沿用源名（只给人看），
    索引只看目录与魔数。
    """
    from sgs_web.portraits import PORTRAITS_ROOT
    from sgs_web.voice_index import audio_mime

    folder = PORTRAITS_ROOT / "徐庶" / "界徐庶" / "voice" / "潜心"
    files = sorted(folder.glob("*.mp3"))
    assert [path.name for path in files] == [
        "SP徐庶_潜心_1.mp3",
        "SP徐庶_潜心_2.mp3",
    ], f"【潜心】的两条台词不在位：{[path.name for path in files]}"
    for path in files:
        data = path.read_bytes()
        assert data, f"{path.name} 是空文件"
        assert audio_mime(data) == "audio/mpeg", f"{path.name} 不是 mp3 魔数"


def test_the_mo_guanyu_voice_folders_are_in_the_repo() -> None:
    """魔·关羽的语音进仓（用户 2026-12-15）：目录分组 = 素材盘的分组口径（`build-skill-voices.py`）。

    落地形态：武魔 = 平铺（未入境）+ `境内/`（11 / 12 / 13）；凶变 = `①/`（② 还没有素材 ⇒ 空着
    仍亮字）；鸷烈境 = `开启/` · `①/` · `②/`；阵亡 `_0` = 素材里带表演提示的那一句（压过
    借真名的 `关羽_阵亡_1`）。**目录即归属**：索引只按目录与魔数，不看文件名。
    """
    from sgs_web.portraits import PORTRAITS_ROOT
    from sgs_web.voice_index import audio_mime, voice_index

    root = PORTRAITS_ROOT / "关羽" / "魔·关羽" / "voice"
    entry = voice_index()["魔·关羽"]
    skills = entry["skills"]
    assert set(skills) == {"毒侵", "陷围", "武魔", "凶变", "鸷烈境"}, (
        f"技能目录与武将数据对不上：{sorted(skills)}"
    )
    assert {"", "境内"} <= set(skills["武魔"]), "武魔：平铺（0X=入境前）+ 境内（1X=入境后）"
    assert "" in skills["毒侵"] and "" in skills["陷围"], "毒侵 / 陷围平铺"
    assert "①" in skills["凶变"], "凶变：① 分组（② 还没素材）"
    assert {"开启", "②", "③"} <= set(skills["鸷烈境"]), "鸷烈境：开启 / ② 出刀 / ③ 清算"
    assert entry["阵亡"][""] == ["关羽/魔·关羽/voice/阵亡/魔·关羽_阵亡_0.mp3"], (
        "阵亡用自己那一句（不是借真名的 关羽_阵亡_1）"
    )
    for folder in root.rglob("*.mp3"):
        data = folder.read_bytes()
        assert data, f"{folder.name} 是空文件"
        assert audio_mime(data) == "audio/mpeg", f"{folder.name} 不是 mp3 魔数"


def test_the_awakened_payload_key_is_sampled_every_step() -> None:
    """``player.awakened`` 必须按**每步**采样（homebrew-voice-awakened 票 03）。

    为什么不是更便宜的 ``view`` 档：觉醒与阵亡可能落在**同一批**记录里（AI 把整个回合跑完
    才把控制权交回来）。按批采的话事实会挂到批尾，回放到死亡那一步读到的还是旧值 ⇒
    "觉醒后的阵亡"会念成觉醒前那一版。这条用例钉住档位，防止有人按"觉醒一局只翻一次、
    不必每步问"把它降回 ``view``。
    """
    from sgs_web.projection import PAYLOAD_KEYS

    spec = PAYLOAD_KEYS[("player", "awakened")]
    assert spec.channels == ("fact",), "觉醒位是派生显示事实（没有 delta）"
    assert spec.cadence == "step", "觉醒位要每步采：同一批里可能先觉醒、后阵亡"
    assert spec.build is not None, "声明了 fact 就必须给构造器"


def test_audio_mime_follows_the_magic_bytes(tmp_path: Path) -> None:
    """按魔数判：ID3 / 帧同步 / 裸 ``.mp3`` 扩展名 + 文本内容 ⇒ 不认。"""
    from sgs_web.voice_index import audio_mime

    assert audio_mime(MP3_BYTES) == "audio/mpeg"
    assert audio_mime(MP3_NO_TAG) == "audio/mpeg"
    assert audio_mime(b"OggSfake") == "audio/ogg"
    assert audio_mime(b"RIFF\x00\x00\x00\x00WAVEfake") == "audio/wav"
    assert audio_mime(b"\xff\xd8\xff\xe0fake-jpeg") == "application/octet-stream"
    assert audio_mime(b"just text\n") == "application/octet-stream"


# ---------------------------------------------------------------------------
# 2. HTTP 缝：真的 serve._Handler（进程内假 socket）
# ---------------------------------------------------------------------------


def _handler_socket(raw: bytes):
    """假 socket：只补 stdlib handler 需要的 ``makefile`` / ``sendall``（同 test_web.py）。"""
    import io as _io

    class _Buffer(_io.BytesIO):
        def close(self):  # handler.finish() 会关流；响应还要读，故忽略关闭
            pass

    class _Socket:
        def __init__(self, payload: bytes) -> None:
            self._reader = _Buffer(payload)
            self._writer = _Buffer()

        def makefile(self, mode, *args, **kwargs):  # noqa: ANN002, ANN003 - 基类签名
            return self._reader if "r" in mode else self._writer

        def sendall(self, data: bytes) -> None:
            self._writer.write(data)

    return _Socket(raw)


def _raw_get(path: str, runs_dir: Path) -> tuple[int, dict[str, str], bytes]:
    """把一条 ``GET`` 交给真的 ``_Handler``，返回 ``(状态码, 小写头, 响应体)``。"""
    from sgs_web.serve import GameRegistry, _Handler

    raw = f"GET {path} HTTP/1.1\r\nHost: test\r\n\r\n".encode("ascii")
    fake = _handler_socket(raw)
    handler_cls = type(
        "_BoundHandler",
        (_Handler,),
        {"registry": GameRegistry(runs_dir=runs_dir), "quiet": True},
    )
    handler_cls(fake, ("127.0.0.1", 0), None)
    head, _, body = fake._writer.getvalue().partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    status = int(lines[0].split(b" ", 2)[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, _, value = line.partition(b":")
        headers[name.strip().decode("ascii").lower()] = value.strip().decode("latin-1")
    return status, headers, body


def _art_path(*segments: str) -> str:
    """``/art/<真名>/<显示名称>/…``（浏览器发的是百分号编码的中文）。"""
    return "/art/" + "/".join(quote(segment) for segment in segments)


def test_api_skill_voices_returns_the_scan(tmp_path: Path, monkeypatch) -> None:
    """``GET /api/skill_voices`` ⇒ 现扫结果，**不缓存**（响应头里没有 max-age）。"""
    import json

    root = tmp_path / "portraits"
    voice = _voice_dir(root, "关羽", "关羽")
    _write(voice / "武圣", "关羽_武圣_1.mp3")
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    status, headers, body = _raw_get("/api/skill_voices", tmp_path / "runs")

    assert status == 200
    assert json.loads(body) == {
        "heroes": {"关羽": {"skills": {"武圣": {"": ["关羽/关羽/voice/武圣/关羽_武圣_1.mp3"]}}}}
    }
    assert "max-age" not in headers.get("cache-control", "")


def test_art_serves_an_mp3_from_the_voice_tree(tmp_path: Path, monkeypatch) -> None:
    """``/art/`` 现在也发音频：命中 ⇒ 原字节 + ``audio/mpeg`` + 一天的缓存。"""
    root = tmp_path / "portraits"
    voice = _voice_dir(root, "关羽", "关羽")
    _write(voice / "武圣", "关羽_武圣_1.mp3")
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    status, headers, body = _raw_get(
        _art_path("关羽", "关羽", "voice", "武圣", "关羽_武圣_1.mp3"), tmp_path / "runs"
    )

    assert status == 200
    assert headers["content-type"] == "audio/mpeg"
    assert headers["cache-control"] == "public, max-age=86400"
    assert body == MP3_BYTES


def test_art_still_404s_a_text_file_next_to_the_voice_files(
    tmp_path: Path, monkeypatch
) -> None:
    """白名单没放宽：``voice/`` 里的 ``.txt`` 仍按缺文件 404，不会被当音频缓存一天。"""
    root = tmp_path / "portraits"
    voice = _voice_dir(root, "关羽", "关羽")
    _write(voice / "武圣", "说明.txt", b"not audio")
    monkeypatch.setenv("SGS_ART_DIR", str(root))

    status, _headers, _body = _raw_get(
        _art_path("关羽", "关羽", "voice", "武圣", "说明.txt"), tmp_path / "runs"
    )

    assert status == 404

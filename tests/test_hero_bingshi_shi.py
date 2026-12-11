"""兵势篇-势包·势钟会：数据 / 描述 / 素材（bingshi-shi-zhonghui 票 08）。

本票只落**声明式数据与素材**，一行技能行为都不写：四条技能的定义分别住 09 / 10 / 11，
启用（``enabled: true``）与池计数住 12。故这里的八条判据全部停在数据 / 文件层：

- 包在 ``HERO_SUPPLEMENT_PACK_IDS`` 的**末位**（既有包的并集位置不变 ⇒ 固定种子配将不动）；
- 武将行是 ``enabled: true``（票 12 收口：09/10/11 落定四条定义后启用）；
- 四条技能的类型 / 肆恣的 ``ChargeDecl(4,4,1)`` / 克昌的 1..2 级 / 克昌无 ``granted_by``；
- 立绘与 16 条技能语音在位；
- ``descriptions.json`` 有四条描述（肆恣用用户 Q3 的「任意点蓄力点」改文）。

**中间态注意**（历史）：票 08 落的四条描述在 09/10/11 登记 ``SkillDef`` 之前相对
``CATALOG`` 是"陈旧键" ⇒ ``tests/test_web.py`` 的 descriptions 覆盖断言与
``pool_census --check`` 预期红，已由票 12 收口（现均绿）。
"""

from __future__ import annotations

import json
from pathlib import Path

from sgs.data import (
    HERO_SUPPLEMENT_PACK_IDS,
    Gender,
    Kingdom,
    SkillType,
    load_heroes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
PORTRAIT_DIR = REPO_ROOT / "pic" / "portraits" / "钟会" / "势钟会"
DESCRIPTIONS_PATH = REPO_ROOT / "tools" / "sgs_web" / "descriptions.json"

PACK = "bingshi_shi"
HERO = "shi_zhonghui"

SIZI = f"hero.{HERO}.sizi"
XIEZHI = f"hero.{HERO}.xiezhi"
YUNAN = f"hero.{HERO}.yunan"
KECHANG = f"hero.{HERO}.kechang"

VOICE_COUNTS = {"肆恣": 7, "挟志": 3, "迂难": 4, "克昌": 2}
"""共享源 ``skill_audio`` 里这四条技能的条数（票面 §4；阵亡 / 胜利无素材）。"""


def _hero():
    table = load_heroes(PACK)
    hero = table.by_id(HERO)
    assert hero is not None, f"{PACK} 表里应有 {HERO}"
    return hero


def _skill(skill_id: str):
    for skill in _hero().skills:
        if skill.id == skill_id:
            return skill
    raise AssertionError(f"{HERO} 的武将牌上应有短 id {skill_id}")


def test_the_bingshi_shi_pack_is_registered_before_later_packs():
    """新包**追加在末位**：既有包的并集位置不变，固定种子配将结果不动（§1）。

    末位包**随每个新包下传**（本仓既定的"传棒"写法）：xing-ganning 票 03 起是
    「将星独具武将组2」（``jiangxing``），sp12-wangyuanji 票 01 起换成「SP武将组12」
    （``sp12``）——本包只要仍在它之前、且只声明一次。
    """
    assert HERO_SUPPLEMENT_PACK_IDS.count(PACK) == 1, "同一个包只声明一次"
    assert HERO_SUPPLEMENT_PACK_IDS.index(PACK) < HERO_SUPPLEMENT_PACK_IDS.index("jiangxing")
    assert HERO_SUPPLEMENT_PACK_IDS.index("jiangxing") < HERO_SUPPLEMENT_PACK_IDS.index(
        "sp12"
    ), "后追加的包必须排在既有包之后（并集位置不变）"
    assert "sp12" == HERO_SUPPLEMENT_PACK_IDS[-1], "当前末位包 = SP武将组12"

    table = load_heroes(PACK)
    assert table.pack_id == PACK
    assert table.schema_version == 1
    assert [hero.id for hero in table.heroes] == [HERO, "shi_lusu"], (
        "本包的武将 = 势钟会 + 势鲁肃（票 03 加）"
    )


def test_the_hero_is_enabled_after_the_skills_land():
    """``enabled: true``（票 12 收口）：四条定义已落 ⇒ 势钟会进默认池、版本 +1。

    同时钉住 §1 的**行事实**（真名 / 开局势力 / 体力 / 版本）——它们与技能无关，
    提前写错会让 12 的池计数与真名配将跟着错。
    """
    hero = _hero()

    assert hero.enabled is True, "12 收口：四条定义都在 CATALOG 里后才启用"
    assert hero.name == "势钟会"
    assert hero.true_name == "钟会", "与钟会 / 界钟会同真名 ⇒ 一局只出一个"
    assert hero.kingdom is Kingdom.WEI, "BWiki：开局势力默认为魏，不可自选"
    assert hero.gender is Gender.MALE
    assert hero.hp_max == 4
    assert hero.version == "bingshi-shi"


def test_the_four_skills_and_their_types():
    """四条技能 = NORMAL / NORMAL / AWAKENING / LORD（§1 的顺序与类型）。"""
    hero = _hero()

    assert [(skill.id, skill.name) for skill in hero.skills] == [
        ("sizi", "肆恣"),
        ("xiezhi", "挟志"),
        ("yunan", "迂难"),
        ("kechang", "克昌"),
    ]
    assert [skill.skill_type for skill in hero.skills] == [
        SkillType.NORMAL,
        SkillType.NORMAL,
        SkillType.AWAKENING,
        SkillType.LORD,
    ]


def test_sizi_is_a_charge_skill_with_4_4():
    """肆恣是蓄力技：``charge.x=4 / y=4 / cost=1``（cost 只作最小消耗，Q3）。"""
    sizi = _skill("sizi")

    assert sizi.charge is not None, "肆恣是蓄力技，数据侧要写 charge"
    assert (sizi.charge.x, sizi.charge.y, sizi.charge.cost) == (4, 4, 1)
    assert [skill.id for skill in _hero().skills if skill.charge is not None] == ["sizi"]


def test_kechang_declares_level_min_one_and_level_max_two():
    """克昌是**可升级**技能：数据侧 ``level_min=1 / level_max=2``（05 的字段）。

    其余三条保持 05 的缺省 1/1——"无人静默获得可升降面"。
    """
    kechang = _skill("kechang")

    assert (kechang.level_min, kechang.level_max) == (1, 2)
    assert [
        (skill.id, skill.level_min, skill.level_max)
        for skill in _hero().skills
        if skill.id != "kechang"
    ] == [("sizi", 1, 1), ("xiezhi", 1, 1), ("yunan", 1, 1)]


def test_kechang_has_no_granted_by():
    """克昌是主公技、**不是** ☆：写了 ``granted_by`` 武将牌载体就没了（§1）。"""
    kechang = _skill("kechang")

    assert kechang.granted_by is None
    assert all(skill.granted_by is None for skill in _hero().skills), "本将没有 ☆ 技能"


def test_the_portrait_and_voice_files_exist():
    """立绘 + 16 条技能语音在位（§3 / §4；阵亡 / 胜利无素材，不接）。"""
    portrait = PORTRAIT_DIR / "势钟会.jpg"
    assert portrait.is_file(), f"缺立绘：{portrait.relative_to(REPO_ROOT)}"
    assert portrait.stat().st_size > 0

    voice = PORTRAIT_DIR / "voice"
    total = 0
    for skill_name, count in VOICE_COUNTS.items():
        folder = voice / skill_name
        assert folder.is_dir(), f"缺语音目录：{folder.relative_to(REPO_ROOT)}"
        names = sorted(path.name for path in folder.glob("*.mp3"))
        assert names == [
            f"势钟会_{skill_name}_{index}.mp3" for index in range(1, count + 1)
        ]
        total += len(names)
    assert total == 16, "肆恣 7 / 挟志 3 / 迂难 4 / 克昌 2"


def test_the_descriptions_cover_the_four_skills():
    """``descriptions.json`` 四条 key 都在；肆恣用用户 Q3 的「任意点蓄力点」改文。

    不逐字锁全文：09/10/11 落定义时会给各自条目追加「本仓实现」注记（展示端按既有
    裁切规则截掉）。这里只锁"本票落下的四条"的**辨识句**与肆恣的 Q3 口径。
    """
    descriptions = json.loads(DESCRIPTIONS_PATH.read_text(encoding="utf-8"))["skills"]
    keys = [SIZI, XIEZHI, YUNAN, KECHANG]

    missing = [key for key in keys if not descriptions.get(key, "").strip()]
    assert missing == [], f"descriptions.json 缺技能条目：{missing}"

    sizi = descriptions[SIZI]
    assert "你可消耗任意点蓄力点" in sizi, "用户 Q3 的改文（不是官方「至多X个」）"
    assert "至多" not in sizi
    assert "X为你消耗的蓄力点数" in sizi

    assert "锁定技" in descriptions[XIEZHI] and "蓄力点" in descriptions[XIEZHI]
    assert "觉醒技" in descriptions[YUNAN] and "群" in descriptions[YUNAN]
    assert "主公技" in descriptions[KECHANG]
    assert "不可被响应" in descriptions[KECHANG] and "2级新增" in descriptions[KECHANG]


# ---------------------------------------------------------------------------
# 票 09：【肆恣】的实现（Q1–Q6；票面 §6 的 16 条）
#
# 本段引入的驱动 / 垫片：
#
# - ``_SiziScript``：座位 0 = 势钟会；出牌阶段按开关点一次【肆恣】、在 X 那一问答给定档；
#   其余询问走最小合法应答（与 ``tests/support.scripts.PassPlayer`` 同一口径）。
# - ``_StubHost`` / ``_Frame``：钩子**处理器**级的垫片（与 `tests/test_hero_bingshi_jie.py`
#   的摧锋段同一手法）。TURN_END / TURN_START 的语义（摸几张、按什么序失体力、重入不重扣）
#   在处理器这一层读；跨阶段的事实（激活、失效、短摸、标签）走**真引擎 / 真投影**。
# ---------------------------------------------------------------------------

from sgs.data import load_content_pack  # noqa: E402
from sgs.effects import ModifierContext, damage_amount  # noqa: E402
from sgs.engine import Engine  # noqa: E402
from sgs.skills import CATALOG, sizi_window  # noqa: E402
from sgs.skills.active import (  # noqa: E402
    _sizi_begin,
    _sizi_damage_bonus,
    _sizi_note_use,
    _sizi_turn_end,
    _sizi_turn_start,
    _sizi_used_slash,
    _sizi_use_condition,
)
from sgs.skills.catalog import MATCH_OWNER_KEY  # noqa: E402
from sgs.skills.virtual import pure_virtual_card  # noqa: E402
from sgs.state import (  # noqa: E402
    ActivateSkill,
    EndPhase,
    FrameKind,
    GameState,
    Pass,
    Phase,
    PlayCard,
    QueryKind,
    SelectOption,
    UseCard,
)
from sgs.timing import Timing  # noqa: E402

from support import (  # noqa: E402
    PassPlayer,
    SeatSpec,
    build_state,
    cards_of_type,
    deck_excluding,
    declare_death,
)

CONTENT_PACK = load_content_pack(deck_profile="standard_108")
_ASK_AMOUNT = f"{SIZI}:amount"
"""手写 ``ask_option`` 的询问位置（``skill_id``）：``hero.shi_zhonghui.sizi:amount``。"""


def _end_phase(query):
    return next(action for action in query.legal_actions if isinstance(action, EndPhase))


def _pass(query):
    for action in query.legal_actions:
        if isinstance(action, Pass):
            return action
    return query.legal_actions[0]


class _SiziScript:
    """座位 0 的脚本：点一次【肆恣】、在 X 那一问答 ``amount``；其余最小应答。

    ``play_first`` 把出牌阶段里那一张牌排到**发动之前**（窗口 1 的用户次序：
    先用【杀】→ 再发动肆恣），缺省 ``False`` = 先发动后出牌（09 的既有测试）。
    """

    def __init__(
        self,
        *,
        activate: bool = False,
        amount: str | None = None,
        play_type: str | None = None,
        respond_type: str | None = None,
        play_first: bool = False,
    ) -> None:
        self.activate = activate
        self.amount = amount
        self.play_type = play_type
        self.respond_type = respond_type
        self.play_first = play_first
        self.activated = False
        self.played = False
        self.amount_options: tuple[str, ...] = ()
        self.answered = False

    def respond(self, query):
        if query.kind == QueryKind.PLAY_PHASE:
            order = ("play", "activate") if self.play_first else ("activate", "play")
            for step in order:
                if step == "activate":
                    if not self.activate or self.activated:
                        continue
                    for action in query.legal_actions:
                        if isinstance(action, ActivateSkill) and action.skill_id == SIZI:
                            self.activated = True
                            return action
                else:
                    if self.play_type is None or self.played:
                        continue
                    for action in query.legal_actions:
                        if isinstance(action, UseCard) and action.card.type == self.play_type:
                            self.play_type = None
                            self.played = True
                            return action
            return _end_phase(query)
        if query.kind == QueryKind.SELECT_OPTION and query.skill_id == _ASK_AMOUNT:
            self.amount_options = tuple(query.options)
            self.answered = True
            if self.amount is None:
                return _pass(query)
            return SelectOption(choice=self.amount, answers_seq=query.seq)
        if query.kind == QueryKind.RESPOND and self.respond_type is not None:
            for action in query.legal_actions:
                if isinstance(action, PlayCard) and action.card.type == self.respond_type:
                    return action
        return _pass(query)


def _drive(engine: Engine, players: list, stop, *, limit: int = 4000) -> Engine:
    for _ in range(limit):
        if stop(engine) or engine.finished:
            return engine
        query = engine.pending
        if query is None:
            engine._step()
            continue
        engine.submit(players[query.actor].respond(query))
    raise AssertionError("推进上限内没有到达停止条件")


def _board(
    *,
    hp: int = 4,
    points: int = 0,
    seats: int = 2,
    hand: tuple[int, ...] = (),
    turn_seat: int = 0,
    deck: tuple[int, ...] | None = None,
) -> GameState:
    """座位 0 = 势钟会（可给体力 / 蓄力点 / 手牌）；其余座位为无武将空位。"""
    specs = [SeatSpec(hero=HERO, hp=hp, hp_max=4, hand=tuple(hand))]
    specs += [SeatSpec() for _ in range(seats - 1)]
    state = build_state(
        pack=CONTENT_PACK,
        seats=specs,
        deck=deck_excluding(CONTENT_PACK, *hand) if deck is None else deck,
        turn_seat=turn_seat,
        phase=Phase.PLAY,
    )
    state.player(0).charge_points = points
    return state


def _players(count: int) -> list:
    from support import PassPlayer

    return [PassPlayer() for _ in range(count)]


def _prepare(
    state: GameState, *, points: int | None = None, seed: int = 7, seat: int = 0
) -> Engine:
    """从人为局面起跑到座位 ``seat`` 的出牌阶段；``points`` 在**候选构造之前**落到池里。

    两步是刻意的：① 先跑 ``GAME_START``（蓄力点的开局播种 ``charge.x`` = 4 只在这里发生，
    先改点数会被覆盖）；② 再改 ``charge_points``、然后跑到出牌阶段——出牌阶段的候选面
    （含"A 族技能按钮亮不亮"）是在**到达那一步时现算**的，改晚了看不到 0 点的形态。
    """
    engine = Engine.from_state(state, seed=seed)
    engine._step()  # GAME_START（播种蓄力点）
    if points is not None:
        state.player(0).charge_points = points
    _drive(
        engine,
        _players(len(state.players)),
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and e.pending.actor == seat,
    )
    return engine


def _hand(state: GameState, seat: int = 0) -> int:
    return len(state.player(seat).hand)


def _turn_ends(engine: Engine) -> int:
    return sum(
        1
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.TURN_END
    )


def _turn_starts(engine: Engine) -> tuple[int, ...]:
    return tuple(
        record.actor
        for record in engine.records
        if record.kind == "timing" and record.timing is Timing.TURN_START
    )


class _Frame:
    """帧垫片：处理器只读 ``frame.data``。"""

    def __init__(self, **data) -> None:
        self.data = dict(data)


class _StubHost:
    """钩子处理器的垫片宿主：记账摸牌 / 压帧 / 公告（不跑引擎）。"""

    def __init__(self, state: GameState) -> None:
        self.state = state
        self.drawn: list[tuple[int, int]] = []
        self.frames: list[tuple[FrameKind, dict]] = []
        self.announced: list[tuple[int, tuple[int, ...]]] = []

    def draw_for_hand(self, frame, seat: int, n: int):
        del frame
        self.drawn.append((int(seat), int(n)))
        return True

    def push_frame(self, kind, data, *, timing=None):
        del timing
        self.frames.append((kind, dict(data)))
        return None

    def announce_skill(self, seat, skill_id, targets=(), *, variant=None):
        """公告只进帧外缓冲（窗口 1 的演出）：垫片照引擎的形状记一条，不判 ``skill_id``。"""
        del skill_id, variant
        self.announced.append((int(seat), tuple(int(target) for target in targets)))

    def targets(self) -> list[int]:
        return [int(data["target"]) for _kind, data in self.frames]


def _pump(host: _StubHost, handler, frame: _Frame, *, limit: int = 12) -> None:
    """反复重入处理器直到它走完（每次压帧后引擎会重入同一处理器）。"""
    for _ in range(limit):
        if handler(host, frame) is None:
            return
    raise AssertionError("处理器重入上限内没有走完")


# ---------------------------------------------------------------------------
# 1 / 2：消耗与取消
# ---------------------------------------------------------------------------


def test_sizi_spends_one_to_four_charge_points() -> None:
    """Q3 A：X ∈ [1, 当前点数]（选项逐档为「N 点」）；0 点 ⇒ 按钮不亮。

    1..当前点数逐档铺开；付掉 X 点后窗口的 ``remaining`` 就是 X。0 点时候选里根本没有
    这条技能（不是"点了没反应"）。
    """
    def activate(points: int, amount: str | None):
        script = _SiziScript(activate=True, amount=amount)
        state = _board()
        engine = _prepare(state, points=points)
        if points <= 0:
            offered = [
                action
                for action in engine.pending.legal_actions
                if isinstance(action, ActivateSkill) and action.skill_id == SIZI
            ]
            assert offered == [], "0 点 ⇒ 候选不产出（按钮不亮）"
            return state, points, script.amount_options
        _drive(
            engine,
            [script] + _players(1),
            lambda e: e.pending is not None
            and e.pending.kind == QueryKind.PLAY_PHASE
            and script.answered,
        )
        return state, state.player(0).charge_points, script.amount_options

    state, left, options = activate(3, "3 点")
    assert options == ("1 点", "2 点", "3 点"), "选项 = 1..当前点数"
    assert left == 0, "付掉 3 点"
    assert sizi_window(state, 0) == (3, False), "remaining = X = 3（体力 4 ⇒ 无额外分支）"

    _state4, left4, options4 = activate(4, "4 点")
    assert options4 == ("1 点", "2 点", "3 点", "4 点")
    assert left4 == 0

    empty, _points, options0 = activate(0, None)
    assert options0 == (), "连 X 那一问都不该发生"
    assert sizi_window(empty, 0) == (0, False)


def test_sizi_cancel_costs_nothing() -> None:
    """Q3 兜底：在 X 那一问取消 ⇒ 整条不发动、代价没付、窗口不落。"""
    script = _SiziScript(activate=True, amount=None)
    state = _board()
    engine = _prepare(state, points=3)
    _drive(
        engine,
        [script] + _players(1),
        lambda e: e.pending is not None
        and e.pending.kind == QueryKind.PLAY_PHASE
        and script.answered,
    )

    assert state.player(0).charge_points == 3, "取消 = 代价没付"
    assert sizi_window(state, 0) == (0, False), "没有激活状态"


# ---------------------------------------------------------------------------
# 3：效果 1（所有角色使用【杀】伤害 +1，卡牌级、不看 owner）
# ---------------------------------------------------------------------------


def test_sizi_deals_one_extra_damage_for_every_slash() -> None:
    """效果 1：``DAMAGE_BASE_AMOUNT`` 卡牌级 +1 —— **别人的**【杀】同样吃（「所有角色」）。"""
    state = _board(points=3)
    _sizi_begin(state, 0, 3)
    slash = pure_virtual_card(state, "slash")
    peach = pure_virtual_card(state, "peach")

    base = damage_amount(state, source=1, target=0, card=slash, base=1, chain=False)
    assert base == 2, "座位 1 的【杀】：基数 1 → 2（不看 ctx.owner == ctx.subject）"
    assert (
        damage_amount(state, source=0, target=1, card=slash, base=1, chain=False) == 2
    ), "持有者自己的【杀】同样 +1"
    assert (
        damage_amount(state, source=1, target=0, card=peach, base=1, chain=False) == 1
    ), "不是【杀】⇒ 不加"

    inactive = _board(points=3)
    assert (
        damage_amount(inactive, source=1, target=0, card=slash, base=1, chain=False) == 1
    ), "未激活 ⇒ 不加"
    assert (
        _sizi_damage_bonus(
            state, ModifierContext(subject=1, owner=0, card=None), 1
        )
        == 1
    ), "没有渠道牌（无来源伤害）⇒ 不加"


# ---------------------------------------------------------------------------
# 4 / 10：摸两张的时点与持续回合（Q1 A）
# ---------------------------------------------------------------------------


def test_sizi_draws_two_at_every_turn_end_including_own() -> None:
    """效果 2 的摸牌段：**每个**角色回合末都摸 2 张（含发动者自己的回合末）。"""
    state = _board()
    engine = _prepare(state)
    _sizi_begin(state, 0, 2)
    baseline = _hand(state)
    _drive(engine, _players(2), lambda e: _turn_ends(e) >= 2)

    assert _hand(state) == baseline + 4, "自己的回合末 +2、下家的回合末再 +2"
    assert _turn_ends(engine) == 2
    assert state.player(1).hp == 4, "摸牌只给持有者（不是当前回合角色）"


def test_sizi_expires_after_x_turn_ends() -> None:
    """Q1 A：X 个回合**含发动的那一个回合末**——X=1 ⇒ 本回合末触发一次后结束。"""
    state = _board()
    engine = _prepare(state)
    _sizi_begin(state, 0, 1)
    baseline = _hand(state)
    _drive(engine, _players(2), lambda e: _turn_ends(e) >= 1)

    assert _hand(state) == baseline + 2, "发动回合的回合末就触发（摸 2）"
    assert sizi_window(state, 0) == (0, False), "X=1 ⇒ 本回合末之后立刻结束"


# ---------------------------------------------------------------------------
# 5 / 7 / 9：失体力的集合与顺序（Q5 A）
# ---------------------------------------------------------------------------


def _record_slash_use(state: GameState, seat: int) -> None:
    """让「座位 ``seat`` 使用了一张【杀】」这件事按真实的钩子路径落位。"""
    slash = pure_virtual_card(state, "slash")
    host = _StubHost(state)
    frame = _Frame(skill_owner=0, source=int(seat), card=slash)
    assert _sizi_use_condition(host, _frame_for_condition(state, 0, seat, slash))
    _sizi_note_use(host, frame)


def _frame_for_condition(state: GameState, owner: int, seat: int, card):
    del state
    return _Frame(**{MATCH_OWNER_KEY: int(owner), "source": int(seat), "card": card})


def test_sizi_each_slash_user_loses_one_hp_once_per_turn() -> None:
    """效果 2 的失体力段：同一角色一回合多次使用仍然只失 1 点。"""
    state = _board(points=2, seats=3)
    _sizi_begin(state, 0, 2)
    _record_slash_use(state, 1)
    _record_slash_use(state, 1)
    _record_slash_use(state, 2)

    host = _StubHost(state)
    frame = _Frame(skill_owner=0, source=1)
    _pump(host, _sizi_turn_end, frame)

    assert host.drawn == [(0, 2)], "先摸两张（一次）"
    assert host.targets() == [1, 2], "座位 1 只失 1 点（两次使用不叠加），座位 2 各失 1 点"
    assert sizi_window(state, 0) == (1, False), "结算完 remaining -1"


def test_sizi_life_loss_order_is_the_current_turn_seat_first() -> None:
    """Q5 A：从**当前回合角色**起逆时针逐个失 1 点（不是座位号升序）。"""
    state = _board(points=2, seats=4, turn_seat=2)
    _sizi_begin(state, 0, 2)
    for seat in (1, 2, 3):
        _record_slash_use(state, seat)

    host = _StubHost(state)
    frame = _Frame(skill_owner=0, source=2)
    _pump(host, _sizi_turn_end, frame)

    assert host.drawn == [(0, 2)], "先摸两张"
    assert host.targets() == [2, 3, 1], "当前回合角色（2）先，然后 3、0（无杀）、1"


def test_sizi_extra_effect_hits_the_turn_player_when_nobody_used_slash() -> None:
    """效果 3：X > 体力时，无人使用【杀】的回合末**当前回合角色**失 1 点。"""
    state = _board(hp=2, points=3, seats=3, turn_seat=1)
    _sizi_begin(state, 0, 3)
    assert sizi_window(state, 0) == (3, True), "X=3 > 体力 2 ⇒ 额外分支生效"

    host = _StubHost(state)
    frame = _Frame(skill_owner=0, source=1)
    _pump(host, _sizi_turn_end, frame)
    assert host.targets() == [1], "无人用杀 ⇒ 当前回合角色失 1 点（无来源）"
    assert all(
        data["source"] is None for kind, data in host.frames if kind is FrameKind.LIFE_DECREASE
    ), "失去体力没有来源（不是伤害）"

    used = _board(hp=2, points=3, seats=3, turn_seat=1)
    _sizi_begin(used, 0, 3)
    _record_slash_use(used, 2)
    host_used = _StubHost(used)
    _pump(host_used, _sizi_turn_end, _Frame(skill_owner=0, source=1))
    assert host_used.targets() == [2], "有人用杀 ⇒ 效果 3 不触发，只结算用杀者"


def test_sizi_extra_effect_requires_x_above_hp_at_activation() -> None:
    """Q2 A：额外分支在**发动时定格**；之后掉血不解锁、回血不取消。"""
    strict = _board(hp=3, points=2)
    _sizi_begin(strict, 0, 2)
    assert sizi_window(strict, 0) == (2, False), "X=2 不大于体力 3 ⇒ 无额外"
    strict.player(0).hp = 1
    host = _StubHost(strict)
    _pump(host, _sizi_turn_end, _Frame(skill_owner=0, source=1))
    assert host.targets() == [], "之后掉到 1 血也不解锁效果 3"

    boundary = _board(hp=3, points=3)
    _sizi_begin(boundary, 0, 3)
    assert sizi_window(boundary, 0) == (3, False), "X == 体力 ⇒ 不是「大于」"

    frozen = _board(hp=2, points=3)
    _sizi_begin(frozen, 0, 3)
    assert sizi_window(frozen, 0) == (3, True), "X=3 > 体力 2 ⇒ 额外"
    frozen.player(0).hp = 4
    host_frozen = _StubHost(frozen)
    _pump(host_frozen, _sizi_turn_end, _Frame(skill_owner=0, source=1))
    assert host_frozen.targets() == [1], "回满血也不取消（发动时定格）"


# ---------------------------------------------------------------------------
# 6：只算使用、不算打出（Q4 A）
# ---------------------------------------------------------------------------


def test_sizi_counts_uses_not_plays() -> None:
    """Q4 A：「使用过【杀】」只认 **使用**（USE_ON_USE），打出的【杀】不算。

    本仓的打出走 ``PLAY_ON_PLAY``，本条声明上**没有**它 ⇒ 【决斗】/【南蛮入侵】逼出的
    【杀】天然不记。这里用真的【南蛮入侵】打出窗口复核一次：座位 0（持有者）打出一张
    【杀】，回合末的「使用过【杀】」集合里没有他。
    """
    timings = [hook.timing for hook in CATALOG[SIZI].hooks]
    assert timings.count(Timing.USE_ON_USE) == 1
    assert Timing.PLAY_ON_PLAY not in timings, "打出不算（Q4 A）"

    barbarian = cards_of_type(CONTENT_PACK, "barbarian_invasion")[0]
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    state = _board(
        points=3,
        seats=3,
        hand=(slash,),
        turn_seat=1,
        deck=tuple(
            card_id
            for card_id in deck_excluding(CONTENT_PACK, slash, barbarian)
            if card_id not in (slash, barbarian)
        ),
    )
    state.player(1).hand.append(barbarian)
    engine = Engine.from_state(state, seed=7)
    barbarian_script = _SiziScript(play_type="barbarian_invasion")
    holder_script = _SiziScript(respond_type="slash")
    _drive(
        engine,
        [holder_script, barbarian_script, _players(1)[0]],
        lambda e: slash not in state.player(0).hand,
    )

    from sgs.skills.active import _sizi_used_slash

    assert _sizi_used_slash(state, 0) == frozenset(), "打出的【杀】不进「使用过【杀】」集合"

    use_state = _board(points=3, seats=3, turn_seat=1)
    _record_slash_use(use_state, 1)
    assert _sizi_used_slash(use_state, 0) == frozenset({1}), "使用才记"


# ---------------------------------------------------------------------------
# 11 / 12：`你的回合开始` 先到者结束（Q6 A）
# ---------------------------------------------------------------------------


def test_sizi_expires_at_the_owners_turn_start_even_before_x_turns() -> None:
    """「或者你的回合开始时」：X 没用完也在自己的回合开始清掉。"""
    state = _board()
    engine = _prepare(state)
    _sizi_begin(state, 0, 4)
    baseline = _hand(state)
    _drive(
        engine,
        _players(2),
        lambda e: _turn_ends(e) >= 2 and sizi_window(e.state, 0) == (0, False),
    )

    assert _turn_ends(engine) == 2, "只经过 2 个回合末就结束（X=4 没用完）"
    assert _hand(state) == baseline + 4, "两次回合末各摸 2 张；结束之后不再摸"


def test_sizi_extra_turn_start_also_expires() -> None:
    """Q6 A：**额外回合**的「你的回合开始」照样结束（额外回合不豁免）。"""
    state = _board()
    engine = _prepare(state)
    _sizi_begin(state, 0, 4)
    assert sizi_window(state, 0) == (4, False)
    # 本回合的「回合开始」已经在 `_prepare` 里跑过 ⇒ 只看这一行之后的回合开始记录。
    before = len(engine.records)
    engine.schedule_extra_turn(0)
    _drive(engine, _players(2), lambda e: sizi_window(e.state, 0) == (0, False))

    assert _turn_ends(engine) == 1, "只经过自己的那一个回合末（X=4 远未用完）"
    starts = [
        record.actor
        for record in engine.records[before:]
        if record.kind == "timing" and record.timing is Timing.TURN_START
    ]
    assert starts == [0], "结束点是**自己的**（额外）回合开始（不是下家的）"


# ---------------------------------------------------------------------------
# 13 / 14：失效暂停与重入不重复
# ---------------------------------------------------------------------------


def test_sizi_suspension_pauses_the_effect() -> None:
    """Q6 A：失效期间暂停——不加伤、回合末不摸牌；恢复后照旧（窗口还在）。"""
    state = _board()
    engine = _prepare(state)
    _sizi_begin(state, 0, 2)
    baseline = _hand(state)
    slash = pure_virtual_card(state, "slash")
    assert damage_amount(state, source=1, target=0, card=slash, base=1, chain=False) == 2

    engine.suppress_skills(0, "hero.jie_guanyu.yijue")
    assert damage_amount(state, source=1, target=0, card=slash, base=1, chain=False) == 1, (
        "失效 ⇒ 修饰器不进链"
    )
    _drive(engine, _players(2), lambda e: _turn_ends(e) >= 1)
    assert _hand(state) == baseline, "失效期间回合末不触发"
    assert sizi_window(state, 0) == (2, False), "暂停不是结束：窗口原样留着"


def test_sizi_suspended_draw_then_life_loss_resumes_without_repeating() -> None:
    """重入纪律：先摸的两张与已扣过的座位都不重来（失体力会压 LIFE_DECREASE / 死亡）。"""
    state = _board(points=2, seats=3, turn_seat=1)
    _sizi_begin(state, 0, 2)
    _record_slash_use(state, 1)
    _record_slash_use(state, 2)
    state.player(1).hp = 1

    host = _StubHost(state)
    frame = _Frame(skill_owner=0, source=1)
    assert _sizi_turn_end(host, frame) == "stay", "压出第一条失体力帧后让出"
    # 子帧跑完：座位 1 掉到 0 血 ⇒ 濒死没救回 ⇒ 阵亡。这里把**子帧的结果**摆好再重入——
    # 真引擎里同样是"重入同一个处理器，用杀集与已付事实都还在"。
    state.player(1).hp = 0
    state.player(1).alive = False
    _pump(host, _sizi_turn_end, frame)

    assert host.drawn == [(0, 2)], "只摸了两张（重入不重摸）"
    assert host.targets() == [1, 2], "死者不再挨第二次；死亡结算之后继续下一个座位"
    assert host.announced == [(0, (1, 2))], (
        "效果 2 的公告只落一次（`sizi_announced` 游标先落位再压帧）；目标 = 用杀集"
    )
    assert sizi_window(state, 0) == (1, False), "整段只跑一次（remaining 只减 1）"


# ---------------------------------------------------------------------------
# 15：短摸 ⇒ 平局（G10）
# ---------------------------------------------------------------------------


def test_sizi_short_draw_ends_in_a_draw() -> None:
    """G10：牌堆与弃牌堆都空时摸 2 张 ⇒ 平局并终止（不再继续失体力 / 扣回合）。"""
    # 牌堆只够摸牌阶段的 2 张 ⇒ 到回合末的两张就"短摸"了。
    state = _board(deck=tuple(deck_excluding(CONTENT_PACK)[:2]))
    engine = _prepare(state)
    _sizi_begin(state, 0, 2)
    _record_slash_use(state, 1)
    _drive(engine, _players(2), lambda e: e.finished)

    assert engine.pending_outcome is not None
    assert (engine.pending_outcome.result, engine.pending_outcome.reason) == (
        "draw",
        "both_decks_empty",
    )


# ---------------------------------------------------------------------------
# 16：座位标签（Q18；真投影 + BADGE_PROVIDERS）
# ---------------------------------------------------------------------------


def test_sizi_badge_shows_remaining_turns() -> None:
    """座位标签「肆恣 X」= 剩余回合数；额外分支加「（额外）」；未激活不画。

    判据走**真投影**（``visible_snapshot`` 的 ``players[].hero_tags``），不直调内部；
    同时钉住 ``BADGE_PROVIDERS`` 的 ``SELF`` 档与「公开」这一条（查看者不是持有者时
    同样看得见）。
    """
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import BADGE_PROVIDERS, BadgeScope, visible_snapshot

    assert BADGE_PROVIDERS[SIZI] == ((BadgeScope.SELF, BADGE_PROVIDERS[SIZI][0][1]),)
    assert BADGE_PROVIDERS[SIZI][0][0] is BadgeScope.SELF, "标签画在持有者自己的座位上"

    state = _board(points=3, hp=2, seats=2)
    engine = Engine.from_state(state, seed=1)
    offline = SimpleNamespace(engine=engine, human_seat=0, pack=CONTENT_PACK)
    assert visible_snapshot(offline)["players"][0]["hero_tags"] == [], "未激活不画"

    _sizi_begin(state, 0, 3)
    snapshot = visible_snapshot(offline)
    assert snapshot["players"][0]["hero_tags"] == [
        {"tag": "sizi", "label": "肆恣 3（额外）"}
    ], "X=3 > 体力 2 ⇒ 额外分支"
    assert snapshot["players"][1]["hero_tags"] == [], "SELF 档只画在持有者座位上"

    observer = SimpleNamespace(engine=engine, human_seat=1, pack=CONTENT_PACK)
    assert visible_snapshot(observer)["players"][0]["hero_tags"] == [
        {"tag": "sizi", "label": "肆恣 3（额外）"}
    ], "公开：别的座位也看得见（回合数由公开的蓄力点消耗推出）"

    _sizi_begin(state, 0, 2)
    assert visible_snapshot(offline)["players"][0]["hero_tags"] == [
        {"tag": "sizi", "label": "肆恣 2"}
    ], "没有额外分支时不写后缀"


# ---------------------------------------------------------------------------
# 窗口 1 修复（用户验收第一窗的两条报障）
#
# - **缺陷 1（行为）**：「于本回合内使用过【杀】的角色」是**回合级事实**——发动前本回合
#   用过的也算。位集只由每个 ``TURN_START`` 清；``_sizi_begin`` / ``_sizi_end`` 一律不碰。
#   用户复现次序：先用【杀】→ 再发动肆恣 → 本回合不再出杀 → 回合末，用杀者**照样**失 1 点。
# - **缺陷 2（表现）**：三类效果各要一次墨字 + 语音（① 增伤 / ② 摸牌 + 失体力 / ③ 额外
#   失体力）。判据面 = ``Engine.skill_activations``（帧外只增缓冲：不进记录流、不消耗随机
#   数 ⇒ 金录像逐字节不变）；未激活的对照组一条都不许有。
#
# 探针分工：缺陷 1 的**效果 3 一侧**用处理器级垫片——用杀者（座位 2）与当前回合角色
# （座位 0）必须是两个人才分得开"② 结算用杀者"与"③ 误判无人用杀后结算当前回合角色"；
# 其余全部走**真引擎**（真【杀】/ 真 ``TURN_END`` / 真失体力帧）。
# ---------------------------------------------------------------------------


def _sizi_announcements(engine: Engine) -> list:
    """发动缓冲里属于【肆恣】的公告条目（公告不进记录流，只在这里看得到）。"""
    return [event for event in engine.skill_activations if event.skill_id == SIZI]


def _record_shape(engine: Engine, since: int) -> list[tuple]:
    """记录流的**形态**（种类 / 时机 / 主体），不含数值：钉"公告与 +1 都不改记录流"。"""
    return [
        (record.kind, getattr(record, "timing", None), getattr(record, "actor", None))
        for record in engine.records[since:]
    ]


def test_sizi_keeps_the_slash_used_before_activation_at_turn_end() -> None:
    """缺陷 1（用户复现的原始次序）：先用【杀】→ 再发动肆恣 → 本回合不再出杀 ⇒
    回合末**用杀者照样失 1 点**。

    「本回合使用过【杀】」是回合级事实（发动前用过的也算）；唯一复位点是每个
    ``TURN_START``——``_sizi_begin`` / ``_sizi_end`` 清它就把这条事实抹掉了。
    """
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    state = _board(points=3, hand=(slash,))
    engine = _prepare(state, points=3)
    script = _SiziScript(activate=True, play_type="slash", play_first=True, amount="1 点")
    _drive(
        engine,
        [script, _players(1)[0]],
        lambda e: sizi_window(e.state, 0) != (0, False),
    )

    assert script.played and script.activated, "构造前提：先出【杀】、后发动肆恣"
    assert state.player(1).hp == 3, "前提：那一张【杀】命中过（发动前，没有 +1）"
    assert sizi_window(state, 0) == (1, False)
    assert _sizi_used_slash(state, 0) == frozenset({0}), (
        "发动不清「本回合用杀」位集（`_sizi_begin` 的旧实现就是在这里抹掉的）"
    )
    before = len(engine.records)

    _drive(engine, _players(2), lambda e: len(_turn_starts(e)) >= 2)

    assert state.player(0).hp == 3, "用杀者在回合末失 1 点"
    assert [
        record.actor
        for record in engine.records[before:]
        if record.kind == "timing" and record.timing is Timing.LIFE_DECREASE_BEFORE
    ] == [0], "失体力的是**用杀者**（座位 0）"


def test_sizi_counts_a_slash_used_before_activation_for_the_extra_branch() -> None:
    """缺陷 1（效果 3 一侧）：发动前有人用过【杀】⇒ 额外分支**不**触发。

    固定前 ``_sizi_begin`` 把位集清掉，回合末读成"无人用杀" ⇒ 额外分支会多扣当前回合
    角色 1 点。用三名角色把两支分开：用杀者 = 座位 2、当前回合角色 = 座位 0 ⇒
    固定后的结算目标只有 2。
    """
    state = _board(hp=3, points=4, seats=3, turn_seat=0)
    _record_slash_use(state, 2)  # 发动**之前**本回合用过的【杀】
    _sizi_begin(state, 0, 4)  # X=4 > 体力 3 ⇒ 额外分支生效
    assert sizi_window(state, 0) == (4, True), "构造前提：额外分支已生效"
    assert _sizi_used_slash(state, 0) == frozenset({2}), "发动不抹「本回合用杀」位集"

    host = _StubHost(state)
    _pump(host, _sizi_turn_end, _Frame(skill_owner=0, source=0))

    assert host.targets() == [2], (
        "本回合有人用过【杀】⇒ 额外分支不触发；只结算用杀者（不是当前回合角色 0）"
    )


def test_sizi_announces_every_bonus_damage_and_stays_silent_when_inactive() -> None:
    """缺陷 2 / 效果 1：+1 **真的加上**时公告一次（座位 = 持有者，目标 = 挨打的人）。

    未激活的对照组一条都没有——判据是"效果发生了"，不是"这张牌是【杀】族"；同时钉住
    公告与 +1 都不改记录流形态（金录像的机械前提）。
    """
    slash = cards_of_type(CONTENT_PACK, "slash")[0]
    active = _board(points=3, hand=(slash,))
    engine = _prepare(active, points=3)
    _sizi_begin(active, 0, 2)
    before = len(engine.records)
    # 停点 = **整次使用结算完**（栈出空）：受伤害后的时机在扣血子帧之后才派发，
    # 只钉 "hp 掉了" 会停在子帧里、看不到 `DAMAGE_AFTER_TAKE` 上的那一段。
    _drive(
        engine,
        [_SiziScript(play_type="slash"), _players(1)[0]],
        lambda e: active.player(1).hp < 4 and not e.stack.frames,
    )

    assert active.player(1).hp == 2, "前提：+1 真的加到这次伤害上（4 → 2）"
    events = _sizi_announcements(engine)
    assert [(event.seat, event.targets) for event in events] == [(0, (1,))], (
        "一次 +1 ⇒ 一条公告；目标 = 这次伤害的承受者（不是来源、也不是空目标）"
    )
    assert events[0].ink is True, "墨字 + 语音（ink 轴缺省亮）"
    shape = _record_shape(engine, before)

    plain = _board(points=3, hand=(slash,))
    plain_engine = _prepare(plain, points=3)
    plain_before = len(plain_engine.records)
    _drive(
        plain_engine,
        [_SiziScript(play_type="slash"), _players(1)[0]],
        lambda e: plain.player(1).hp < 4 and not e.stack.frames,
    )
    assert plain.player(1).hp == 3, "未激活 ⇒ 没有 +1"
    assert _sizi_announcements(plain_engine) == [], "未激活 ⇒ 一条公告都没有"
    assert _record_shape(plain_engine, plain_before) == shape, (
        "公告与 +1 都不改记录流形态（只多一条帧外缓冲 + 一个数值）"
    )


def test_sizi_announces_the_turn_end_effect_with_the_slash_users() -> None:
    """缺陷 2 / 效果 2：每个回合末**一条**（摸两张 + 用杀者失体力），目标 = 用杀者。

    未激活的对照组一条都没有（强制段默认静默，公告只由 handler 按效果现落）。
    """
    state = _board(points=3, seats=3)
    engine = _prepare(state, points=3)
    _sizi_begin(state, 0, 2)
    _record_slash_use(state, 1)
    _drive(engine, _players(3), lambda e: len(_turn_starts(e)) >= 2)

    assert [(event.seat, event.targets) for event in _sizi_announcements(engine)] == [
        (0, (1,))
    ], "回合末一条公告；目标 = 本回合用过【杀】的座位（效果 2 的集合面）"
    assert state.player(1).hp == 3, "前提：效果 2 真的结算了（座位 1 失 1 点）"

    silent = _board(points=3, seats=3)
    silent_engine = _prepare(silent, points=3)
    _drive(silent_engine, _players(3), lambda e: len(_turn_starts(silent_engine)) >= 2)
    assert _sizi_announcements(silent_engine) == [], "未激活 ⇒ 回合末一条公告都没有"


def test_sizi_announces_the_extra_effect_for_the_turn_player() -> None:
    """缺陷 2 / 效果 3：无人用杀的回合末多公告一条，目标 = **当前回合角色**。

    次序 = ② 的公告（无人用杀 ⇒ 空目标）→ ③ 的公告（当前回合角色）→ 那 1 点失体力。
    """
    state = _board(hp=2, points=4)
    engine = _prepare(state, points=4)
    _sizi_begin(state, 0, 4)
    assert sizi_window(state, 0) == (4, True), "X=4 > 体力 2 ⇒ 额外分支生效"
    _drive(engine, _players(2), lambda e: len(_turn_starts(e)) >= 2)

    assert [(event.seat, event.targets) for event in _sizi_announcements(engine)] == [
        (0, ()),
        (0, (0,)),
    ], "② 先公告（无人用杀 ⇒ 空目标），③ 再公告且目标 = 当前回合角色"
    assert state.player(0).hp == 1, "前提：效果 3 真的结算了（当前回合角色失 1 点）"


# ---------------------------------------------------------------------------
# 票 11：【迂难】+【克昌】的实现（Q12–Q18；票面 §6 的 19 条）
#
# 本段引入的驱动 / 垫片：
#
# - ``_four_seat_board``：4 人身份局（座位 0 = 主公势钟会）；身份局是**唯一**能让「武将牌上
#   的主公技【克昌】」产出实例的形态（``_identity_gates_out`` 只拦 ``HERO_CARD``），也是
#   「一轮里先死一个人、再打出一个濒死」的最小座位数（2 人局首死即终局）。
# - ``_yunan_game``：GAME_START → 第 1 轮 ROUND_START 之后 ``declare_death`` 判死座位 2
#   （簿记段由**真** ``DEATH_AFTER`` 派发），于是「本轮已有角色死亡」位是真的、不是手写。
# - 濒死 / 濒死后的链路全部走**真引擎**（真【杀】/ 真 ``LIFE_DECREASE`` 帧）；只有「上限减少
#   导致的濒死」按票 06 的实测落成合成帧（见那条测试的 docstring）。
# - ``_effect_engine``：效果级的 2 人局（非身份局），用于直接调 ``_yunan_effect`` /
#   ``_kechang_*`` 的处理器（与 09 的 ``_StubHost`` 同一手法；``set_kingdom`` /
#   ``grant_skill`` / ``upgrade_skill`` 都走**真**引擎写口）。
# ---------------------------------------------------------------------------

from sgs.data import Identity, RuleConfig  # noqa: E402
from sgs.effects import check_targets  # noqa: E402
from sgs.resolution import Frame, Tag, has_tag  # noqa: E402
from sgs.skills import SkillSourceKind, resolve_instances, skill_level  # noqa: E402
from sgs.skills.catalog import (  # noqa: E402
    awakening_skill_awakened,
    satisfy_awakening_condition,
)
from sgs.skills.hero_bingshi_shi import (  # noqa: E402
    KECHANG,
    YUNAN,
    _kechang_unresponsive,
    _kechang_unresponsive_condition,
    _yunan_condition,
    _yunan_effect,
    _yunan_round_death,
)

_YD_SLASH = cards_of_type(CONTENT_PACK, "slash")[0]
_YD_SLASH_SECOND = cards_of_type(CONTENT_PACK, "slash")[1]
_YD_DODGE = cards_of_type(CONTENT_PACK, "dodge")[0]
_YD_HORSE_DEFENSE = cards_of_type(CONTENT_PACK, "jueying")[0]
"""+1 坐骑（绝影）：让座位 2 从座位 0 看是距离 2（攻击范围 1 之外）。"""


def _four_seat_board(
    *,
    seat0_hp: int = 4,
    seat0_hp_max: int = 4,
    seat0_hand: tuple[int, ...] = (),
    seat0_kingdom: Kingdom | None = Kingdom.WEI,
    seat0_identity: Identity | None = Identity.LORD,
    seat1_hp: int = 4,
    seat1_hp_max: int = 4,
    seat1_hand: tuple[int, ...] = (),
    seat1_kingdom: Kingdom | None = None,
    seat1_identity: Identity | None = Identity.LOYALIST,
    seat2_identity: Identity | None = Identity.REBEL,
    seat2_equip: tuple[int, ...] = (),
    seat3_kingdom: Kingdom | None = None,
    seat3_identity: Identity | None = Identity.RENEGADE,
) -> GameState:
    """4 人身份局：座位 0 = 势钟会（缺省主公），座位 1 = 忠臣，座位 2 = 反贼，座位 3 = 内奸。

    身份 / 座位 2 的装备可逐个覆盖（窗口 1 的非主公回归：座位 0 = 忠臣 / 内奸、主公挪到
    别的座位；+1 坐骑把距离 2 的目标做成"攻击范围外"）。
    """
    return build_state(
        pack=CONTENT_PACK,
        seats=[
            SeatSpec(
                hp=seat0_hp,
                hp_max=seat0_hp_max,
                hand=tuple(seat0_hand),
                hero=HERO,
                kingdom=seat0_kingdom,
                identity=seat0_identity,
            ),
            SeatSpec(
                hp=seat1_hp,
                hp_max=seat1_hp_max,
                hand=tuple(seat1_hand),
                kingdom=seat1_kingdom,
                identity=seat1_identity,
            ),
            SeatSpec(
                hp=4,
                hp_max=4,
                equip=tuple(seat2_equip),
                identity=seat2_identity,
            ),
            SeatSpec(
                hp=4,
                hp_max=4,
                kingdom=seat3_kingdom,
                identity=seat3_identity,
            ),
        ],
        deck=deck_excluding(CONTENT_PACK, *seat0_hand, *seat1_hand, *seat2_equip),
        turn_seat=0,
        phase=Phase.PLAY,
        rule_config=RuleConfig(player_count=4),
    )


def _settle(engine: Engine) -> None:
    """把栈上已经压好的子帧跑完（不推进回合环）。"""
    for _ in range(400):
        if not engine.stack.frames:
            return
        query = engine.pending
        if query is not None:
            engine.submit(_pass(query))
            continue
        engine._step()
    raise AssertionError("结算栈没有在推进上限内清空")


def _yunan_game(
    *, prior_death: bool = True, prior_death_seat: int = 2, **board
) -> tuple[Engine, GameState]:
    """跑完 GAME_START 与第 1 轮 ROUND_START；``prior_death`` ⇒ 判死 ``prior_death_seat``。

    两次 ``_step`` 是刻意的：轮边界（``ROUND_START``）在第一个回合**之前**派发，而
    【迂难】的复位钩子就挂在那里——死亡必须发生在复位**之后**，否则位会被当场清掉。
    ``prior_death_seat`` 让"本轮已有死亡"与"留给【杀】/ 距离的活座位"分开（窗口 1 的
    非主公回归需要座位 2 活着当距离 2 的目标）。
    """
    state = _four_seat_board(**board)
    engine = Engine.from_state(state, seed=7)
    engine._step()  # GAME_START
    engine._step()  # 第 1 轮 ROUND_START
    assert engine.pending is None
    if prior_death:
        declare_death(engine, prior_death_seat)
        _settle(engine)
    return engine, state


def _play_phase_of(engine: Engine, seat: int) -> bool:
    return (
        engine.pending is not None
        and engine.pending.kind == QueryKind.PLAY_PHASE
        and engine.pending.actor == seat
    )


def _slash_action(query, *, card: int, target: int):
    for action in query.legal_actions:
        if (
            isinstance(action, UseCard)
            and action.card.card_id == card
            and action.targets == (target,)
        ):
            return action
    return None


def _play_slash(engine: Engine, *, seat: int, card: int, target: int) -> None:
    _drive(engine, _players(4), lambda e: _play_phase_of(e, seat))
    action = _slash_action(engine.pending, card=card, target=target)
    assert action is not None, "构造前提：这张【杀】对这名目标应可选"
    engine.submit(action)


def _records_since(engine: Engine, before: int) -> list:
    return list(engine.records[before:])


def _timings_since(engine: Engine, before: int, timing: Timing) -> list:
    return [
        record
        for record in _records_since(engine, before)
        if record.kind == "timing" and record.timing is timing
    ]


def _drive_to_timing(engine: Engine, before: int, timing: Timing) -> None:
    _drive(
        engine,
        _players(4),
        lambda e: bool(_timings_since(e, before, timing)),
    )


def _run_awakening(*, target_hand: tuple[int, ...] = ()):
    """座位 0 用一张【杀】把座位 1 打进濒死；返回 ``(engine, state, 记录基线)``。"""
    engine, state = _yunan_game(
        seat0_hand=(_YD_SLASH,), seat1_hp=1, seat1_hand=target_hand
    )
    before = len(engine.records)
    _play_slash(engine, seat=0, card=_YD_SLASH, target=1)
    _drive_to_timing(engine, before, Timing.NEAR_DEATH_AFTER)
    return engine, state, before


def _effect_engine(
    *,
    identity: Identity | None = None,
    alive: bool = True,
    kingdom: Kingdom | None = Kingdom.WEI,
) -> Engine:
    """效果级 2 人局：座位 0 = 势钟会（可给身份 / 存活 / 势力），座位 1 无武将。"""
    state = build_state(
        pack=CONTENT_PACK,
        seats=[
            SeatSpec(hp=4, hp_max=4, hero=HERO, kingdom=kingdom, identity=identity),
            SeatSpec(),
        ],
        deck=deck_excluding(CONTENT_PACK),
    )
    state.player(0).alive = alive
    return Engine.from_state(state, seed=1)


def _effect_frame(owner: int = 0) -> Frame:
    return Frame(
        kind=FrameKind.SKILL,
        data={MATCH_OWNER_KEY: owner, "skill_owner": owner},
    )


def _level_changes(engine: Engine) -> list[tuple[int, int]]:
    return [
        (record.before, record.after)
        for record in engine.records
        if record.kind == "delta" and record.delta_type == "skill_level_change"
    ]


class _DodgePlayer(PassPlayer):
    """被问【闪】就打出（其余最小应答）。"""

    def respond(self, query):
        if query.kind == "DODGE":
            for action in query.legal_actions:
                if isinstance(action, UseCard) and action.card.type == "dodge":
                    return action
        return super().respond(query)


# ---------------------------------------------------------------------------
# 17 / 18 / 19 / 20 / 21 / 22 / 23 / 24 / 25 / 26：迂难（Q12–Q14）
# ---------------------------------------------------------------------------


def test_yunan_awakens_on_a_damage_caused_near_death_after_a_death_this_round() -> None:
    """Q12B / Q13A / Q14A：本轮死过人 + 这一次濒死是**你造成的伤害** ⇒ 觉醒。

    整条链是真的：真 ``declare_death`` 落簿记位（``DEATH_AFTER``）、真【杀】压出真
    ``NEAR_DEATH`` 帧（``damage_source == 你``），觉醒位由派发环在 effect 之后落。
    """
    engine, state, _before = _run_awakening()

    assert _yunan_round_death(state, 0) is True, "本轮已有角色死亡（座位 2 的簿记段）"
    assert awakening_skill_awakened(state, 0, YUNAN) is True
    assert state.player(0).kingdom is Kingdom.QUN, "势力变更为群"
    assert skill_level(state, 0, KECHANG) == 2, "主公已有克昌 ⇒ 升级（不是再获得一份）"
    assert state.player(0).granted_skills == [], "不重复授予"
    assert _level_changes(engine) == [(1, 2)]


def test_yunan_does_not_trigger_on_a_life_loss_you_caused() -> None:
    """Q12B：失去体力（``source is None``，规则 §4.15）不触发【迂难】。

    这正是【肆恣】效果 2/3 的形态（``LIFE_DECREASE`` 无来源）：濒死帧的
    ``damage_source`` 是 ``None`` ⇒ 标准判定的**时机**判假。本条不手写条件帧，
    而是压一条与【肆恣】同形的真 ``LIFE_DECREASE`` 帧走完整条濒死链。
    """
    engine, state = _yunan_game(seat1_hp=1, seat0_hand=())
    assert _yunan_round_death(state, 0) is True, "构造前提：本轮已有死亡"
    before = len(engine.records)
    engine.push_frame(
        FrameKind.LIFE_DECREASE,
        {
            "target": 1,
            "source": None,
            "amount": 1,
            "card": None,
            "use_timing": None,
        },
        timing=Timing.LIFE_DECREASE_BEFORE,
    )
    _drive_to_timing(engine, before, Timing.NEAR_DEATH_AFTER)

    assert _timings_since(engine, before, Timing.NEAR_DEATH_ENTER), "濒死确实发生了"
    assert awakening_skill_awakened(state, 0, YUNAN) is False, "失去体力不算「你造成的伤害」"
    assert state.player(0).kingdom is Kingdom.WEI, "势力不变"
    assert skill_level(state, 0, KECHANG) == 1, "克昌不升级"


def test_yunan_does_not_trigger_on_a_max_hp_reduction_near_death() -> None:
    """Q12B：上限减少导致的濒死同样不算「你造成的伤害」。

    票 06 的实测：减侧 0 档是**直接死亡**（规则 L431–433），不进濒死；非 0 档只夹体力到
    新上限，也不开濒死。故这条按两半钉：① 真 ``reduce_hp_max`` 到 0 时**没有**
    ``NEAR_DEATH_ENTER``；② 万一出现"上限减少导致的濒死"，它的 ``damage_source`` 只能是
    ``None`` ⇒ 条件为假。
    """
    engine, state = _yunan_game(seat1_hp=1, seat1_hp_max=1, seat0_hand=())
    assert _yunan_round_death(state, 0) is True
    before = len(engine.records)
    carrier = Frame(kind=FrameKind.SKILL, frame_id=0)
    assert engine.reduce_hp_max(carrier, 1, 1) == "stay", "reduce_hp_max 压帧后必须让出"
    _drive(engine, _players(4), lambda e: not e.stack.frames)

    assert _timings_since(engine, before, Timing.NEAR_DEATH_ENTER) == [], (
        "上限减到 0 直接死亡、不经过濒死（票 06）"
    )
    assert awakening_skill_awakened(state, 0, YUNAN) is False

    frame = _Frame(**{MATCH_OWNER_KEY: 0, "target": 1, "damage_source": None})
    assert _yunan_condition(_StubHost(state), frame) is False


def test_yunan_does_not_trigger_on_another_seats_damage() -> None:
    """Q14A 的时机侧：濒死必须由**你**造成的伤害导致；别人把座位 0 打进濒死不算。

    本轮已有死亡位是**真**的（座位 2），故这里唯一不成立的是"伤害来源是持有者"。
    """
    engine, state = _yunan_game(
        seat0_hp=1,
        seat0_hand=(),
        seat1_hand=(_YD_SLASH_SECOND,),
    )
    before = len(engine.records)
    _play_slash(engine, seat=1, card=_YD_SLASH_SECOND, target=0)
    _drive_to_timing(engine, before, Timing.NEAR_DEATH_AFTER)

    assert state.player(0).hp <= 0, "构造前提：座位 0 真的进入了濒死"
    assert awakening_skill_awakened(state, 0, YUNAN) is False
    assert state.player(0).kingdom is Kingdom.WEI
    assert skill_level(state, 0, KECHANG) == 1


def test_yunan_round_death_flag_resets_at_round_start() -> None:
    """Q13A：位 = ``DEATH_AFTER`` 簿记 + ``ROUND_START`` 复位（位住迂难自己的
    ``skill_state``，不是全局字段）。"""
    engine, state = _yunan_game(prior_death=False)
    assert _yunan_round_death(state, 0) is False, "开局还没有人死"

    declare_death(engine, 2)
    _settle(engine)
    assert _yunan_round_death(state, 0) is True, "死亡后的簿记段置位"

    _drive(
        engine,
        _players(4),
        lambda e: sum(
            1
            for record in e.records
            if record.kind == "timing" and record.timing is Timing.ROUND_START
        )
        >= 2,
    )
    assert _yunan_round_death(state, 0) is False, "新的一轮开始时复位"


def test_yunan_changes_kingdom_to_qun() -> None:
    """效果第一段：势力 → 群（``Engine.set_kingdom`` 的唯一写入口）；重入不重复。"""
    engine = _effect_engine(kingdom=Kingdom.WEI)
    state = engine.state
    frame = _effect_frame()

    assert _yunan_effect(engine, frame) is None
    assert state.player(0).kingdom is Kingdom.QUN
    assert _yunan_effect(engine, frame) is None, "帧内游标把第二段走完后再来一次是零动作"
    assert state.player(0).kingdom is Kingdom.QUN


def test_yunan_grants_kechang_to_a_non_lord() -> None:
    """第二段：没有克昌 ⇒ ``grant_skill``（非主公的武将牌上**没有**主公技，必须走获得）。"""
    engine = _effect_engine(identity=None)
    state = engine.state
    assert skill_level(state, 0, KECHANG) == 1

    assert _yunan_effect(engine, _effect_frame()) is None

    assert state.player(0).granted_skills == [KECHANG]
    assert any(
        record.kind == "delta" and record.delta_type == "skill_gain"
        for record in engine.records
    ), "获得是公开事实（skill_gain delta）"
    assert skill_level(state, 0, KECHANG) == 1, "刚获得的克昌是 1 级"


def test_yunan_upgrades_kechang_when_the_lord_already_has_it() -> None:
    """Q15B / Q16A：主公的武将牌上本来就有 1 级克昌 ⇒ 升级（不变成两份）。"""
    engine = _effect_engine(identity=Identity.LORD)
    state = engine.state

    assert _yunan_effect(engine, _effect_frame()) is None

    assert skill_level(state, 0, KECHANG) == 2
    assert state.player(0).granted_skills == []
    assert _level_changes(engine) == [(1, 2)], "只发一条公开的等级变化"


def test_yunan_does_not_awaken_twice() -> None:
    """觉醒位由派发环落；之后再满足条件也不重入（势力 / 等级都不再动）。"""
    engine, state, _before = _run_awakening()
    assert awakening_skill_awakened(state, 0, YUNAN) is True

    frame = _Frame(
        **{MATCH_OWNER_KEY: 0, "target": 1, "damage_source": 0, "dying": True}
    )
    assert _yunan_round_death(state, 0) is True, "构造前提：位还在（本轮没结束）"
    assert _yunan_condition(_StubHost(state), frame) is False, "已觉醒 ⇒ 条件不再成立"
    assert skill_level(state, 0, KECHANG) == 2


def test_yunan_dead_owner_grants_nothing() -> None:
    """持有者已阵亡 ⇒ ``grant_skill`` 返回 ``False``（授予口挡着），什么都不获得。"""
    engine = _effect_engine(identity=None, alive=False)
    state = engine.state

    assert _yunan_effect(engine, _effect_frame()) is None

    assert state.player(0).granted_skills == []
    assert state.player(0).alive is False
    assert skill_level(state, 0, KECHANG) == 1


def test_yunan_huishi_satisfies_the_condition_but_not_the_timing() -> None:
    """Q14A：【辉逝】只满足**条件**——濒死仍须是"你造成的伤害"导致的。"""
    engine = _effect_engine()
    state = engine.state
    assert satisfy_awakening_condition(state, 0, YUNAN) is True

    damaged_by_owner = _Frame(**{MATCH_OWNER_KEY: 0, "target": 1, "damage_source": 0})
    assert _yunan_condition(_StubHost(state), damaged_by_owner) is True

    life_loss = _Frame(**{MATCH_OWNER_KEY: 0, "target": 1, "damage_source": None})
    assert _yunan_condition(_StubHost(state), life_loss) is False, "辉逝不满足时机"
    another_seat = _Frame(**{MATCH_OWNER_KEY: 0, "target": 1, "damage_source": 1})
    assert _yunan_condition(_StubHost(state), another_seat) is False


# ---------------------------------------------------------------------------
# 27 / 28 / 29 / 30 / 31 / 32 / 33：克昌（Q15–Q18）
# ---------------------------------------------------------------------------


def _kechang_state(*, owner_level: int = 1, target_hand: tuple[int, ...] = ()):
    """4 人身份局：座位 0 = 主公势钟会（武将牌上有 1 级克昌），座位 1 = 4 血目标。"""
    state = _four_seat_board(
        seat0_hand=(_YD_SLASH,),
        seat1_hand=tuple(target_hand),
        seat1_kingdom=Kingdom.WEI,
    )
    engine = Engine.from_state(state, seed=7)
    if owner_level > 1:
        assert engine.upgrade_skill(0, KECHANG) is True, "构造前提：克昌可升级到 2 级"
    return state, engine


def _run_slash_to_discard(engine: Engine, state: GameState, *, dodging: bool = False):
    """打到这张【杀】进弃牌堆且栈清空（目标可选择打【闪】）。"""
    players = _players(4)
    if dodging:
        players[1] = _DodgePlayer()
    _drive(
        engine,
        players,
        lambda e: _YD_SLASH in state.discard and not e.stack.frames,
    )
    return players


def _dodge_queries(engine: Engine) -> list:
    return [
        record.query
        for record in engine.records
        if record.kind == "query" and record.query.kind == "DODGE"
    ]


def test_kechang_level_one_lets_every_qun_character_ignore_distance() -> None:
    """Q17A：1 级「群势力角色使用【杀】无距离限制」——读 ``ctx.subject`` 的势力。

    座位 1 是**别的**群势力角色（不是克昌持有者）；座位 3 距它 2（默认攻击范围 1），
    没有豁免时这张【杀】的 (3,) 目标根本不在候选里（下一条正反对照）。
    """
    state = _four_seat_board(
        seat0_hand=(),
        seat1_hand=(_YD_SLASH_SECOND,),
        seat1_kingdom=Kingdom.QUN,
    )
    engine = Engine.from_state(state, seed=7)
    _drive(engine, _players(4), lambda e: _play_phase_of(e, 1))

    action = _slash_action(engine.pending, card=_YD_SLASH_SECOND, target=3)
    assert action is not None, "群势力的使用者对距离 2 的座位出【杀】应合法"
    assert _slash_action(engine.pending, card=_YD_SLASH_SECOND, target=0) is not None, (
        "距离 1 的目标照常可选"
    )


def test_kechang_level_one_does_not_affect_non_qun_characters() -> None:
    """Q17A 的反面：使用者不是群 ⇒ 距离 / 攻击范围照常查（豁免只认 ``ctx.subject``）。"""
    state = _four_seat_board(
        seat0_hand=(),
        seat1_hand=(_YD_SLASH_SECOND,),
        seat1_kingdom=Kingdom.WEI,
    )
    engine = Engine.from_state(state, seed=7)
    _drive(engine, _players(4), lambda e: _play_phase_of(e, 1))

    assert _slash_action(engine.pending, card=_YD_SLASH_SECOND, target=3) is None, (
        "非群势力 ⇒ 距离 2 不在攻击范围内"
    )


def test_kechang_level_two_makes_the_owners_slash_unresponsive() -> None:
    """2 级：你使用的【杀】不可被响应 ⇒ 目标连【闪】窗口都不出现、伤害照常落地。"""
    state, engine = _kechang_state(owner_level=2, target_hand=(_YD_DODGE,))
    _play_slash(engine, seat=0, card=_YD_SLASH, target=1)
    _run_slash_to_discard(engine, state)

    assert _dodge_queries(engine) == [], "被封 ⇒ 【闪】询问不出现"
    assert state.player(1).hp == 3, "不可响应 ⇒ 照常受伤"


def test_kechang_level_two_applies_to_virtual_slashes() -> None:
    """Q16A 的「虚拟 / 转化【杀】都算」：条件读 ``is_slash(behavior_for(card))``。"""
    engine = _effect_engine(identity=Identity.LORD)
    state = engine.state
    assert engine.upgrade_skill(0, KECHANG) is True

    frame = Frame(
        kind=FrameKind.USE,
        data={
            MATCH_OWNER_KEY: 0,
            "source": 0,
            "card": pure_virtual_card(state, "slash"),
        },
    )
    assert _kechang_unresponsive_condition(engine, frame) is True
    _kechang_unresponsive(engine, frame)
    assert has_tag(frame, Tag.UNRESPONSIVE), "全场档：本次使用不可被响应"


def test_kechang_level_two_does_not_retroactively_apply_to_the_slash_that_awakened() -> None:
    """Q16A：2 级只对**升级之后**的【杀】生效；触发觉醒的那张【杀】的【闪】窗口已经过去。

    构造：目标手里有【闪】但选择不打（``PassPlayer`` 在 DODGE 里放弃）⇒ 窗口**出现过**、
    伤害落地、觉醒把克昌升到 2 级。若实现把升级追溯回本次使用，那条 DODGE 询问就不会有。
    """
    engine, state, before = _run_awakening(target_hand=(_YD_DODGE,))

    assert len(_timings_since(engine, before, Timing.USE_AFTER_DESIGNATE_TARGET)) == 1
    assert len(
        [
            record
            for record in _records_since(engine, before)
            if record.kind == "query" and record.query.kind == "DODGE"
        ]
    ) == 1, "觉醒前的那张【杀】照常开【闪】窗口（不追溯）"
    assert awakening_skill_awakened(state, 0, YUNAN) is True
    assert skill_level(state, 0, KECHANG) == 2


def test_kechang_level_two_needs_the_upgrade() -> None:
    """1 级时**不**打不可响应标签：窗口照常出现、目标能闪掉。"""
    state, engine = _kechang_state(owner_level=1, target_hand=(_YD_DODGE,))
    _play_slash(engine, seat=0, card=_YD_SLASH, target=1)
    _run_slash_to_discard(engine, state, dodging=True)

    assert len(_dodge_queries(engine)) == 1, "1 级 ⇒ 【闪】窗口照常"
    assert state.player(1).hp == 4, "【闪】照常抵消"


def test_kechang_has_no_seat_badge() -> None:
    """Q18：克昌**不**声明座位标签（2 级只由详情的「N级」徽标显示）。"""
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import BADGE_PROVIDERS, visible_snapshot

    assert CATALOG[KECHANG].badge is None, "Q18：不声明 display 组件"
    assert KECHANG not in BADGE_PROVIDERS, "也不许有幽灵登记"

    engine = _effect_engine(identity=Identity.LORD)
    assert engine.upgrade_skill(0, KECHANG) is True
    snapshot = visible_snapshot(
        SimpleNamespace(engine=engine, human_seat=0, pack=CONTENT_PACK)
    )
    assert snapshot["players"][0]["hero_tags"] == [], "2 级也没有克昌的座位标签"


def test_the_hero_detail_shows_kechang_level_two() -> None:
    """05 的详情等级徽标：觉醒后克昌从「1级」变成「2级」（数据 / 定义 / 显示三处同源）。"""
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import seat_skill_display

    engine, state = _yunan_game(seat0_hand=(_YD_SLASH,), seat1_hp=1)
    session = SimpleNamespace(engine=engine, pending=None)
    before = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
    assert (before[KECHANG]["level"], before[KECHANG]["level_max"]) == (1, 2), (
        "可升级技能从 1 级起就带 level / level_max"
    )

    record_base = len(engine.records)
    _play_slash(engine, seat=0, card=_YD_SLASH, target=1)
    _drive_to_timing(engine, record_base, Timing.NEAR_DEATH_AFTER)

    after = {entry["skill_id"]: entry for entry in seat_skill_display(session, 0)}
    assert (after[KECHANG]["level"], after[KECHANG]["level_max"]) == (2, 2)
    assert state.player(0).kingdom is Kingdom.QUN


# ---------------------------------------------------------------------------
# 窗口 1 复核（用户验收第一窗的报障：「迂难无法发动」/ 任何我造成的伤害）
#
# 用户口径：主公技只决定**开局从武将牌上派不派**，后续效果获得的主公技任何身份都能正常
# 获得 / 使用；且不只【杀】的伤害——**任何我造成的伤害**使其进入濒死都要能发动。
# 这里补四条（觉醒条件本身一字不改：Q12B 的 ``damage_source == 你`` ∧ Q13A 的本轮死亡位）：
# 1 / 2 公告（真觉醒恰一条；本轮无死亡 ⇒ 一条都没有）；
# 3 非主公身份的真身份局整条链（获得 GRANTED 克昌 1 级 + 详情徽标 + 距离豁免当场生效）；
# 4 非【杀】伤害（无牌的 ``DAMAGE`` 帧）同样触发。
# ---------------------------------------------------------------------------


def _yunan_activations(engine: Engine) -> list:
    """发动缓冲里属于【迂难】的公告条目（公告不进记录流，只在这里看得到）。"""
    return [event for event in engine.skill_activations if event.skill_id == YUNAN]


def _push_damage(
    engine: Engine, *, source: int, target: int, amount: int = 1
) -> None:
    """压一条**无牌**的 ``DAMAGE`` 子帧（与挟志段的 ``_xz_damage`` 同形，来源可给）。

    ``card=None``：这次伤害既不是【杀】、也不是任何牌——直接伤害原语，正合窗口 1 的
    「不只【杀】的伤害」。
    """
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": int(source),
            "targets": (int(target),),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": int(target),
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": int(amount),
        },
        timing=Timing.DAMAGE_DEAL,
    )


def test_yunan_announces_the_awakening_once() -> None:
    """觉醒真的提交时**恰一条**公告（座位 = 持有者、无目标、墨字亮）；帧外缓冲。"""
    engine, state, _before = _run_awakening()

    assert [(event.seat, event.targets, event.ink) for event in _yunan_activations(engine)] == [
        (0, (), True)
    ], "一次觉醒 ⇒ 一条墨字 + 语音；不是每个效果段各一条"
    assert awakening_skill_awakened(state, 0, YUNAN) is True


def test_yunan_stays_silent_when_the_round_has_no_death_yet() -> None:
    """条件不满足（本轮**还没有**角色死亡）⇒ 濒死照常发生，但觉醒与公告都没有。

    这正是三份窗口 1 录像里的形态：座位 0 的伤害把别人打进濒死，但那一轮此前无人死亡。
    """
    engine, state = _yunan_game(prior_death=False, seat0_hand=(_YD_SLASH,), seat1_hp=1)
    before = len(engine.records)
    _play_slash(engine, seat=0, card=_YD_SLASH, target=1)
    _drive_to_timing(engine, before, Timing.NEAR_DEATH_AFTER)

    assert _timings_since(engine, before, Timing.NEAR_DEATH_ENTER), "构造前提：真的进了濒死"
    assert state.player(0).hp == 4, "构造前提：伤害来自座位 0、没有反噬"
    assert _yunan_round_death(state, 0) is False, "本轮还没有角色死亡"
    assert awakening_skill_awakened(state, 0, YUNAN) is False
    assert _yunan_activations(engine) == [], "条件不满足 ⇒ 墨字 / 语音一条都不发"


def test_yunan_awakens_for_a_non_lord_and_grants_a_usable_kechang() -> None:
    """窗口 1 用户报障的回归：**非主公**的势钟会照常觉醒 / 获得克昌。

    「主公技」只决定开局武将牌上有没有：主公坐在座位 1，座位 0 是忠臣 ⇒ 座位 0 的武将牌
    上**没有**克昌实例，整条链是真的（真 ``declare_death`` 簿记 + 真【杀】+ 真濒死）。
    觉醒后是 ``GRANTED`` 实例、1 级（**不是**升级），且 1 级「群势力角色使用【杀】无距离
    限制」当场生效：距离 2 的座位 2 进 / 出 ``check_targets`` 的目标池。
    """
    engine, state = _yunan_game(
        seat0_identity=Identity.LOYALIST,
        seat1_identity=Identity.LORD,
        prior_death_seat=3,
        seat0_hand=(_YD_SLASH,),
        seat1_hp=1,
        seat2_equip=(_YD_HORSE_DEFENSE,),
    )
    assert state.player(0).identity is Identity.LOYALIST
    assert state.player(1).identity is Identity.LORD, "构造前提：主公不在座位 0"
    assert state.player(3).alive is False, "构造前提：本轮已有死亡（座位 3）"

    def kechang_instances() -> list:
        return [
            instance
            for instance in resolve_instances(state)
            if instance.owner == 0 and instance.skill_id == KECHANG
        ]

    assert kechang_instances() == [], "构造前提：非主公的武将牌上没有克昌"
    slash = state.card(_YD_SLASH)
    assert 2 not in check_targets(state, 0, slash), (
        "构造前提：座位 2 有 +1 坐骑 ⇒ 距离 2、默认攻击范围 1，此刻不可选"
    )

    before = len(engine.records)
    _play_slash(engine, seat=0, card=_YD_SLASH, target=1)
    _drive_to_timing(engine, before, Timing.NEAR_DEATH_AFTER)

    assert state.player(1).hp <= 0, "构造前提：座位 0 的【杀】真的把座位 1 打进濒死"
    assert awakening_skill_awakened(state, 0, YUNAN) is True, "身份不拦觉醒"
    assert state.player(0).kingdom is Kingdom.QUN
    assert state.player(0).granted_skills == [KECHANG], "非主公走获得（不是升级）"
    granted = kechang_instances()
    assert len(granted) == 1
    assert granted[0].source.kind is SkillSourceKind.GRANTED
    assert skill_level(state, 0, KECHANG) == 1, "刚获得 = 1 级（没有可升级的旧实例）"
    assert 2 in check_targets(state, 0, slash), (
        "克昌 1 级：觉醒后的群势力使用者对距离 2 的座位出【杀】合法"
    )

    import sys
    from pathlib import Path
    from types import SimpleNamespace

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import seat_skill_display

    rows = {
        entry["skill_id"]: entry
        for entry in seat_skill_display(
            SimpleNamespace(engine=engine, pending=None), 0
        )
    }
    assert (rows[KECHANG]["level"], rows[KECHANG]["level_max"]) == (1, 2), (
        "非主公的详情也显示「克昌 1级」（上限 2 级）"
    )


def test_yunan_awakens_on_a_non_slash_damage_you_caused() -> None:
    """用户口径「任何我造成的伤害」：``DAMAGE`` 帧的 ``card=None``（不是【杀】、不是牌）。

    觉醒条件只读 ``damage_source``（Q12B），本票**不**改它——本条只是把「不只【杀】」
    钉死：本轮已有死亡 + 座位 0 的无牌伤害造成濒死 ⇒ 照样觉醒。
    """
    engine, state = _yunan_game(seat0_hand=(), seat1_hp=1)
    assert _yunan_round_death(state, 0) is True, "构造前提：本轮已有死亡（座位 2）"
    before = len(engine.records)
    _push_damage(engine, source=0, target=1)
    _drive_to_timing(engine, before, Timing.NEAR_DEATH_AFTER)

    assert _timings_since(engine, before, Timing.NEAR_DEATH_ENTER), "伤害造成了一次真濒死"
    assert state.player(1).hp <= 0
    assert awakening_skill_awakened(state, 0, YUNAN) is True, "不是【杀】的伤害也算"
    assert state.player(0).kingdom is Kingdom.QUN
    assert len(_yunan_activations(engine)) == 1, "觉醒的墨字 / 语音照常"


# ---------------------------------------------------------------------------
# 票 10：【挟志】的实现（Q7–Q11；票面 §6 的 13 条）
#
# 本段引入的驱动 / 垫片：
#
# - ``_xz_setup``：2 人局，座位 0 = 势钟会（体力 / 蓄力点 / 护甲可给），座位 1 空位。
#   先跑 ``GAME_START``（它把蓄力点播种成 4），**再**把点数覆盖成测试值——顺序反了会被
#   开局播种盖掉（与 09 的 ``_prepare`` 同一条理由）。
# - 四类事件都用**真引擎帧**（``DAMAGE`` / ``LIFE_DECREASE`` / ``RECOVER`` /
#   ``reduce_hp_max`` 的 ``MAXLIFE``），不手写体力、不直调钩子。
# - ``_xz_run``：把预压的事件帧跑空；``_started`` 已是真，故不会重跑开局、也不推进回合环。
# - 座位标签走**真投影**（``visible_snapshot`` 的 ``players[].hero_tags``）。
# ---------------------------------------------------------------------------

from sgs.effects import check_count, hand_limit  # noqa: E402


def _xz_setup(
    *, hp: int = 4, points: int = 0, armor: int = 0
) -> tuple[Engine, GameState]:
    """座位 0 = 势钟会的人为局面；开局派发跑完后把蓄力点 / 护甲覆盖成给定值。"""
    state = _board(hp=hp, points=0)
    engine = Engine.from_state(state, seed=7)
    engine._step()  # GAME_START（蓄力点在这里播种成 4）
    assert engine.pending is None, "势钟会的开局不该发问"
    state.player(0).charge_points = int(points)
    state.player(0).armor = int(armor)
    return engine, state


def _xz_run(engine: Engine, *, seats: int = 2, stop=None, limit: int = 400) -> None:
    """把预压的事件帧跑空（默认停点 = 结算栈空且没有待答询问）。"""
    if stop is None:
        stop = lambda e: not e.stack.frames and e.pending is None  # noqa: E731
    _drive(engine, _players(seats), stop, limit=limit)


def _xz_damage(engine: Engine, *, amount: int = 1, target: int = 0) -> None:
    """压一条与引擎在【杀】命中时同形的 ``DAMAGE`` 子帧（来源 = 座位 1）。"""
    engine.push_frame(
        FrameKind.DAMAGE,
        {
            "source": 1,
            "targets": (target,),
            "card": None,
            "use_timing": Timing.PHASE_PLAY_IDLE,
            "target": target,
            "channel": None,
            "nature": "NORMAL",
            "chain": False,
            "amount": int(amount),
        },
        timing=Timing.DAMAGE_DEAL,
    )


def _xz_life_loss(engine: Engine, *, amount: int = 1, target: int = 0) -> None:
    """压一条**无来源**的 ``LIFE_DECREASE`` 帧（失去体力 ≠ 受到伤害）。"""
    engine.push_frame(
        FrameKind.LIFE_DECREASE,
        {"target": target, "source": None, "amount": int(amount)},
        timing=Timing.LIFE_DECREASE_BEFORE,
    )


def _xz_recover(engine: Engine, *, amount: int = 1, target: int = 0) -> None:
    """压一条 ``RECOVER`` 帧（``targets`` 才是回复者，照 RECOVER 帧的载荷）。"""
    engine.push_frame(
        FrameKind.RECOVER,
        {"targets": (target,), "amount": int(amount), "source": None, "card": None},
        timing=Timing.RECOVER_VALUE,
    )


def _xz_reduce_max(engine: Engine, *, amount: int = 1, seat: int = 0) -> None:
    """走唯一减上限入口（票 06：压 ``MAXLIFE`` 帧并返回 ``"stay"``）。"""
    carrier = Frame(kind=FrameKind.SKILL, frame_id=0)
    assert engine.reduce_hp_max(carrier, seat, int(amount)) == "stay"


def _xz_timings(engine: Engine, timing: Timing) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "timing" and record.timing is timing
    ]


def _xz_deltas(engine: Engine, delta_type: str) -> list:
    return [
        record
        for record in engine.records
        if record.kind == "delta" and record.delta_type == delta_type
    ]


def test_xiezhi_gains_charge_equal_to_damage_taken() -> None:
    """Q7 / Q8：一次 2 点伤害 = 一次体力变化 ⇒ 获得 2 点蓄力点。"""
    engine, state = _xz_setup(hp=4, points=0)

    _xz_damage(engine, amount=2)
    _xz_run(engine)

    assert state.player(0).hp == 2, "前置：伤害真的落地"
    assert state.player(0).charge_points == 2, "X = 本次变化的体力值"
    assert [(d.before, d.after) for d in _xz_deltas(engine, "charge_point")] == [(0, 2)]


def test_xiezhi_gains_charge_on_life_loss() -> None:
    """Q7：**失去体力**也是体力值变化（无来源，规则 §4.15）⇒ 同样获得蓄力点。"""
    engine, state = _xz_setup(hp=4, points=1)

    _xz_life_loss(engine, amount=1)
    _xz_run(engine)

    assert state.player(0).hp == 3
    assert state.player(0).charge_points == 2


def test_xiezhi_gains_charge_on_recovery() -> None:
    """Q11：回复体力也是变化（牌面不分方向）⇒ 回复 2 点获得 2 点蓄力点。"""
    engine, state = _xz_setup(hp=2, points=0)

    _xz_recover(engine, amount=2)
    _xz_run(engine)

    assert state.player(0).hp == 4, "前置：回复 2 点（被上限夹到 4）"
    assert state.player(0).charge_points == 2


def test_xiezhi_does_not_trigger_when_armor_absorbs_all_damage() -> None:
    """Q11：护甲全吸收 ⇒ HP 没变（``LIFE_DECREASE_HP_LOSS_KEY == 0``）⇒ 不触发。

    伤害帧的 ``amount`` 仍是全额 2，读它会把"护甲挡下的一次"误当成体力变化。
    """
    engine, state = _xz_setup(hp=4, points=1, armor=2)

    _xz_damage(engine, amount=2)
    _xz_run(engine)

    assert (state.player(0).hp, state.player(0).armor) == (4, 0), "前置：护甲全吸收"
    assert state.player(0).charge_points == 1, "体力没变 ⇒ 一点蓄力点都不加"
    assert _xz_deltas(engine, "charge_point") == []

    state.player(0).armor = 0
    _xz_damage(engine, amount=1)
    _xz_run(engine)
    assert state.player(0).hp == 3
    assert state.player(0).charge_points == 2, "对照：这一次体力真的掉了 ⇒ 加 1 点"


def test_xiezhi_triggers_on_max_hp_reduction_clamp() -> None:
    """Q7：上限减少导致的**体力值夹取**也算变化（票 06 的 ``MAXLIFE_DECREASE_AFTER``）。

    4 / 4 减 1 点上限 ⇒ 体力被夹到 3（实际掉 1 点）⇒ 获得 1 点蓄力点。
    """
    engine, state = _xz_setup(hp=4, points=0)

    _xz_reduce_max(engine, amount=1)
    _xz_run(engine)

    assert (state.player(0).hp, state.player(0).hp_max) == (3, 3), "前置：夹取发生"
    assert state.player(0).charge_points == 1, "读 MAXLIFE_HP_LOSS_KEY（不是上限幅度）"


def test_xiezhi_does_not_trigger_when_max_hp_drops_without_hp_change() -> None:
    """Q11 的反面：上限掉了但体力没被夹 ⇒ 体力值没变 ⇒ 不触发。"""
    engine, state = _xz_setup(hp=2, points=1)

    for _ in range(2):  # 4 → 3 → 2：体力 2 一直没被夹
        _xz_reduce_max(engine, amount=1)
        _xz_run(engine)
    assert (state.player(0).hp, state.player(0).hp_max) == (2, 2), "前置：体力没动"
    assert state.player(0).charge_points == 1
    assert _xz_deltas(engine, "charge_point") == []

    _xz_reduce_max(engine, amount=1)  # 2 → 1：这一次体力被夹到 1
    _xz_run(engine)
    assert (state.player(0).hp, state.player(0).hp_max) == (1, 1)
    assert state.player(0).charge_points == 2, "对照：夹取真的发生时照常加"


def test_xiezhi_triggers_once_per_event_not_per_point() -> None:
    """Q8：一次 2 点伤害 = **一次**变化 ⇒ 只发一条 2 点加式，不是两条 1 点。"""
    engine, state = _xz_setup(hp=4, points=0)

    _xz_damage(engine, amount=2)
    _xz_run(engine)

    assert state.player(0).charge_points == 2
    assert [(d.before, d.after) for d in _xz_deltas(engine, "charge_point")] == [(0, 2)], (
        "逐点触发会给出 (0,1) / (1,2) 两条"
    )


def test_xiezhi_overflow_is_total_overflow_and_adds_one_each() -> None:
    """Q9：总量溢出（``当前 + X > 上限``）⇒ 手牌上限与出杀次数**各 +1**，不按点数叠加。

    两半都钉：① 满池（4/4）受伤 ⇒ 获得 0 点，但仍算"会因此获得超额" ⇒ 各 +1；
    ② 3/4 池受 2 点 ⇒ 溢出 1 点，也只 +1（不是 +2）。
    """
    # ① 满池：0 点获得、照常 +1 各一次。
    engine, state = _xz_setup(hp=4, points=4)
    _xz_damage(engine, amount=1)
    _xz_run(engine)
    assert state.player(0).charge_points == 4, "满池零变化"
    assert state.player(0).permanent_hand_limit_bonus == 1
    assert state.player(0).xiezhi_slash_bonus == 1
    assert _xz_deltas(engine, "charge_point") == [], "零变化不发 delta"

    # ② 3/4 池受 2 点：总量溢出 1 ⇒ 仍然只 +1。
    engine, state = _xz_setup(hp=4, points=3)
    _xz_damage(engine, amount=2)
    _xz_run(engine)
    assert state.player(0).charge_points == 4
    assert state.player(0).permanent_hand_limit_bonus == 1, "不按溢出点数叠加"
    assert state.player(0).xiezhi_slash_bonus == 1, "不按溢出点数叠加"
    assert [(d.before, d.after) for d in _xz_deltas(engine, "charge_point")] == [(3, 4)]


def test_xiezhi_permanent_hand_limit_uses_the_existing_field() -> None:
    """Q10A：手牌上限走既有 ``permanent_hand_limit_bonus``（读取方 = ``effects.hand_limit``）。

    标签也只由既有的通用派生量画一次（「手牌上限永久+1」），**不**再画第二个手牌上限标签。
    """
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs_web.projection import visible_snapshot

    engine, state = _xz_setup(hp=4, points=3)
    _xz_damage(engine, amount=2)
    _xz_run(engine)

    assert state.player(0).permanent_hand_limit_bonus == 1, "既有字段（不是新字段）"
    assert hand_limit(state, state.player(0)) == 3, "体力 2 + 永久 1"

    session = SimpleNamespace(engine=engine, human_seat=0, pack=CONTENT_PACK)
    labels = [tag["label"] for tag in visible_snapshot(session)["players"][0]["hero_tags"]]
    assert labels == ["手牌上限永久+1", "挟志：出杀次数 +1"], (
        "手牌上限只由通用派生量画一次；挟志的标签只说出杀次数"
    )


def test_xiezhi_slash_bonus_raises_the_per_turn_slash_limit() -> None:
    """Q10A：``COUNT_LIMIT`` 修饰器读出座位的 ``xiezhi_slash_bonus``（只对【杀】）。"""
    _engine, state = _xz_setup(hp=4)
    slash = state.card(_YD_SLASH)
    state.player(0).card_use_counts["slash"] = 1

    assert check_count(state, 0, slash) is True, "前置：额定 1 次已用完"

    state.player(0).xiezhi_slash_bonus = 1
    assert check_count(state, 0, slash) is False, "永久 +1 ⇒ 本阶段还能再出 1 张"

    state.player(0).xiezhi_slash_bonus = 2
    assert check_count(state, 0, slash) is False, "加成是加式（+N）"

    state.player(0).xiezhi_slash_bonus = 0
    assert check_count(state, 0, slash) is True, "0 加成原样放过"


def test_xiezhi_permanent_field_survives_losing_the_skill() -> None:
    """Q10A：字段永久（失去技能不清）；**效果随技能**——读取方挂在挟志上，失去后不再生效。

    两半刻意不对称：出杀次数加成由本技能的 ``COUNT_LIMIT`` 读出 ⇒ 失去挟志后字段还在、
    但不再加；手牌上限字段是**直接读点**（``effects.hand_limit`` 不看技能）⇒ 继续生效。
    """
    from sgs.skills import CATALOG
    from sgs.skills.hero_bingshi_shi import XIEZHI

    engine, state = _xz_setup(hp=4, points=3)
    _xz_damage(engine, amount=2)
    _xz_run(engine)

    slash = state.card(_YD_SLASH)
    state.player(0).card_use_counts["slash"] = 1
    assert state.player(0).xiezhi_slash_bonus == 1
    assert check_count(state, 0, slash) is False, "失去之前：加成生效"
    assert hand_limit(state, state.player(0)) == 3

    assert XIEZHI in CATALOG
    assert engine.lose_skill(0, XIEZHI) is True
    _xz_run(engine)

    assert state.player(0).xiezhi_slash_bonus == 1, "字段不清（永久）"
    assert state.player(0).permanent_hand_limit_bonus == 1
    assert check_count(state, 0, slash) is True, "效果随技能：读取方没了 ⇒ 出杀加成不再生效"
    assert hand_limit(state, state.player(0)) == 3, "手牌上限是直接读点 ⇒ 继续生效"


def test_xiezhi_dying_owner_still_gains_before_near_death() -> None:
    """Q11：濒死前那次扣减照常触发（``LIFE_DECREASE_AFTER`` 在压濒死帧之前）。"""
    engine, state = _xz_setup(hp=1, points=0)

    _xz_damage(engine, amount=1)
    _xz_run(engine, stop=lambda e: bool(_xz_timings(e, Timing.NEAR_DEATH_ENTER)))

    assert state.player(0).hp == 0
    assert state.player(0).charge_points == 1, "掉到 0 的那一次变化也加"
    after = _xz_timings(engine, Timing.LIFE_DECREASE_AFTER)
    near = _xz_timings(engine, Timing.NEAR_DEATH_ENTER)
    assert after and near and after[0].seq < near[0].seq, "先结算体力变化、再进濒死"


def test_xiezhi_badge_shows_the_permanent_slash_bonus() -> None:
    """Q18 / 票面 §4：「挟志：出杀次数 +N」，公开、画在自己座位、N = 0 不画。"""
    import sys
    from pathlib import Path
    from types import SimpleNamespace

    root = Path(__file__).resolve().parent.parent
    for entry in (root / "tools", root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))
    from sgs.skills import CATALOG, BadgeKind
    from sgs.skills.hero_bingshi_shi import XIEZHI
    from sgs_web.projection import BADGE_PROVIDERS, BadgeScope, visible_snapshot

    assert CATALOG[XIEZHI].badge is BadgeKind.WINDOW, "声明面：座位常驻标签"
    assert BADGE_PROVIDERS[XIEZHI][0][0] is BadgeScope.SELF, "画在持有者自己的座位上"

    engine, state = _xz_setup(hp=4, points=0)
    owner = SimpleNamespace(engine=engine, human_seat=0, pack=CONTENT_PACK)
    observer = SimpleNamespace(engine=engine, human_seat=1, pack=CONTENT_PACK)

    assert visible_snapshot(owner)["players"][0]["hero_tags"] == [], "N=0 不画"

    state.player(0).xiezhi_slash_bonus = 2
    expected = [{"tag": "xiezhi", "label": "挟志：出杀次数 +2"}]
    assert visible_snapshot(owner)["players"][0]["hero_tags"] == expected
    assert visible_snapshot(owner)["players"][1]["hero_tags"] == [], "SELF 档只画持有者座位"
    assert visible_snapshot(observer)["players"][0]["hero_tags"] == expected, (
        "公开：别的座位也看得见"
    )


# ---------------------------------------------------------------------------
# 票 10 窗口 2：挟志**生效时**补墨字 + 语音（用户验收原文「挟志生效时补上语音」，
# 窗口 2 修正为墨字 + 语音两者）：
#
# - 判据面 = ``Engine.skill_activations``（帧外只增缓冲：不进记录流、不消耗随机数 ⇒ 金录像
#   逐字节不变）；条目 = 一条 ``XIEZHI``、``seat`` = 持有者、``ink is True``、``targets == ()``。
# - **一次真实体力变化一条**：三条钩子共用 ``_xiezhi_gain``，公告点就在那里（见实现）；
#   伤害 / 失去体力 / 回复 / 上限夹取四类都算。
# - **零变化不公告**：护甲全吸收（HP 没动）、满体力回复 0 点、上限掉了但没夹、没有蓄力点池
#   （没有蓄力技 ⇒ ``charge_pool`` 为 ``None``）——这些连钩子都不跑，公告自然一条都没有。
# - 对照组 = **失去挟志**的同一次伤害：记录流（不含 delta）逐项相同 ⇒ 公告与蓄力点都不改
#   记录流形态（金录像的机械前提）。
# ---------------------------------------------------------------------------


def _xz_announcements(engine: Engine) -> list:
    """发动缓冲里属于【挟志】的公告条目（公告不进记录流，只在这里看得到）。"""
    return [event for event in engine.skill_activations if event.skill_id == XIEZHI]


def _xz_record_shape(engine: Engine, since: int = 0) -> list[tuple]:
    """记录流的**形态**（种类 / 时机 / 主体），**不含 delta**。

    公告是帧外缓冲、蓄力点加式只多一条 ``ChargePointDelta``；两者都不许改其余记录形态。
    """
    return [
        (record.kind, getattr(record, "timing", None), getattr(record, "actor", None))
        for record in engine.records[since:]
        if record.kind != "delta"
    ]


def test_xiezhi_announces_once_for_each_real_hp_change() -> None:
    """伤害 / 失去体力**真的掉了体力** ⇒ 每次变化恰一条墨字 + 语音（座位 = 持有者）。

    目标取空：挟志只作用在持有者自己身上（不给别人指定任何目标），与【迂难】觉醒同一姿态；
    前端 ``drawTargetLines`` 反正会跳过自己，写 ``(owner,)`` 只会多一条画不出来的"目标"。
    同时钉住公告与蓄力点都不改记录流形态（对照组 = 失去挟志的同一次伤害）。
    """
    engine, state = _xz_setup(hp=4, points=0)
    before = len(engine.records)

    _xz_damage(engine, amount=2)
    _xz_run(engine)

    assert state.player(0).hp == 2, "前置：一次 2 点伤害真的落地"
    events = _xz_announcements(engine)
    assert [(event.seat, event.targets, event.ink) for event in events] == [(0, (), True)], (
        "一次体力变化 ⇒ 一条公告（墨字 + 语音），不是每点一条"
    )
    assert [(d.before, d.after) for d in _xz_deltas(engine, "charge_point")] == [(0, 2)], (
        "蓄力点加式照旧（公告不挤占 delta）"
    )
    announced_shape = _xz_record_shape(engine, before)

    _xz_life_loss(engine, amount=1)
    _xz_run(engine)

    assert state.player(0).hp == 1, "前置：失去体力也真的掉了体力"
    assert [(event.seat, event.targets, event.ink) for event in _xz_announcements(engine)] == [
        (0, (), True),
        (0, (), True),
    ], "第二次变化再来一条（不是每次发动只公告一次）"
    assert [(d.before, d.after) for d in _xz_deltas(engine, "charge_point")] == [
        (0, 2),
        (2, 3),
    ]

    control_engine, _control_state = _xz_setup(hp=4, points=0)
    assert control_engine.lose_skill(0, XIEZHI) is True
    _xz_run(control_engine)
    control_before = len(control_engine.records)
    _xz_damage(control_engine, amount=2)
    _xz_run(control_engine)
    assert _xz_announcements(control_engine) == [], "失去挟志 ⇒ 一条公告都没有"
    assert _xz_record_shape(control_engine, control_before) == announced_shape, (
        "公告与蓄力点都不改记录流形态（金录像的机械前提）"
    )


def test_xiezhi_announces_recovery_and_max_hp_clamp() -> None:
    """回复体力 / 上限减少的夹取也是"体力值变化" ⇒ 各公告一次（Q7 / Q11）。"""
    engine, state = _xz_setup(hp=2, points=0)

    _xz_recover(engine, amount=2)
    _xz_run(engine)

    assert state.player(0).hp == 4, "前置：回复 2 点（被上限夹到 4）"
    assert [(event.seat, event.targets, event.ink) for event in _xz_announcements(engine)] == [
        (0, (), True)
    ], "回复体力也公告一次"

    clamp_engine, clamp_state = _xz_setup(hp=4, points=0)

    _xz_reduce_max(clamp_engine, amount=1)
    _xz_run(clamp_engine)

    assert (clamp_state.player(0).hp, clamp_state.player(0).hp_max) == (3, 3), (
        "前置：上限减少真的夹掉了 1 点体力"
    )
    assert [
        (event.seat, event.targets, event.ink)
        for event in _xz_announcements(clamp_engine)
    ] == [(0, (), True)], "上限夹取也公告一次"


def test_xiezhi_stays_silent_when_hp_does_not_change() -> None:
    """零变化不公告：护甲全吸收 / 满体力回复 / 上限掉了但没夹（Q11 的三条反面）。"""
    armor_engine, armor_state = _xz_setup(hp=4, points=1, armor=2)

    _xz_damage(armor_engine, amount=2)
    _xz_run(armor_engine)

    assert (armor_state.player(0).hp, armor_state.player(0).armor) == (4, 0), (
        "前置：护甲全吸收、HP 没动"
    )
    assert _xz_announcements(armor_engine) == [], "HP 没变 ⇒ 一条公告都没有"

    full_engine, full_state = _xz_setup(hp=4, points=0)

    _xz_recover(full_engine, amount=1)
    _xz_run(full_engine)

    assert full_state.player(0).hp == 4, "前置：满体力，回复 0 点"
    assert _xz_announcements(full_engine) == [], "回复 0 点 ⇒ 一条公告都没有"

    clamp_engine, clamp_state = _xz_setup(hp=2, points=1)

    for _ in range(2):  # 4 → 3 → 2：体力 2 一直没被夹
        _xz_reduce_max(clamp_engine, amount=1)
        _xz_run(clamp_engine)
    assert (clamp_state.player(0).hp, clamp_state.player(0).hp_max) == (2, 2), (
        "前置：上限掉了、体力没动"
    )
    assert _xz_announcements(clamp_engine) == [], "没夹到体力 ⇒ 一条公告都没有"


def test_xiezhi_stays_silent_without_a_charge_pool() -> None:
    """没有蓄力点池（失去唯一蓄力技【肆恣】）⇒ 获得 0 点，也没有公告（票面 §2）。"""
    engine, state = _xz_setup(hp=4, points=0)
    assert engine.lose_skill(0, SIZI) is True
    _xz_run(engine)
    assert engine.charge_pool(0) is None, "前置：没有蓄力技 ⇒ 池不存在"

    _xz_damage(engine, amount=1)
    _xz_run(engine)

    assert state.player(0).hp == 3, "前置：体力真的掉了"
    assert state.player(0).charge_points == 0, "没有池 ⇒ 获得 0 点"
    assert _xz_announcements(engine) == [], "没有蓄力点可获得 ⇒ 一条公告都没有"

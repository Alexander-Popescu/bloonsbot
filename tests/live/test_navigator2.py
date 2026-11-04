"""Navigator2 on REAL ui tree records only (owner, 2026-11-04: behaviour tests run on real tree records; a synthetic
fixture is never the evidence for a behaviour). The records are ``tests/live/fixtures/ui/real_*.json``: the walker's
own bytes (``ui_tree.record_json``), read from the game (bench_ui_0's ``/btdb_ui`` segment; observe runs).

What the real main menu of bench_ui_0 shows: the walker emitted no button / sprite / text record at all (every
drawable child rejected), so every goal there must stop with a dump and NO input; the hook
``REAL_MENUS_WITH_BUTTONS`` (``real_main_menu_buttons*.json``, from the fixed walker) turns into the "picks Play"
case once such a record exists. The pure parts (classification of logged stacks, tower names, the spec's schema, the
repeat rule, the refusals) are unit tests."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from bloonsim.live import navigator2 as N
from bloonsim.live import screens as S
from bloonsim.live import ui_tree as U

ROOT = Path(__file__).resolve().parents[2]
if not (ROOT / "game_data" / "live_sessions").is_dir() and (ROOT.parents[1] / "game_data" / "live_sessions").is_dir():
    ROOT = ROOT.parents[1]  # a worktree under wt/: the session logs are git-ignored, read the main checkout's
FIX = Path(__file__).parent / "fixtures" / "ui"
REAL_MENU = FIX / "real_main_menu.json"
#: HOOK: real main-menu records from the fixed walker (buttons, sprites, texts present): the "picks Play" cases
REAL_MENUS_WITH_BUTTONS = sorted(FIX.glob("real_main_menu_buttons*.json"))
#: HOOK: real quit-confirmation records (CConfirmationScreen over the main menu): the "answers NO" cases
REAL_QUIT_CONFIRMS = sorted(FIX.glob("real_quit_confirm*.json"))
LOADOUT = ["BananaFarm", "Bloonchipper", "MonkeyAce"]


# ======================================================================================================================
# helpers: a clock, an input that records, a duck for classification of logged stacks
# ======================================================================================================================
class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += max(0.0, float(s))


class Input:
    """Records every input; a key press is a test failure (no blind input anywhere)."""

    def __init__(self) -> None:
        self.clicks: list[tuple[float, float]] = []
        self.moves: list[tuple[float, float]] = []

    def click(self, x: float, y: float) -> None:
        self.clicks.append((x, y))

    def move(self, x: float, y: float) -> None:
        self.moves.append((x, y))

    def key(self, name: str) -> None:
        raise AssertionError(f"a key press ({name}): blind input")


def real_nav(*paths: Path, cfg: N.NavConfig | None = None, **kw: Any):
    clock = Clock()
    tree = U.RecordTree.load(*paths)
    inp = Input()
    nav = N.Navigator2(tree, inp, clock=clock, sleep=clock.sleep, config=cfg or N.NavConfig(tree_wait_s=2.0), **kw)
    return nav, tree, inp, clock


@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float


@dataclass
class W:
    path: tuple
    cls: str
    name: str
    text: str
    rect: Rect
    visible: bool = True
    enabled: bool = True
    depth: int = 2
    extra: dict = field(default_factory=dict)


class Snap:
    """A stack as the session logs logged it (classification only: no widget behaviour)."""

    def __init__(self, widgets: list[W], top: str, popups: list[W]) -> None:
        self.tick = 1
        self.widgets = widgets
        self._top = top
        self._popups = popups

    def top_screen(self) -> str:
        return self._top

    def popups(self) -> list[W]:
        return list(self._popups)


def snap_of(stack: list[str], popups: list[str] = ()) -> Snap:
    ws = [W(("root", c), c, c, "", Rect(0, 0, 1089, 770), depth=1) for c in stack]
    pw = [W(("popup", c), c, c, "", Rect(100, 100, 500, 400), depth=1) for c in popups]
    return Snap(ws + pw, stack[0] if stack else "", pw)


# ======================================================================================================================
# the real main menu of bench_ui_0
# ======================================================================================================================
def test_the_real_main_menu_record_is_the_walkers_tree():
    d = json.loads(REAL_MENU.read_text(encoding="utf-8"))
    assert d["real"] is True and d["format"] == U.RECORD_FORMAT and d["session"].endswith("bench_ui_0")
    s = U.load_record(REAL_MENU)
    assert (s.tick, s.top, s.screens) == (6585, "CMainMenuScreen",
                                          ("CMainMenuScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"))
    assert len(s.widgets) == 28 and s.geometry is None  # "ui geometry unavailable: NSGLView ivar types differ"
    assert {w.cls for w in s.widgets if w.kind == "widget"} == {"CBasePositionableObject"}
    assert not [w for w in s.widgets if S.button_like(w)]  # the walker rejected every button / sprite / text child
    assert all(not w.name and not w.text and "sprite" not in w.extra for w in s.widgets if w.kind == "widget")
    # the five zero-size anchors of the main menu's big buttons (QuickPlay ... alternate left / right compounds)
    anchors = sorted((w.rect.x, w.rect.y) for w in s.widgets if (w.rect.x, w.rect.y) in
                     {(233.0, 187.0), (279.0, 222.0), (233.0, 258.0), (279.0, 293.0), (233.0, 328.0)})
    assert len(anchors) == 5
    assert U.record_json(s, session=d["session"])["raw"] == d["raw"]  # the raw bytes round-trip exactly


@pytest.mark.parametrize("goal", ["enter_practice", "enter_arena", "reach_room_select", "reach_training"])
def test_every_goal_on_the_real_main_menu_stops_with_a_dump_and_no_input(goal):
    """The real tree has no button: the exit is looked for again for exit_wait_s (the tree may lag), the buttons
    (none) are logged, NavigationStuck; never Escape, never a click (the bench_ui_0 loop: Escape -> the quit
    prompt -> Escape, every 4 s for a minute)."""
    nav, tree, inp, clock = real_nav(REAL_MENU)
    call = {"enter_practice": nav.enter_practice, "enter_arena": lambda: nav.enter_arena("Yellow Stadium"),
            "reach_room_select": lambda: nav.reach("room_select"),
            "reach_training": lambda: nav.reach("training")}[goal]
    with pytest.raises(N.NavigationStuck) as e:
        call()
    assert inp.clicks == [] and inp.moves == []
    stuck = [r for r in nav.rows if r["kind"] == "nav_stuck"]
    assert len(stuck) == 1 and stuck[0]["buttons"] == [] and len(stuck[0]["snapshot"]) == 28
    assert "no button-like widget in the tree" in e.value.why and e.value.role == "menu"
    rank = [r for r in nav.rows if r["kind"] == "nav_rank"]
    assert rank and rank[0]["meaning"] == "play" and rank[0]["buttons"] == 0 and rank[0]["picked"] is None
    assert nav.cfg.exit_wait_s <= clock.now <= nav.cfg.exit_wait_s + 1.0  # read again ~3 s, then stuck: not 60 s


def test_quit_on_the_real_main_menu_quits_without_input():
    quits = []
    nav, tree, inp, clock = real_nav(REAL_MENU, quit_game=lambda: quits.append(1) or "term")
    r = nav.quit()
    assert r.ok and quits == [1] and inp.clicks == []  # already on the main menu: nothing to click


@pytest.mark.parametrize("path", REAL_MENUS_WITH_BUTTONS, ids=lambda p: p.name)
def test_hook_the_fixed_walkers_main_menu_picks_play(path):
    """HOOK (runs once a real_main_menu_buttons*.json record exists): the ranking picks the widget whose identity
    is CMainMenuScreen.QuickPlay (name / QUICK PLAY label / play_icon), and enter_practice's first click is it."""
    nav, tree, inp, clock = real_nav(path)
    snap = tree.snapshot()
    c = nav.cat.classify(snap)
    e = next(x for x in c.spec.exits if x.meaning == "play")
    rk = nav.rank_exit(snap, c, e)
    top = next(r for r in rk.rows if r.widget is rk.best)
    assert top.identity == "CMainMenuScreen.QuickPlay", rk.record()
    with pytest.raises(N.NavigationStuck):  # the record is one screen: the route stops on the next read
        nav.enter_practice()
    assert inp.clicks and [r for r in nav.rows if r["kind"] == "nav_step"][0]["widget"]["name"] == top.widget.name


REAL_MENU_FIXED = FIX / "real_main_menu_buttons.json"


def test_the_fixed_walkers_real_main_menu_ranks_quickplay_and_names_every_button():
    """The walker fix's real main menu (main 17f49ab): 17 named buttons on CMainMenuScreen; the derived table gives
    each its identity, and 'play' is QuickPlay by its name, its QUICK PLAY label and its play_icon (SocialPlay and
    Battles2CrossPromo also say 'play': identity 0 for this meaning)."""
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED)
    snap = tree.snapshot()
    assert snap.geometry is not None and abs(snap.geometry.input_scale - 1.9323) < 1e-3
    c = nav.cat.classify(snap)
    rk = nav.rank_exit(snap, c, c.spec.exits[0])
    rows = {r.widget.name: r for r in rk.rows}
    assert rk.best is rows["QuickPlay"].widget and rows["QuickPlay"].score == 205
    assert rows["QuickPlay"].why == ["name=QuickPlay", "text=QUICK PLAY", "sprite=play_icon"]
    assert rows["SocialPlay"].identity == "CMainMenuScreen.SocialPlay" and rows["SocialPlay"].score == 0
    named = {r.widget.name: r.identity for r in rk.rows if r.widget.screen == "CMainMenuScreen"}
    assert {"QuickPlay", "SocialPlay", "Battles2CrossPromo", "BattlesTV", "PowersTowersBloonsMenu", "Store",
            "Settings", "ChangeLog", "Quit", "Guilds", "Leaderboards", "MonkeyChallenge", "CloudConnect"} <= set(named)
    assert all(v == f"CMainMenuScreen.{k}" for k, v in named.items() if k != "CrossPromo")


def test_enter_practice_on_the_fixed_real_menu_clicks_quickplay_then_the_repeat_rule_stops_it():
    """The record is one frame: after the QuickPlay click the screen does not change, so the same (state, action)
    comes again; the third is refused (two clicks sent, then nav_stuck), never a loop."""
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED)
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    steps = [r for r in nav.rows if r["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["QuickPlay", "QuickPlay"] and len(inp.clicks) == 2
    assert steps[0]["ranking"]["picked"]["name"] == "QuickPlay"
    x, y = inp.clicks[0]
    assert abs(x - 500.06) < 0.5 and abs(y - 389.34) < 0.5  # the button's centre through the published geometry
    assert "3 times" in e.value.why


def test_observe_on_the_fixed_real_menu_clicks_quickplay_by_identity_and_stops_when_the_screen_stays(tmp_path):
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED, record_dir=tmp_path / "ui")
    with pytest.raises(N.NavigationStuck) as e:
        nav.observe()
    assert [r["widget"]["name"] for r in nav.rows if r["kind"] == "nav_step"] == ["QuickPlay"]
    assert "expected select_play" in e.value.why
    d = json.loads((tmp_path / "ui" / "CMainMenuScreen.json").read_text(encoding="utf-8"))
    assert d["real"] and len(d["buttons"]) == 16


@pytest.mark.parametrize("path", REAL_QUIT_CONFIRMS, ids=lambda p: p.name)
def test_hook_the_real_quit_confirmation_is_answered_no(path):
    """HOOK (runs once a real_quit_confirm*.json record exists): the popup's dismiss is its ConfirmNo button."""
    nav, tree, inp, clock = real_nav(path)
    snap = tree.snapshot()
    c = nav.cat.classify(snap)
    assert c.popup_cls == "CConfirmationScreen"
    rk = nav.rank_close(snap, c)
    assert rk is not None and rk.best is not None and str(rk.best.name).startswith("ConfirmNo"), rk.record()


def test_observe_on_the_real_main_menu_writes_its_record_and_stops_without_input(tmp_path):
    nav, tree, inp, clock = real_nav(REAL_MENU, record_dir=tmp_path / "ui")
    with pytest.raises(N.NavigationStuck) as e:
        nav.observe()
    assert "no widget of certain identity for 'play'" in e.value.why and inp.clicks == []
    p = tmp_path / "ui" / "CMainMenuScreen.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["real"] is True and d["screen"] == "CMainMenuScreen" and d["buttons"] == []
    assert [w.path for w in U.load_record(p).widgets] == [w.path for w in U.load_record(REAL_MENU).widgets]
    assert [r for r in nav.rows if r["kind"] == "nav_ui_record"][0]["path"] == str(p)


def test_tree_never_published_is_a_clear_stop():
    clock = Clock()
    nav = N.Navigator2(U.RecordTree([]), Input(), clock=clock, sleep=clock.sleep, config=N.NavConfig(tree_wait_s=2.0))
    with pytest.raises(N.TreeUnavailable) as e:
        nav.enter_practice()
    assert "no UI tree published within 2 s" in e.value.why
    assert [r["kind"] for r in nav.rows][-1] == "nav_tree_unavailable"


# ======================================================================================================================
# the refusals and the repeat rule (units over the real record's snapshot)
# ======================================================================================================================
def _one(nav: N.Navigator2, tree: Any):
    snap = tree.snapshot()
    return snap, nav.cat.classify(snap)


def test_the_same_state_and_action_three_times_is_stuck():
    nav, tree, inp, clock = real_nav(REAL_MENU)
    snap, c = _one(nav, tree)
    g = N.Goal(nav)
    w = snap.widgets[18]
    for _ in range(2):
        nav._check_click(g, snap, c, N.Act("click", widget=w, why="x"))
    with pytest.raises(N.NavigationStuck) as e:
        nav._check_click(g, snap, c, N.Act("click", widget=w, why="x"))
    assert "3 times" in e.value.why


def test_an_a_b_oscillation_trips_after_three_cycles():
    """Two actions alternating on one screen state (the bench_ui_0 loop: menu -> prompt -> menu): the third repeat
    of the first pair stops it, i.e. after 3 cycles (12 s at 4 s a cycle), never 60 s."""
    nav, tree, inp, clock = real_nav(REAL_MENU)
    snap, c = _one(nav, tree)
    g = N.Goal(nav)
    a, b = snap.widgets[18], snap.widgets[19]
    seq = [a, b, a, b]
    for w in seq:
        nav._check_click(g, snap, c, N.Act("click", widget=w, why="x"))
    with pytest.raises(N.NavigationStuck):
        nav._check_click(g, snap, c, N.Act("click", widget=a, why="x"))  # the 3rd (a) of cycle 3


def test_a_key_press_is_refused_by_the_loop():
    nav, tree, inp, clock = real_nav(REAL_MENU)

    class KeyGoal(N.Goal):
        name = "keygoal"

        def act(self, snap, c):
            return N.Act("key", key="Escape", why="a test goal asking for Escape")

    with pytest.raises(N.NavigationStuck) as e:
        nav.run(KeyGoal(nav))
    assert "blind input" in e.value.why  # Input.key would have raised AssertionError


def test_an_unobserved_screen_is_refused_and_the_real_record_observes_the_main_menu():
    obs = N.observed_classes()
    assert obs["CMainMenuScreen"].endswith("real_main_menu.json")
    assert {"CTitleOverlayScreen", "CPlayerStatsOverlayScreen"} <= set(obs)
    assert "CSelectPlayScreen" not in obs and "CConfirmationScreen" not in obs
    nav, tree, inp, clock = real_nav(REAL_MENU, require_observed=True, observed={})
    snap, c = _one(nav, tree)
    with pytest.raises(N.NavigationStuck) as e:
        nav._check_click(N.Goal(nav), snap, c, N.Act("click", widget=snap.widgets[18], why="x"))
    assert "unobserved screen CMainMenuScreen" in e.value.why
    nav, tree, inp, clock = real_nav(REAL_MENU, require_observed=True)  # the default: the real records
    snap, c = _one(nav, tree)
    nav._check_click(N.Goal(nav), snap, c, N.Act("click", widget=snap.widgets[18], why="x"))  # observed: allowed


def test_no_exit_reads_again_then_stops():
    nav, tree, inp, clock = real_nav(REAL_MENU)
    snap, c = _one(nav, tree)
    nav._goal_now = N.Goal(nav)
    nav._observe(nav._goal_now, snap, c)
    assert nav.no_exit(snap, c, "x").kind == "wait"
    clock.now += nav.cfg.exit_wait_s + 0.1
    with pytest.raises(N.NavigationStuck):
        nav.no_exit(snap, c, "x")


# ======================================================================================================================
# the catalogue: meanings over the derived table (schema / units)
# ======================================================================================================================
def test_exits_are_meanings_over_derived_rows_and_keys_or_locator_lists_are_refused():
    cat = S.default_catalogue()
    main = cat.by_id("main_menu")
    assert [(e.to, e.meaning, e.derived) for e in main.exits][0] == ("select_play", "play",
                                                                       ("CMainMenuScreen.QuickPlay",))
    for s in cat.screens:
        for e in s.exits:
            assert e.derived or e.meaning in S.MEANING_WORDS, (s.id, e)
            assert all(x in cat.derived for x in e.derived)
    with pytest.raises(ValueError, match="blind input"):
        S.Exit.from_json({"to": "menu", "meaning": "back", "key": "Escape"})
    with pytest.raises(ValueError, match="not evidence"):
        S.Exit.from_json({"to": "menu", "meaning": "back", "locators": [{"word": "back"}]})
    with pytest.raises(ValueError, match="no derived row"):
        S.Exit.from_json({"to": "menu", "meaning": "teleport"})
    assert cat.locs("practice")[0] == S.Locator(name="^Practice$")
    assert cat.locs("quit_yes")[0] == S.Locator(name="^ConfirmYes")
    assert cat.locs("room_next") == () and cat.locs("room_prev") == ()  # no evidence: nothing to click


def test_derived_identity_scoring_of_the_rows_own_literals():
    """The scoring against the derived rows' literals (a unit: the widgets carry exactly the rows' name / label /
    icon literals; real-tree evidence is the hooks above): QuickPlay over SocialPlay / Battles2CrossPromo, which also
    say 'play'; the confirmation's NO by its name prefix, never its YES."""
    cat = S.default_catalogue()
    rows = {r: cat.derived[r] for r in ("CMainMenuScreen.QuickPlay", "CMainMenuScreen.SocialPlay",
                                        "CMainMenuScreen.Battles2CrossPromo")}
    snap = U.snapshot_from_json({"screens": [{"cls": "CMainMenuScreen", "widgets": [
        {"cls": "CFlashingButton", "name": r.name, "rect": [i * 50, 0, 40, 20], "children": [
            {"cls": "CTextObject", "text": r.text, "button": False},
            {"cls": "CSprite", "button": False, "extra": {"sprite": r.sprites[0]}}]}
        for i, r in enumerate(rows.values())]}]})
    e = cat.by_id("main_menu").exits[0]
    rk = cat.rank(snap, Catalogue_scope(snap, "CMainMenuScreen"), e.meaning, e.derived, classes=["CMainMenuScreen"])
    assert rk.best is not None and rk.best.name == "QuickPlay"
    assert [r.identity for r in rk.rows] == ["CMainMenuScreen.QuickPlay", "CMainMenuScreen.SocialPlay",
                                             "CMainMenuScreen.Battles2CrossPromo"]
    assert [r.score for r in rk.rows][1:] == [0, 0]
    conf = U.snapshot_from_json({"screens": [{"cls": "CMainMenuScreen", "children": [
        {"cls": "CConfirmationScreen", "popup": True, "widgets": [
            {"cls": "CFlashingButton", "name": "ConfirmYesQuit", "rect": [100, 100, 40, 20]},
            {"cls": "CFlashingButton", "name": "ConfirmNoQuit", "rect": [200, 100, 40, 20]}]}]}]})
    ce = cat.by_id("confirmation").exits[0]
    rk = cat.rank(conf, Catalogue_scope(conf, "CConfirmationScreen"), ce.meaning, ce.derived,
                  classes=["CConfirmationScreen"])
    assert rk.best is not None and rk.best.name == "ConfirmNoQuit"


def Catalogue_scope(snap: Any, cls: str) -> list[Any]:
    return S.Catalogue.scope(snap, cls)


def test_a_generic_popup_closes_only_by_a_close_word():
    cat = S.default_catalogue()
    snap = U.snapshot_from_json({"screens": [{"cls": "CMysteryPopup", "popup": True, "widgets": [
        {"cls": "CFlashingButton", "name": "Buy", "text": "BUY NOW", "rect": [0, 0, 40, 20]},
        {"cls": "CFlashingButton", "name": "Spin", "text": "SPIN", "rect": [50, 0, 40, 20]}]}]})
    rk = cat.rank(snap, snap.widgets, "close", (), classes=["CMysteryPopup"], never=cat.locs("recovery_never"))
    assert rk.best is None and "no button carries" in rk.why
    snap = U.snapshot_from_json({"screens": [{"cls": "CMysteryPopup", "popup": True, "widgets": [
        {"cls": "CFlashingButton", "name": "", "button": True, "rect": [0, 0, 40, 20],
         "children": [{"cls": "CSprite", "button": False, "extra": {"sprite": "close_button_x"}}]}]}]})
    rk = cat.rank(snap, snap.widgets, "close", (), classes=["CMysteryPopup"])
    assert rk.best is not None and rk.rows[0].why == ["word=close"]


# ======================================================================================================================
# classification of the logged stacks (pure)
# ======================================================================================================================
@pytest.mark.parametrize("stack,role", [
    (["CDGSplashScreen"], "splash"),
    (["CTransitionScreen"], "loading"),
    (["CMainMenuScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "menu"),
    (["CMainMenuScreen", "CSelectPlayScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "select_play"),
    (["CMainMenuScreen", "CRoomSelectScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "room_select"),
    (["CMainMenuScreen", "CTrainingScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "training"),
    (["CMainMenuScreen", "CLiNKMatchmakingScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "matchmaking"),
    (["CMainMenuScreen", "CLiNKMatchmakingScreen", "CLobbyScreen", "CTitleOverlayScreen",
      "CPlayerStatsOverlayScreen"], "lobby"),
    (["CMainMenuScreen", "CLobbyScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "lobby"),
    (["CLobbyScreen"], "rematch_lobby"),
    (["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CIncomeBoostScreen_Tablet",
      "CInGameBorders"], "game"),
    (["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CBloonSpawningScreen_Tablet",
      "CTowerUpgradeScreen_Tablet", "CEndGameScreen", "CInGameBorders"], "end"),
    (["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CBloonSpawningScreen_Tablet",
      "CCannedChatScreen", "CRuleSetPopup", "CInGameBorders"], "popup_rules"),
    (["CCrossPromoPopup"], "popup_news"),
    (["CMainMenuScreen", "CEventsPanelPopup"], "popup_news"),
    (["CMainMenuScreen", "CNeverSeenScreen"], "unknown"),
    (["CWeirdScreen"], "unknown"),
    (["CMainMenuScreen", "CLevelUpPopup"], "popup_reward"),
    (["CMainMenuScreen", "CSomeNewPopup"], "popup_generic"),
    (["CMainMenuScreen", "CDisconnectScreen"], "popup_disconnect"),
    (["CMainMenuScreen", "CSettingsScreen", "CTitleOverlayScreen"], "menu_sub"),
])
def test_classify_every_logged_stack(stack, role):
    c = S.default_catalogue().classify(snap_of(stack))
    assert c.role == role, c.record()


def test_classify_the_real_main_menu_and_the_logged_quit_prompt_stack():
    cat = S.default_catalogue()
    assert cat.classify(U.load_record(REAL_MENU)).role == "menu"
    # bench_ui_0 nav.jsonl tick 4425: the quit prompt over the main menu (logged stack)
    c = cat.classify(snap_of(["CMainMenuScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen",
                              "CConfirmationScreen"]))
    assert (c.role, c.popup_cls) == ("popup_generic", "CConfirmationScreen")
    assert [(e.meaning, e.derived) for e in c.popup_spec.exits] == [("no", ("CConfirmationScreen.ConfirmNo",))]


def test_classify_popup_over_screen_keeps_the_screen_role():
    c = S.default_catalogue().classify(snap_of(["CGameScreen", "CGameHudScreen_Tablet", "CRuleSetPopup"]))
    assert (c.role, c.screen_role, c.popup_cls) == ("popup_rules", "game", "CRuleSetPopup")
    c = S.default_catalogue().classify(snap_of(["CMainMenuScreen"], popups=["CMysteryDialog"]))
    assert (c.role, c.popup_cls, c.popup_spec) == ("popup_generic", "CMysteryDialog", None)


def test_unknown_hud_child_in_a_match_is_not_unknown():
    c = S.default_catalogue().classify(snap_of(["CGameScreen", "CGameHudScreen_Tablet", "CNewThingScreen_Tablet"]))
    assert c.role == "game" and c.unknown == ("CNewThingScreen_Tablet",)


def test_every_class_of_the_session_logs_is_known():
    logs = sorted((ROOT / "game_data" / "live_sessions").glob("*/nav/nav.jsonl"))
    if not logs:
        pytest.skip("no session logs in this checkout")
    cat = S.default_catalogue()
    for p in logs:
        for line in p.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("kind") == "state" and row.get("classes"):
                c = cat.classify(snap_of(row["classes"]))
                assert c.role != "unknown", (p, row["classes"])


def test_tower_names_from_names_icons_and_text():
    assert S.tower_in("tower_card_BananaFarm") == "BananaFarm"
    assert S.tower_in("banana_farm_icon") == "BananaFarm"
    assert S.tower_in("Banana Farm") == "BananaFarm"
    assert S.tower_in("apprentice_icon") == "MonkeyApprentice"  # not IceTower
    assert S.tower_in("ice_icon") == "IceTower"
    assert S.tower_in("dartling_gun_icon") == "DartlingGun"  # not DartMonkey
    assert S.tower_in("monkey_ace_icon") == "MonkeyAce"
    assert S.tower_in("tower_card_7") is None
    assert S.tower_of(W(("a",), "CButton", "tower_card_3", "", Rect(0, 0, 1, 1), extra={"icon": "bloonchipper_icon"})) \
        == "Bloonchipper"
    assert S.check_tower("Farm".join(["Banana", ""])) == "BananaFarm"
    with pytest.raises(ValueError):
        S.check_tower("Catapult")


def test_word_and_sprite_tokens():
    b = W(("p",), "CButton", "btnBack", "", Rect(0, 0, 1, 1))
    assert S.word_match(b, "back") and not S.word_match(b, "no")
    assert not S.word_match(W(("p",), "CButton", "notification", "", Rect(0, 0, 1, 1)), "no")
    assert S.sprite_tokens("ingame_no_button") == ["ingame", "no", "button"]
    assert S.tokens("ConfirmNoQuit") == ["confirm", "no", "quit"]


def test_spec_file_merges_over_the_starter(tmp_path):
    spec = {"version": 1, "screens": [
        {"id": "store", "cls": "CStoreScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "meaning": "back", "derived": []}]},
        {"id": "matchmaking", "cls": "CLiNKMatchmakingScreen", "role": "matchmaking", "priority": 25, "timeout_s": 99}],
        "derived": [{"id": "CLobbyModule_Loadout.Ready", "screen": "CLobbyModule_Loadout", "host": "CLobbyScreen",
                     "type": "CFlashingButton", "name": "Ready", "evidence": {"construct": "0x1002e8ffa"}}],
        "widgets": {"ready": [{"derived": "CLobbyModule_Loadout.Ready"}]}}
    p = tmp_path / "screens_spec.json"
    p.write_text(json.dumps(spec), encoding="utf-8")
    cat = S.Catalogue.load(p)
    assert cat.classify(snap_of(["CMainMenuScreen", "CStoreScreen"])).role == "menu_sub"
    assert cat.by_id("matchmaking").timeout_s == 99
    assert cat.locs("ready") == (S.Locator(name="^Ready$"),) and cat.widget_derived["ready"] == (
        "CLobbyModule_Loadout.Ready",)
    assert cat.by_id("lobby") is not None and cat.by_id("lobby").exits == ()  # the starter: no evidence, no exit
    with pytest.raises(ValueError):
        S.Catalogue.from_dict({"screens": [{"id": "x", "cls": "C", "role": "nowhere"}]})
    with pytest.raises(ValueError, match="no evidence"):
        S.Catalogue.from_dict({"derived": [{"id": "a.b", "screen": "a"}]})


def test_role_distances():
    cat = S.default_catalogue()
    assert cat.distance("menu", "room_select") == 2
    assert cat.distance("rematch_lobby", "menu") == 3
    assert cat.distance("end", "menu") == 1
    assert cat.distance("game", "menu") is None

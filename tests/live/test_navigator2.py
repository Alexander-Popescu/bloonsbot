"""Navigator2 on REAL ui tree records only (owner, 2026-11-04: behaviour tests run on real tree records; a synthetic
fixture is never the evidence for a behaviour). The records are ``tests/live/fixtures/ui/real_*.json``: the walker's
own bytes (``ui_tree.record_json``), read from the game (bench_ui_0's ``/btdb_ui`` segment; observe runs), and
bench_ui_2's screens as its live nav log listed their buttons (``btdb_nav_buttons/1``: its trace has no R_UI2 record).

What the real main menu of bench_ui_0 shows: the walker emitted no button / sprite / text record at all (every
drawable child rejected), so every goal there must stop with a dump and NO input; the hook
``REAL_MENUS_WITH_BUTTONS`` (``real_main_menu_buttons*.json``, from the fixed walker) turns into the "picks Play"
case once such a record exists. The pure parts (classification of logged stacks, tower names, the spec's schema, the
repeat rule, the refusals) are unit tests."""

from __future__ import annotations

import copy
import json
import re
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
# DERIVED trees: generated from the spec's derived rows (marked: source "derived:..."), for screens no real record
# holds yet. The rows ARE the binary's buttons (name / prefix / text / icon literals at their constructor calls); a
# generated tree is those buttons laid out on a grid in the 512 x 384 game view (positions are the only invention, and
# nothing reads them but the click point)
# ======================================================================================================================
GEOM = U.FakeUITree.DEFAULT_GEOMETRY


def derived_buttons(cat: S.Catalogue, cls: str, *, rect_of=None, skip: tuple[str, ...] = ()) -> list[dict]:
    """The named derived rows of ``cls`` (its own, its bases', its hosted components') as fixture widgets, one per
    distinct identity (rows that differ only by their call site are one button)."""
    out, seen = [], set()
    for r in cat.derived_on(cls):
        if r.wrapper or not (r.name or r.name_prefix) or r.id in skip:
            continue
        key = (r.name or r.name_prefix, r.text, r.type)
        if key in seen:
            continue
        seen.add(key)
        i = len(out)
        rect = rect_of(r, i) if rect_of is not None else [4 + (i % 8) * 63, 30 + (i // 8) * 25, 60, 20]
        w = {"cls": r.type or "CFlashingButton", "name": r.name or (r.name_prefix + "Gen"), "button": True,
             "rect": rect, "extra": {"derived": r.id}}
        kids = []
        if r.text:
            kids.append({"cls": "CTextObject", "text": r.text, "button": False, "rect": rect})
        for s in r.sprites[:1]:
            kids.append({"cls": "CSprite", "button": False, "extra": {"sprite": s}, "rect": rect})
        if kids:
            w["children"] = kids
        out.append(w)
    return out


def derived_snapshot(cat: S.Catalogue, cls: str, *, under: str | None = None, extra_widgets: list[dict] = (),
                     tick: int = 1, **kw: Any) -> U.Snapshot:
    """One generated snapshot: screen ``cls`` with its derived buttons (inside ``under``'s screen when given, as the
    menu's sub-screens are), source ``derived:<cls>``."""
    scr = {"cls": cls, "widgets": derived_buttons(cat, cls, **kw) + list(extra_widgets)}
    if cat.spec_for(cls) is not None and cat.spec_for(cls).popup:
        scr["popup"] = True
    root = {"cls": under, "widgets": [], "children": [scr]} if under else scr
    return U.snapshot_from_json({"tick": tick, "screens": [root]}, geometry=GEOM, source=f"derived:{cls}")


class ClickAdvancingTree(U.FakeUITree):
    """Generated snapshots in order: each click (the Input below calls :meth:`clicked`) shows the next one."""

    def clicked(self) -> None:
        self.advance()


class AdvancingInput(Input):
    def __init__(self, tree: ClickAdvancingTree) -> None:
        super().__init__()
        self.tree = tree

    def click(self, x: float, y: float) -> None:
        super().click(x, y)
        self.tree.clicked()


def derived_nav(snaps: list[U.Snapshot], cfg: N.NavConfig | None = None):
    clock = Clock()
    tree = ClickAdvancingTree(snaps, geometry=GEOM, synthetic=True, source="derived")
    inp = AdvancingInput(tree)
    nav = N.Navigator2(tree, inp, clock=clock, sleep=clock.sleep, config=cfg or N.NavConfig(tree_wait_s=2.0))
    return nav, tree, inp, clock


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


#: the click-effect rule's stop: a navigation widget clicked twice on one screen visit with no screen change
CAP_WHY = "clicked 2 times on this screen with no screen change"


def test_enter_practice_on_the_fixed_real_menu_clicks_quickplay_then_the_click_cap_stops_it():
    """The record is one frame: the QuickPlay click shows no effect for 3 s (nav_click_no_effect), the one retry
    neither; a third is refused (two clicks sent, then nav_stuck), never a loop."""
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED)
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    steps = [r for r in nav.rows if r["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["QuickPlay", "QuickPlay"] and len(inp.clicks) == 2
    assert steps[0]["ranking"]["picked"]["name"] == "QuickPlay"
    x, y = inp.clicks[0]
    assert abs(x - 500.06) < 0.5 and abs(y - 389.34) < 0.5  # the button's centre through the published geometry
    assert CAP_WHY in e.value.why


#: bench_ui_1 / bench_ui_1b's window state at the held QuickPlay click: occluded, not key / main, app inactive, on
#: screen, on the active Space (the in-process ring needs none of those)
BENCH_UI_1_WIN = U.W_READ | U.W_VISIBLE | U.W_ON_SCREEN | U.W_ACTIVE_SPACE


def _with_geometry(tree: Any, **kw: Any) -> None:
    from dataclasses import replace

    s = tree.snapshot()
    s.geometry = replace(s.geometry, **kw)


def test_an_occluded_inactive_window_still_gets_the_click():
    """ui-no-focus-hold: bench_ui_1 held QuickPlay because the window was occluded / not key / the app inactive;
    input goes through the in-process ring, so the click is sent (the same two clicks as at full focus) and the state
    is one informational nav_window_state row."""
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED)
    _with_geometry(tree, win_state=BENCH_UI_1_WIN)
    assert tree.snapshot().geometry.occluded is True and tree.snapshot().geometry.usable()
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    assert CAP_WHY in e.value.why  # the one-frame record: the click cap, as with a focused window
    steps = [r for r in nav.rows if r["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["QuickPlay", "QuickPlay"] and len(inp.clicks) == 2
    assert not [r for r in nav.rows if r["kind"] == "nav_click_held"]
    ws = [r for r in nav.rows if r["kind"] == "nav_window_state"]
    assert len(ws) == 1 and ws[0]["notes"] == ["occluded", "not key", "not main", "app inactive"]
    assert ws[0]["window_state"]["occluded"] is True


def test_a_minimised_window_is_a_warning_not_a_hold():
    echoed: list[str] = []
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED, echo=echoed.append)
    _with_geometry(tree, win_state=BENCH_UI_1_WIN | U.W_MINIATURIZED)
    with pytest.raises(N.NavigationStuck):
        nav.enter_practice()
    assert len(inp.clicks) == 2 and any("minimised" in s for s in echoed)


def test_an_unknown_geometry_holds_the_click_with_its_reason_and_never_counts_it():
    """A held click is a wait, not an action: the repeat rule never sees it (bench_ui_1: three holds counted as three
    identical clicks -> nav_stuck); the goal's timeout ends it, the hold logged once with its reason."""
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED)
    _with_geometry(tree, input_scale=0.0)
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    assert "goal timeout" in e.value.why and "times" not in e.value.why
    assert inp.clicks == [] and len(nav._actions) == 0
    held = [r for r in nav.rows if r["kind"] == "nav_click_held"]
    assert len(held) == 1 and held[0]["held"].startswith("the window geometry is unknown (no input mapping")
    assert held[0]["widget"]["name"] == "QuickPlay"


def test_a_click_with_no_window_point_is_uncounted():
    """``to_window`` answering None (the geometry gone between the read and the send): no input, and the click is
    taken back off the repeat rule's window, so the goal's timeout ends it, never the repeat rule."""
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED, to_window=lambda x, y: None)
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    assert "goal timeout" in e.value.why and inp.clicks == [] and len(nav._actions) == 0
    assert len([r for r in nav.rows if r["kind"] == "nav_no_window"]) == 1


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
    assert "no widget for 'play' on menu (no button-like widget in the tree)" in e.value.why and inp.clicks == []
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


def test_no_record_is_a_precondition_for_a_click():
    """Owner 2026-11-04: "you have the source code you have every possible button". ``require_observed`` (the run's
    argument) is ignored: a click on a screen no real record holds is allowed (only the repeat rule refuses)."""
    assert not hasattr(N, "observed_classes")
    nav, tree, inp, clock = real_nav(REAL_MENU, require_observed=True, observed={})
    snap, c = _one(nav, tree)
    nav._check_click(N.Goal(nav), snap, c, N.Act("click", widget=snap.widgets[18], why="x"))
    assert nav.observed == {}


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
    # the carousel's chevrons: CDeck::CDeck's literals (observe_rooms_2's real tree)
    assert cat.locs("room_next") == (S.Locator(name="^NextCard$"),)
    assert cat.locs("room_prev") == (S.Locator(name="^PrevCard$"),)
    assert cat.locs("room_enter") == (S.Locator(name="^Room(?!.*_WATCHAD$).+$"),)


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


# ======================================================================================================================
# the settle rule on the two REAL main menus: observe_1 tick 465 (animating in) and the fixed walker's at rest
# ======================================================================================================================
REAL_MENU_ANIMATING = FIX / "real_main_menu_animating.json"


class SwitchingTree(U.RecordTree):
    """The animating record for the first ``n`` reads, then the at-rest one (the game's frames as the menu slides
    in, as two real frames)."""

    def __init__(self, snapshots, n: int) -> None:
        super().__init__(snapshots)
        self.n = n
        self.reads = 0

    def snapshot(self):
        self.reads += 1
        if self.reads > self.n:
            self.cursor = len(self.snapshots) - 1
        return super().snapshot()


def test_the_animating_real_main_menu_has_every_button_in_the_tree_but_none_clickable():
    s = U.load_record(REAL_MENU_ANIMATING)
    assert (s.tick, s.top) == (465, "CMainMenuScreen") and s.geometry is not None
    qp = next(w for w in s.widgets if w.name == "QuickPlay")
    assert qp.button and qp.touch and qp.enabled and not qp.visible and qp.rect.x < -390  # off the left edge
    nav = N.Navigator2(U.RecordTree([s]), Input())
    c = nav.cat.classify(s)
    rk = nav.cat.rank(s, nav.scope(s, c), "play", ("CMainMenuScreen.QuickPlay",), classes=["CMainMenuScreen"])
    assert rk.best is None and [r.identity for r in rk.pending] == ["CMainMenuScreen.QuickPlay"]
    assert rk.pending[0].why[-1] == "pending: not visible yet" and rk.why.startswith("pending: 1 button(s)")
    assert rk.record()["pending"][0]["name"] == "QuickPlay"


def test_the_goal_waits_on_the_animating_menu_then_clicks_quickplay_at_rest():
    """observe_1: the walk stopped in 3 s without a click while the menu slid in. Now: no input while QuickPlay is
    in the tree but not visible (the rank row lists it pending), then the at-rest frame: QuickPlay clicked once its
    rect has held for two reads."""
    clock = Clock()
    tree = SwitchingTree([U.load_record(REAL_MENU_ANIMATING), U.load_record(REAL_MENU_FIXED)], n=20)
    inp = Input()
    nav = N.Navigator2(tree, inp, clock=clock, sleep=clock.sleep, config=N.NavConfig(tree_wait_s=2.0))
    t_click = []
    inp.click = lambda x, y: (t_click.append(clock.now), Input.click(inp, x, y))  # type: ignore[method-assign]
    with pytest.raises(N.NavigationStuck):  # the at-rest record is one frame: the repeat rule ends it
        nav.enter_practice()
    steps = [r for r in nav.rows if r["kind"] == "nav_step"]
    assert steps and steps[0]["widget"]["name"] == "QuickPlay"
    assert t_click[0] > 4.0  # past the old 3 s stop: it waited through the animating reads
    ranks = [r for r in nav.rows if r["kind"] == "nav_rank" and r["meaning"] == "play"]
    assert ranks[0]["picked"] is None and ranks[0]["pending"][0]["name"] == "QuickPlay"
    assert any("waiting for it to come into view" in r["why"] for r in nav.rows if r["kind"] == "nav_wait")
    assert any(r["why"].startswith("settling: 'QuickPlay' moving") for r in nav.rows if r["kind"] == "nav_wait")


def test_the_animating_menu_that_never_settles_is_stuck_after_settle_s_with_the_pending_dump():
    nav, tree, inp, clock = real_nav(REAL_MENU_ANIMATING)
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    assert inp.clicks == [] and "never came into view within 15 s" in e.value.why
    assert nav.cfg.settle_s <= clock.now <= nav.cfg.settle_s + 1.0
    stuck = [r for r in nav.rows if r["kind"] == "nav_stuck"][0]
    assert "QuickPlay" in {p["name"] for p in stuck["pending"]}


def test_a_moving_button_is_clicked_only_after_its_rect_holds_for_two_reads():
    cat = S.default_catalogue()
    xs = [10, 60, 110, 130, 130, 130, 130]
    snaps = [derived_snapshot(cat, "CTrainingScreen", under="CMainMenuScreen", tick=i,
                              rect_of=lambda r, j, x=x: [x, 200, 36, 20] if r.name == "Practice" else
                              [4 + j * 40, 300, 36, 20])
             for i, x in enumerate(xs)]

    class PerRead(U.FakeUITree):  # each read is the next frame (the button sliding, then at rest)
        def snapshot(self):
            s = super().snapshot()
            self.cursor = min(self.cursor + 1, len(self.snapshots) - 1)
            return s

    clock = Clock()
    tree = PerRead(snaps, geometry=GEOM)
    inp = Input()
    nav = N.Navigator2(tree, inp, clock=clock, sleep=clock.sleep, config=N.NavConfig(tree_wait_s=2.0))
    with pytest.raises(N.NavigationStuck):
        nav.enter_practice()
    steps = [r for r in nav.rows if r["kind"] == "nav_step"]
    assert steps and steps[0]["widget"]["name"] == "Practice" and steps[0]["widget"]["rect"][0] == 130


# ======================================================================================================================
# the derived table is the authority: goals proceed on screens no real record holds (generated DERIVED trees)
# ======================================================================================================================
def test_enter_practice_walks_menu_select_play_training_on_derived_trees():
    """No real record of CSelectPlayScreen / CTrainingScreen exists; the goal goes through their derived buttons:
    QuickPlay -> TrainingScreen (BATTLE SCHOOL) -> Practice, each the derived row's identity."""
    cat = S.default_catalogue()
    snaps = [derived_snapshot(cat, "CMainMenuScreen", tick=1),
             derived_snapshot(cat, "CSelectPlayScreen", under="CMainMenuScreen", tick=2),
             derived_snapshot(cat, "CTrainingScreen", under="CMainMenuScreen", tick=3),
             derived_snapshot(cat, "CLobbyScreen", under="CMainMenuScreen", tick=4)]
    assert all(s.source.startswith("derived:") for s in snaps)
    nav, tree, inp, clock = derived_nav(snaps)
    r = nav.enter_practice()
    assert r.ok and r.why == "in the practice lobby"
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["QuickPlay", "TrainingScreen", "Practice"]
    picked = [s["ranking"]["ranking"][0]["identity"] for s in steps]
    assert picked == ["CMainMenuScreen.QuickPlay", "CSelectPlayScreen.TrainingScreen", "CTrainingScreen.Practice"]


def test_to_main_menu_from_a_screen_without_a_catalogued_route_leaves_by_its_derived_back():
    """CSpectatorHudScreen_Tablet: no catalogued exit and no row of its own; its RTTI base CSpectatorHudScreen's
    rows come with it and the generic meanings resolve on them (here a BACK-free HUD: its Quit is home_button only,
    so the token 'home' of the HOME widget is the way out)."""
    cat = S.default_catalogue()
    assert cat.ancestors("CSpectatorHudScreen_Tablet")[:2] == ["CSpectatorHudScreen_Tablet", "CSpectatorHudScreen"]
    assert "CSpectatorHudScreen.Quit" in {r.id for r in cat.derived_on("CSpectatorHudScreen_Tablet")}
    home = {"cls": "CCompoundSpriteButton", "name": "", "button": True, "rect": [200, 300, 40, 30],
            "children": [{"cls": "CSprite", "button": False, "extra": {"sprite": "home_button"}}]}
    snaps = [derived_snapshot(cat, "CSpectatorHudScreen_Tablet", extra_widgets=[home], tick=1),
             derived_snapshot(cat, "CMainMenuScreen", tick=2)]
    nav, tree, inp, clock = derived_nav(snaps)
    r = nav.to_main_menu()
    assert r.ok
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert len(steps) == 1 and "leave by its home" in steps[0]["why"]


def test_a_popup_without_derived_close_rows_closes_by_its_rows_words_or_tokens():
    """CTutorialQuitConfirmationScreen's catalogued 'no' has no rows listed: QuitNo (name tokens quit, no) carries it
    from the table; never QuitYes."""
    cat = S.default_catalogue()
    assert cat.meaning_rows("no", "CTutorialQuitConfirmationScreen") == ("CTutorialQuitConfirmationScreen.QuitNo",)
    snaps = [derived_snapshot(cat, "CTutorialQuitConfirmationScreen", under="CMainMenuScreen", tick=1),
             derived_snapshot(cat, "CMainMenuScreen", tick=2)]
    nav, tree, inp, clock = derived_nav(snaps)
    assert nav.to_main_menu().ok
    assert [s["widget"]["name"] for s in nav.rows if s["kind"] == "nav_step"] == ["QuitNo"]


def test_leave_the_rematch_lobby_by_its_derived_quit_never_rematch():
    """rematch-no: the rematch lobby's quit exit is the lobby modules' derived Quit (the never-list's '^Quit$' guards
    guessed words, not the catalogued exit's own rows); Rematch ('GO!') is never clicked."""
    cat = S.default_catalogue()
    snaps = [derived_snapshot(cat, "CLobbyScreen", tick=1),
             derived_snapshot(cat, "CRoomSelectScreen", under="CMainMenuScreen", tick=2)]
    assert cat.classify(snaps[0]).role == "rematch_lobby"
    nav, tree, inp, clock = derived_nav(snaps)
    assert nav.leave_match().ok
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["Quit"]
    assert steps[0]["ranking"]["ranking"][0]["identity"].endswith(".Quit")


def _catalogue_classes(cat: S.Catalogue) -> list[str]:
    """Every catalogue entry's class (a pattern family: every RTTI class it covers, else a sample name) and every
    RTTI screen class (spec ``screen_bases``)."""
    rtti = sorted(set(cat.bases) | {b for v in cat.bases.values() for b in v})
    out = []
    for s in cat.screens:
        if s.cls:
            out.append(s.cls)
        else:
            hits = [c for c in rtti if re.search(s.cls_pattern, c)]
            out.extend(hits or ["CZzz" + re.sub(r"[^A-Za-z]", "", s.cls_pattern)[-12:] + "Popup"])
    return sorted(set(out) | set(rtti))


def test_every_catalogue_screen_resolves_the_generic_exits():
    """Owner 2026-11-04: no screen is left with "nothing known". On every catalogue / RTTI class each generic meaning
    resolves: through the class's rows that carry it by their own words (a DERIVED tree of the class's buttons: the
    winner is one of those rows) or, when no row carries it, through the live widget's tokens (the class's buttons
    plus one unnamed button whose icon says the word: the winner is it)."""
    cat = S.default_catalogue()
    classes = _catalogue_classes(cat)
    assert len(cat.screens) >= 106 and len(classes) >= 151
    never = cat.locs("recovery_never")
    failures = []
    for cls in classes:
        for m in S.GENERIC_MEANINGS:
            rows = cat.meaning_rows(m, cls)
            word = m if m != "ok" else "ok"
            tok = {"cls": "CSpriteButton", "name": "", "button": True, "rect": [400, 340, 40, 30],
                   "children": [{"cls": "CSprite", "button": False, "extra": {"sprite": f"{word}_button"}}]}
            snap = derived_snapshot(cat, cls, extra_widgets=[] if rows else [tok])
            ws = S.Catalogue.scope(snap, cls)
            rk = cat.rank(snap, ws, m, (), classes=[cls], never=never, extra=rows)
            if rk.best is None:
                failures.append((cls, m, rows, rk.why))
                continue
            top = next(r for r in rk.rows if r.widget is rk.best)
            if rows and not (top.identity in rows or top.why[0].startswith("word=")):
                failures.append((cls, m, rows, top.identity))
            if not rows and rk.best.name != "":
                failures.append((cls, m, "token", rk.best.name))
    assert not failures, failures[:20]


@pytest.mark.parametrize("cls,meaning,row", [
    ("CMainMenuScreen", "play", "CMainMenuScreen.QuickPlay"),
    ("CMainMenuScreen", "social_play", "CMainMenuScreen.SocialPlay"),
    ("CSelectPlayScreen", "arena", "CSelectPlayScreen.ArenaMode"),
    ("CSelectPlayScreen", "training", "CSelectPlayScreen.TrainingScreen"),
    ("CSelectPlayScreen", "back", "CSelectPlayScreen.Back"),
    ("CTrainingScreen", "practice", "CTrainingScreen.Practice"),
    ("CTrainingScreen", "back", "CTrainingScreen.Back"),
    ("CRoomSelectScreen", "back", "CRoomSelectScreen.Back"),
    ("CLiNKMatchmakingScreen", "back", "CLiNKMatchmakingScreen.Back"),
    ("CLobbyScreen", "ready", "CLobbyModule_Loadout.Ready"),
    ("CConfirmationScreen", "no", "CConfirmationScreen.ConfirmNo"),
    ("CRuleSetPopup", "continue", "CRuleSetPopup.Continue"),
    ("CDisconnectScreen", "ok", "CDisconnectScreen.Ok"),
    ("CEndGameScreen", "home", "CEndGameScreen.Home"),
    ("CWinScreen", "home", "CWinScreen.Home"),
    ("CGameOverScreen", "home", "CGameOverScreen.Home"),
    ("CLeaderboardRewardScreen", "ok", "CLeaderboardRewardScreen.Accept@0x1003a42c2"),  # two sites, one button
    ("CGuildWarChestRewardScreen", "ok", "CGuildWarChestRewardScreen.Collect"),
])
def test_the_goals_meanings_resolve_on_their_screens_derived_trees(cls, meaning, row):
    """Every meaning a goal needs is a catalogued exit whose derived row wins on the screen's DERIVED tree."""
    cat = S.default_catalogue()
    spec = cat.spec_for(cls, (cls, "CMainMenuScreen"))
    e = next(x for x in spec.exits if x.meaning == meaning)
    assert row in e.derived
    snap = derived_snapshot(cat, cls)
    rk = cat.rank(snap, S.Catalogue.scope(snap, cls), meaning, e.derived, classes=[cls],
                  never=cat.locs("recovery_never"))
    assert rk.best is not None and next(r for r in rk.rows if r.widget is rk.best).identity == row, rk.record()


def test_the_widget_keys_the_goals_need_resolve_on_derived_trees():
    """The lobby's confirm / quit, the rematch lobby's quit (never Rematch), the surrender YES: their derived rows'
    locators find the derived button."""
    cat = S.default_catalogue()
    for key, cls, name in (("confirm", "CLobbyScreen", "Confirm"), ("lobby_quit", "CLobbyScreen", "Quit"),
                           ("quit_yes", "CConfirmationScreen", "ConfirmYesGen"),
                           ("quit_flag", "CGameHudScreen_Tablet", "Quit"), ("practice", "CTrainingScreen", "Practice")):
        snap = derived_snapshot(cat, cls)
        w, _ = S.Catalogue.find(S.Catalogue.scope(snap, cls), cat.locs(key))
        assert w is not None and w.name == name, key
    rem = cat.by_id("rematch_lobby").exits[0]
    assert rem.meaning == "quit" and "CLobbyModule_Rematch.Quit" in rem.derived
    assert "CLobbyModule_Rematch.Rematch" not in rem.derived


# ======================================================================================================================
# the click-effect rule on bench_ui_2's REAL screens (nav-click-effect). bench_ui_2's trace holds no R_UI2 record
# (recorder.log: "trace records 0"), so its real CSelectPlayScreen / CTrainingScreen / tutorial trees are the ones the
# live navigator logged (real_select_play / real_training / real_cardbattle_tutorial.json, format btdb_nav_buttons/1:
# every button-like widget of the screen with its class, name, rect, derived identity and the labels its score matched,
# rebuilt as a tree for the tests). What happened there: QuickPlay clicked at 9.21 s and again at 9.78 s, select play
# at 10.22; TrainingScreen at 10.75 and again at 11.32, training at 11.77; the second TrainingScreen click landed on
# CTrainingScreen's CardBattleTutorial at game (231, 311) and opened a Card Battle tutorial match
# ======================================================================================================================
REAL_SELECT_PLAY = FIX / "real_select_play.json"
REAL_TRAINING = FIX / "real_training.json"
REAL_TUTORIAL = FIX / "real_cardbattle_tutorial.json"


def nav_record(path: Path) -> tuple[dict, U.Snapshot]:
    d = json.loads(path.read_text(encoding="utf-8"))
    assert d["real"] is True and d["format"] == "btdb_nav_buttons/1" and d["session"].endswith("bench_ui_2")
    return d, U.snapshot_from_json(d["tree"], source=f"{d['session']}:{path.name}")


def nav_record_snap(path: Path, *, drop: tuple[str, ...] = (), add: dict[str, list[dict]] | None = None,
                    roots: list[dict] = ()) -> U.Snapshot:
    """A record's tree with screens dropped (``drop``), widgets added to a screen (``add``: class -> widgets) or
    root screens added (``roots``): the same real screen one frame later / earlier."""
    d = json.loads(path.read_text(encoding="utf-8"))
    t = copy.deepcopy(d["tree"])

    def edit(scrs: list[dict]) -> list[dict]:
        out = []
        for s in scrs:
            if s["cls"] in drop:
                continue
            s["widgets"] = list(s.get("widgets") or ()) + list((add or {}).get(s["cls"], ()))
            s["children"] = edit(s.get("children") or [])
            out.append(s)
        return out

    t["screens"] = edit(t["screens"]) + [dict(r) for r in roots]
    return U.snapshot_from_json(t, source=f"{d['session']}:{path.name} (edited)")


class GameTree:
    """The game's pace: each frame either moves on ``delay_s`` after a click (``on_click``) or by itself
    ``after_s`` after it showed; until then the current frame keeps animating (a screen widget's visibility flips on
    every read: the tree changes, the screen does not; bench_ui_2's double clicks came out of such frames).
    ``ignore`` clicks are swallowed (the game did not take them)."""

    def __init__(self, clock: Clock, frames: list[tuple[U.Snapshot, str, float]], *, ignore: int = 0) -> None:
        self.clock = clock
        self.frames = frames  # (snapshot, "click" | "time" | "end", seconds)
        self.i = 0
        self.t_shown = clock()
        self.due: float | None = None
        self.ignore = ignore
        self.reads = 0
        self.clicks: list[tuple[int, float]] = []  # (frame index, time) of every click

    def _step(self) -> None:
        snap, how, s = self.frames[self.i]
        now = self.clock()
        if how == "time" and now - self.t_shown >= s or self.due is not None and now >= self.due:
            self.i, self.due, self.t_shown = self.i + 1, None, now

    def clicked(self) -> None:
        self.clicks.append((self.i, self.clock()))
        if self.ignore > 0:
            self.ignore -= 1
            return
        snap, how, s = self.frames[self.i]
        if how == "click" and self.due is None:
            self.due = self.clock() + s

    def snapshot(self) -> U.Snapshot:
        self._step()
        self.reads += 1
        snap = self.frames[self.i][0]
        if self.frames[self.i][1] == "end":
            return snap
        s = copy.copy(snap)
        ws = list(snap.widgets)
        k = next((j for j, w in enumerate(ws) if w.kind == "screen" and w.cls == "CTitleOverlayScreen"), None)
        if k is not None and self.reads % 2:
            from dataclasses import replace

            ws[k] = replace(ws[k], visible=not ws[k].visible)
            s.widgets = ws
            s._draw = None
        return s

    def to_window(self, x: float, y: float):
        return U.game_to_window(x, y, self.frames[self.i][0].geometry)


class GameInput(Input):
    def __init__(self, tree: GameTree, clock: Clock) -> None:
        super().__init__()
        self.tree, self.clock, self.times = tree, clock, []

    def click(self, x: float, y: float) -> None:
        super().click(x, y)
        self.times.append(self.clock())
        self.tree.clicked()


def game_nav(frames, *, ignore: int = 0, **kw: Any):
    clock = Clock()
    tree = GameTree(clock, frames, ignore=ignore)
    inp = GameInput(tree, clock)
    nav = N.Navigator2(tree, inp, clock=clock, sleep=clock.sleep, config=N.NavConfig(tree_wait_s=2.0), **kw)
    return nav, tree, inp, clock


def lobby_snapshot() -> U.Snapshot:
    """No real lobby record exists: the lobby is its DERIVED tree (the goal's done check only reads its class)."""
    return derived_snapshot(S.default_catalogue(), "CLobbyScreen", under="CMainMenuScreen", tick=9)


def test_the_bench_ui_2_records_are_the_logged_screens_and_the_derived_table_agrees():
    """BATTLE SCHOOL is CSelectPlayScreen.TrainingScreen (name, label BATTLE SCHOOL, layout tutorial_icon), PRACTICE
    is CTrainingScreen.Practice; the four Battle School buttons sit where the log saw them, and the second
    TrainingScreen click's game point (231, 311) lies in CardBattleTutorial's rect (the stray click)."""
    cat = S.default_catalogue()
    d, sp = nav_record(REAL_SELECT_PLAY)
    assert (d["tick"], d["screen"], d["role"]) == (1060, "CSelectPlayScreen", "select_play")
    assert [b["name"] for b in d["buttons"]] == ["TrainingScreen", "ArenaMode", "CardBattleMode", "AssaultMode",
                                                 "DefenseMode", "Back", "Store"]
    assert all(b["identity"] == f"CSelectPlayScreen.{b['name']}" for b in d["buttons"])
    c = cat.classify(sp)
    assert c.role == "select_play" and c.cls == "CSelectPlayScreen"
    e = next(x for x in c.spec.exits if x.meaning == "training")
    rk = cat.rank(sp, S.Catalogue.scope(sp, c.cls), e.meaning, e.derived, classes=[c.cls])
    top = next(r for r in rk.rows if r.widget is rk.best)
    assert (top.identity, top.score, top.why) == ("CSelectPlayScreen.TrainingScreen", 175,
                                                  ["name=TrainingScreen", "text=BATTLE SCHOOL", "layout=tutorial_icon"])
    assert {r.widget.name: r.identity for r in rk.rows} == {b["name"]: b["identity"] for b in d["buttons"]}
    x, y = sp.to_window(*top.widget.centre)
    assert (round(x, 1), round(y, 1)) == tuple(d["click"]["point"]) == (496.2, 628.9)  # the logged click point
    gx, gy = d["click"]["game_point"]
    assert (gx, gy) == (231.0, 311.0)

    d, tr = nav_record(REAL_TRAINING)
    assert (d["tick"], d["screen"]) == (1243, "CTrainingScreen")
    rects = {b["name"]: b["rect"] for b in d["buttons"]}
    assert rects == {"Practice": [108.5, 234.8, 245.0, 64.5], "SandboxMode": [108.5, 154.8, 245.0, 64.5],
                     "Tutorial": [158.5, 194.8, 245.0, 64.5], "CardBattleTutorial": [152.4, 273.1, 257.2, 67.7],
                     "Back": [-22.0, 321.5, 143.5, 64.5]}
    cbx, cby, cbw, cbh = rects["CardBattleTutorial"]
    assert cbx <= gx <= cbx + cbw and cby <= gy <= cby + cbh  # the second TrainingScreen click pressed it
    c = cat.classify(tr)
    rk = cat.rank(tr, S.Catalogue.scope(tr, c.cls), "practice", ("CTrainingScreen.Practice",), classes=[c.cls])
    top = next(r for r in rk.rows if r.widget is rk.best)
    assert (top.identity, top.score, top.why) == ("CTrainingScreen.Practice", 165, ["name=Practice", "text=PRACTICE"])
    assert {r.widget.name: r.identity for r in rk.rows} == {b["name"]: b["identity"] for b in d["buttons"]}
    spec = json.loads(S.SPEC_PATH.read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in spec["derived"]}
    for b in d["buttons"]:  # the derived table carries the live rects it was seen with
        assert rows[b["identity"]]["seen_in_tree"]["rect"] == b["rect"], b["name"]
    assert rows["CSelectPlayScreen.TrainingScreen"]["seen_in_tree"]["labels_matched"] == {
        "texts": ["BATTLE SCHOOL"], "sprites": ["tutorial_icon"]}

    d, tu = nav_record(REAL_TUTORIAL)
    assert d["stack"] == ["CTransitionScreen", "CGameScreen", "CGameHudScreen_Tablet", "CInGameBorders",
                          "CardBattleTutorialOverlay"] and d["top"] == "CTransitionScreen" and d["buttons"] == []
    c = cat.classify(tu)
    assert (c.role, c.unknown) == ("game", ()) and list(c.stack) == d["stack"]


def test_the_tutorial_overlays_derived_exit_is_its_quit_got_it():
    cat = S.default_catalogue()
    row = cat.derived["CardBattleTutorialOverlay.Quit"]
    assert (row.name, row.text, row.type) == ("Quit", "GOT IT!", "CFlashingButton")
    assert "CLostGameEvent" in row.evidence["handler"] and "0x10048a4cb" in row.evidence["handler"]
    assert cat.locs("tutorial_quit")[0] == S.Locator(name="^Quit$")
    assert S.Locator(name="^QuitYes$") in cat.locs("quit_yes")  # the tutorial's quit confirmation's YES
    assert cat.spec_for("CardBattleTutorialOverlay").decor and cat.spec_for("CardBattleTutorialOverlay").role == "game"


def test_menu_select_play_training_practice_one_click_per_screen_when_each_effect_arrives():
    """The game's pace (each next screen 1 s after its click, the tree animating meanwhile): exactly one click per
    screen, each followed by its effect (the stack changed); no click is ever repeated."""
    frames = [(U.load_record(REAL_MENU_FIXED), "click", 1.0), (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0),
              (nav_record(REAL_TRAINING)[1], "click", 1.0), (lobby_snapshot(), "end", 0.0)]
    nav, tree, inp, clock = game_nav(frames)
    r = nav.enter_practice()
    assert r.ok and r.why == "in the practice lobby"
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["QuickPlay", "TrainingScreen", "Practice"]
    assert [i for i, _t in tree.clicks] == [0, 1, 2]  # one click on each screen, none into the next one
    eff = [x for x in nav.rows if x["kind"] == "nav_click_effect"]
    assert [x["effect"] for x in eff] == ["screen: the stack changed"] * 3
    assert all(0.9 <= x["after_s"] <= 1.2 for x in eff)
    assert not [x for x in nav.rows if x["kind"] == "nav_click_no_effect"]
    assert abs(inp.clicks[1][0] - 496.2) < 0.1 and abs(inp.clicks[1][1] - 628.9) < 0.1  # bench_ui_2's point


def test_a_click_with_no_effect_for_3_s_is_logged_and_retried_once():
    """The game swallows the first QuickPlay click: nothing changes for 3 s -> nav_click_no_effect (the top screen
    and its buttons), then the one retry, which works."""
    frames = [(U.load_record(REAL_MENU_FIXED), "click", 1.0), (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0),
              (nav_record(REAL_TRAINING)[1], "click", 1.0), (lobby_snapshot(), "end", 0.0)]
    nav, tree, inp, clock = game_nav(frames, ignore=1)
    assert nav.enter_practice().ok
    steps = [s["widget"]["name"] for s in nav.rows if s["kind"] == "nav_step"]
    assert steps == ["QuickPlay", "QuickPlay", "TrainingScreen", "Practice"]
    no = [x for x in nav.rows if x["kind"] == "nav_click_no_effect"]
    assert len(no) == 1 and no[0]["widget"]["name"] == "QuickPlay" and no[0]["top"] == "CMainMenuScreen"
    assert no[0]["waited_s"] >= 3.0 and "QuickPlay" in {b["name"] for b in no[0]["buttons"]}
    assert inp.times[1] - inp.times[0] >= 3.0  # the retry only after the 3 s


def test_two_clicks_without_effect_stop_the_goal_never_a_third():
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED)
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    assert CAP_WHY in e.value.why and len(inp.clicks) == 2
    no = [x for x in nav.rows if x["kind"] == "nav_click_no_effect"]
    assert len(no) == 2 and all(x["top"] == "CMainMenuScreen" and len(x["buttons"]) == 16 for x in no)


def test_a_pressed_cycle_is_an_effect_and_the_same_widget_waits_for_the_screen():
    """The click shows on the widget (pressed, then released) but the screen does not change: the effect is the
    pressed cycle; the goal's next click on the same widget waits until click_effect_s after the first, is logged
    nav_click_no_effect, then sent once; never a third."""
    menu = U.load_record(REAL_MENU_FIXED)
    qp = next(i for i, w in enumerate(menu.widgets) if w.name == "QuickPlay")
    from dataclasses import replace

    def pressed(on: bool) -> U.Snapshot:
        s = copy.copy(menu)
        s.widgets = list(menu.widgets)
        s.widgets[qp] = replace(menu.widgets[qp], pressed=on)
        s._draw = None
        return s

    clock = Clock()

    class PressTree(U.RecordTree):
        def __init__(self) -> None:
            super().__init__([menu])
            self.t_click: float | None = None

        def snapshot(self):
            if self.t_click is not None and 0.0 < clock.now - self.t_click < 0.25:
                return pressed(True)
            return menu

    tree = PressTree()
    inp = Input()
    inp.click = lambda x, y: (setattr(tree, "t_click", clock.now), Input.click(inp, x, y))  # type: ignore
    nav = N.Navigator2(tree, inp, clock=clock, sleep=clock.sleep, config=N.NavConfig(tree_wait_s=2.0))
    t = []
    orig = inp.click
    inp.click = lambda x, y: (t.append(clock.now), orig(x, y))  # type: ignore
    with pytest.raises(N.NavigationStuck) as e:
        nav.enter_practice()
    assert CAP_WHY in e.value.why and len(inp.clicks) == 2
    eff = [x for x in nav.rows if x["kind"] == "nav_click_effect"]
    assert eff and eff[0]["effect"] == "widget: its pressed flag cycled" and eff[0]["after_s"] < 0.5
    assert t[1] - t[0] >= nav.cfg.click_effect_s  # the retry waited for the screen first
    no = [x for x in nav.rows if x["kind"] == "nav_click_no_effect"]
    assert "the screen did not change" in no[0]["note"]


def _tutorial_frames() -> list[U.Snapshot]:
    """bench_ui_2's tutorial match: the logged stack with the CTransitionScreen on top (real), then the same match
    without it, the overlay's DERIVED button (Quit 'GOT IT!') and the HUD's derived Quit flag added (no widget of the
    tutorial was logged)."""
    cat = S.default_catalogue()
    over = derived_buttons(cat, "CardBattleTutorialOverlay", rect_of=lambda r, i: [200, 250, 90, 30])
    hud = [b for b in derived_buttons(cat, "CGameHudScreen_Tablet", rect_of=lambda r, i: [480, 360, 24, 20])
           if b["extra"]["derived"] == "CGameHudScreen_Tablet.Quit"]
    assert [b["name"] for b in over] == ["Quit"] and [b["name"] for b in hud] == ["Quit"]
    with_t = nav_record(REAL_TUTORIAL)[1]
    without = nav_record_snap(REAL_TUTORIAL, drop=("CTransitionScreen",),
                              add={"CardBattleTutorialOverlay": over, "CGameHudScreen_Tablet": hud})
    return [with_t, without]


def test_a_tutorial_match_found_by_a_menu_goal_is_left_and_the_goal_resumes():
    """bench_ui_2 ended 'in a match (game): leave it first'. Now: no click while the transition is up; leave_match
    presses the overlay's own exit (Quit, GOT IT!), the main menu comes back, enter_practice resumes and walks
    menu -> select play -> training -> practice, one click per screen."""
    with_t, without = _tutorial_frames()
    frames = [(with_t, "time", 1.0), (without, "click", 1.0), (U.load_record(REAL_MENU_FIXED), "click", 1.0),
              (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0), (nav_record(REAL_TRAINING)[1], "click", 1.0),
              (lobby_snapshot(), "end", 0.0)]
    nav, tree, inp, clock = game_nav(frames)
    r = nav.enter_practice()
    assert r.ok and r.why == "in the practice lobby"
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert [(s["goal"], s["widget"]["name"]) for s in steps] == [
        ("leave_match", "Quit"), ("enter_practice", "QuickPlay"), ("enter_practice", "TrainingScreen"),
        ("enter_practice", "Practice")]
    assert "CardBattleTutorialOverlay.Quit" in steps[0]["why"]
    assert [i for i, _t in tree.clicks] == [1, 2, 3, 4] and inp.times[0] >= 1.0  # nothing during the transition
    um = [x for x in nav.rows if x["kind"] == "nav_unexpected_match"]
    assert len(um) == 1 and um[0]["goal"] == "enter_practice" and um[0]["role"] == "game"
    left = [x for x in nav.rows if x["kind"] == "nav_unexpected_match_left"]
    assert len(left) == 1 and left[0]["ok"] is True


def test_a_second_unexpected_match_is_the_goals_failure():
    with_t, without = _tutorial_frames()
    frames = [(without, "click", 1.0), (U.load_record(REAL_MENU_FIXED), "click", 1.0), (without, "end", 0.0)]
    nav, tree, inp, clock = game_nav(frames)
    r = nav.enter_practice()
    assert not r.ok and "again after leaving one" in r.why
    assert len([x for x in nav.rows if x["kind"] == "nav_unexpected_match"]) == 1


def test_no_click_while_a_transition_screen_is_on_the_stack():
    """bench_ui_2 tick 1368: a CTransitionScreen over the menu while its buttons are still in the tree. No click
    until it leaves; then the select play screen's BATTLE SCHOOL, once."""
    sp_t = nav_record_snap(REAL_SELECT_PLAY, roots=[{"cls": "CTransitionScreen", "top": True}])
    sp = nav_record(REAL_SELECT_PLAY)[1]
    nav0 = N.Navigator2(U.RecordTree([sp_t]), Input())
    c = nav0.cat.classify(sp_t)
    assert c.role == "select_play" and "CTransitionScreen" in c.stack
    frames = [(sp_t, "time", 2.0), (sp, "click", 1.0), (nav_record(REAL_TRAINING)[1], "end", 0.0)]
    nav, tree, inp, clock = game_nav(frames)
    assert nav.reach("training").ok
    assert [s["widget"]["name"] for s in nav.rows if s["kind"] == "nav_step"] == ["TrainingScreen"]
    assert inp.times[0] >= 2.0 and [i for i, _t in tree.clicks] == [1]
    waits = [x for x in nav.rows if x["kind"] == "nav_wait" and "CTransitionScreen on the stack" in x["why"]]
    assert len(waits) == 1 and "TrainingScreen" in waits[0]["why"]


# ======================================================================================================================
# observe-arena: records only once the screen has settled; the arena route (menu -> select play -> BATTLE ARENAS ->
# the room carousel one page right, one left -> back -> back), never a room card / enter / fee.
# observe_rooms_1 (game_data/live_sessions, git-ignored: read from the main checkout) wrote its CMainMenuScreen and
# CSelectPlayScreen records the moment each screen appeared: every button still sliding in, visible=False
# ======================================================================================================================
OBSERVE_ROOMS_1 = ROOT / "game_data" / "live_sessions" / "observe_rooms_1" / "ui"
needs_observe_rooms_1 = pytest.mark.skipif(not (OBSERVE_ROOMS_1 / "CSelectPlayScreen.json").is_file(),
                                           reason="observe_rooms_1's ui records are not on disk")


class TimedLog:
    """A session log that stamps every row with the test clock."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.rows: list[tuple[float, str, dict]] = []

    def row(self, kind: str, **kw: Any) -> None:
        self.rows.append((self.clock.now, kind, kw))

    def times(self, kind: str) -> list[float]:
        return [t for t, k, _kw in self.rows if k == kind]


@needs_observe_rooms_1
def test_the_observe_rooms_1_records_were_written_while_the_screens_slid_in():
    """The bug: CSelectPlayScreen's record holds ArenaMode / TrainingScreen / Back in the tree off the left edge and
    visible=False (tick 568, the first read of the screen); CMainMenuScreen's (tick 255) the same for QuickPlay. The
    settle rule refuses both at that moment (the first read: 0 s since the stack changed)."""
    sp = U.load_record(OBSERVE_ROOMS_1 / "CSelectPlayScreen.json")
    own = {w.name: w for w in sp.widgets if w.screen == "CSelectPlayScreen" and S.button_kind(w)}
    assert {"ArenaMode", "TrainingScreen", "Back"} <= set(own)
    assert all(not w.visible for w in own.values()) and own["ArenaMode"].rect.x < -300
    mm = U.load_record(OBSERVE_ROOMS_1 / "CMainMenuScreen.json")
    qp = next(w for w in mm.widgets if w.name == "QuickPlay")
    assert not qp.visible and qp.rect.x < -390
    for s in (sp, mm):
        nav = N.Navigator2(U.RecordTree([s]), Input(), clock=Clock(), sleep=lambda x: None)
        c = nav.cat.classify(s)
        nav._observe(nav._goal_now, s, c)
        assert nav.record_unsettled(s, c).startswith("0.00 s since the stack changed")


def test_observe_writes_the_main_menu_record_only_once_it_has_settled_then_clicks(tmp_path):
    """The real main menu animating in (observe_1 tick 465: every button in the tree, none visible) for 8 reads,
    then at rest (the fixed walker's record): the CMainMenuScreen record is the at-rest tree (its 16 buttons), written
    at least 1 s after the stack changed and with its button rects held over two reads >= 250 ms apart, and the
    QuickPlay click comes only after it."""
    clock = Clock()
    tree = SwitchingTree([U.load_record(REAL_MENU_ANIMATING), U.load_record(REAL_MENU_FIXED)], n=8)
    log = TimedLog(clock)
    nav = N.Navigator2(tree, Input(), clock=clock, sleep=clock.sleep, config=N.NavConfig(tree_wait_s=2.0),
                       log=log, record_dir=tmp_path / "ui")
    with pytest.raises(N.NavigationStuck):  # one frame at rest: the QuickPlay click moves nothing
        nav.observe()
    d = json.loads((tmp_path / "ui" / "CMainMenuScreen.json").read_text(encoding="utf-8"))
    rest = json.loads(REAL_MENU_FIXED.read_text(encoding="utf-8"))
    assert d["tick"] == rest["tick"] and d["settled"] is True and len(d["buttons"]) == 16
    assert d["settle"]["since_change_s"] >= 1.0 and d["settle"]["rects_held_s"] >= 0.25
    assert d["settle"]["reads"] >= 2
    t_rec, t_click = log.times("nav_ui_record")[0], log.times("nav_step")[0]
    assert t_rec <= t_click and t_rec >= 2.0  # 8 animating reads at 0.25 s, then the at-rest frame held
    waits = [kw["why"] for _t, k, kw in log.rows if k == "nav_wait"]
    assert any("CMainMenuScreen settling before its record" in w for w in waits)


def test_a_moving_button_holds_the_record_until_its_rect_holds(tmp_path):
    """A derived CTrainingScreen whose Practice button slides for its first reads (no walker bytes: the record step
    completes without a file): the record step, and so the walk's first click, waits until the rect has held over
    two reads 250 ms apart and 1 s has passed since the screen appeared."""
    cat = S.default_catalogue()
    xs = [10, 40, 70, 100, 130, 130, 130, 130, 130, 130, 130, 130]
    snaps = [derived_snapshot(cat, "CTrainingScreen", under="CMainMenuScreen", tick=i,
                              rect_of=lambda r, j, x=x: [x, 200, 36, 20] if r.name == "Practice" else
                              [4 + j * 40, 300, 36, 20])
             for i, x in enumerate(xs)]

    class PerRead(U.FakeUITree):
        def snapshot(self):
            s = super().snapshot()
            self.cursor = min(self.cursor + 1, len(self.snapshots) - 1)
            return s

    clock = Clock()
    log = TimedLog(clock)
    nav = N.Navigator2(PerRead(snaps, geometry=GEOM), Input(), clock=clock, sleep=clock.sleep,
                       config=N.NavConfig(tree_wait_s=2.0), log=log, record_dir=tmp_path / "ui")
    with pytest.raises(N.NavigationStuck):  # the walk starts on the main menu: training is not it
        nav.observe()
    rec = [kw for _t, k, kw in log.rows if k == "nav_observe_record"]
    assert rec and rec[0]["key"] == "CTrainingScreen" and rec[0]["settled"] is True and rec[0]["path"] is None
    t_rec = log.times("nav_observe_record")[0]
    assert t_rec >= 1.0 + 0.25  # the last move at the 5th read (1.0 s), held 0.25 s after it
    assert not (tmp_path / "ui").exists()  # a derived tree is never written as a real record


# ---- the arena route: the REAL carousel (observe_rooms_3; observe_rooms_2's cut tree) -------------------------------
#: the real window geometry (the fixed walker's main menu)
REAL_GEOM = U.load_record(REAL_MENU_FIXED).geometry
#: observe_rooms_3's CRoomSelectScreen record (tick 781, layout 3: per-glyph texts folded, the cap keeps buttons):
#: every button of the screen. Back / Leaderboard, CDeck's PrevCard / NextCard (NextCard disabled: the view at the
#: carousel's right end), nine cards RoomYellow .. RoomMOAB_Club 190 apart, the last two in view
REAL_ROOMS = FIX / "real_room_select.json"
#: observe_rooms_2's record (tick 783, layout 2): the 1024-record cap cut it after three cards, Back among the cut
REAL_ROOMS_CUT = FIX / "real_room_select_cut.json"
#: observe_rooms_3's enter buttons in card order (the server's rooms that day)
ROOMS_3 = ["RoomYellow", "RoomYellow_Club", "RoomWhite", "RoomLead_Club", "RoomRainbow", "RoomCeramic",
           "RoomCeramic_Club", "RoomMOAB", "RoomMOAB_Club"]
#: the cards' spacing (CRoomScrollerItem x -1264, -1074, ..., 256) and the records' card index: the last card is
#: centred (x 256) at the right end, so the first is at x 256 at index 0 and both records are at index 8
CARD_STEP = 190.0
LAST = 8


def carousel_at(index: int, *, path: Path = REAL_ROOMS, back: bool = False, label: str | None = None) -> U.Snapshot:
    """A REAL carousel record (``path``) some page turns later: at card ``index`` (the records are at :data:`LAST`)
    every widget of every CRoomScrollerItem moved by ``(LAST - index) * CARD_STEP`` (CDeck scrolls its cards, nothing
    else); a card whose centre is in the view: its subtree visible / on screen and its buttons enabled, else none of
    them (the records' off-view cards; the one simplification: an in-view card's hidden flip side shows too);
    PrevCard enabled iff ``index > 0``, NextCard iff ``index < LAST`` (CDeck::Process, its alpha 220 / 100).
    ``back``: the cut record with its Back added and the truncation flag cleared (the walker without its cap);
    ``label``: the Yellow card's 'Entry Cost' label replaced (CreateCardEntryCost's other literals)."""
    from dataclasses import replace

    s = U.load_record(path)
    x0, _y0, x1, _y1 = S.view_bounds(s)
    dx = (LAST - index) * CARD_STEP
    cards = [w for w in s.widgets if w.cls == "CRoomScrollerItem"]
    out = []
    for w in s.widgets:
        card = next((k for k in cards if w is k or w.under(k)), None)
        if card is not None:
            seen = x0 <= card.rect.x + dx <= x1
            ex = dict(w.extra, onscreen=seen)  # the walker's on-screen flag follows the card
            if w.button:
                ex["grey"] = not seen
            w = replace(w, rect=U.Rect(w.rect.x + dx, w.rect.y, w.rect.w, w.rect.h), visible=seen,
                        enabled=seen if w.button else w.enabled, extra=ex)
            if label is not None and w.text == "Entry Cost" and "RoomYellow" in w.path:
                w = replace(w, text=label)
        elif w.name in ("PrevCard", "NextCard"):
            on = index > 0 if w.name == "PrevCard" else index < LAST
            w = replace(w, enabled=on, extra=dict(w.extra, grey=not on, rgba=(255, 255, 255, 220 if on else 100)))
        out.append(w)
    if back:
        scr = next(w for w in out if w.kind == "screen" and w.cls == "CRoomSelectScreen")
        out.append(U.Widget(path=scr.path + ("Back",), cls="CFlashingButton", name="Back",
                            rect=U.Rect(-19.8, 321.8, 143.5, 64.5), visible=True, enabled=True, depth=scr.depth + 1,
                            index=len(out), parent=scr.index, screen="CRoomSelectScreen", touch=True, button=True,
                            screen_index=scr.index))
    snap = copy.copy(s)
    snap.widgets, snap._draw = out, None
    if back:
        snap.flags = 0
    return snap


class CarouselGame:
    """The game around a real carousel record (``path``). ``before``: frames shown first, each moving on 0.5 s after
    any click (the real menu, select play); then the carousel at ``index``: a press inside an enabled PrevCard /
    NextCard's rect (the click's game point) turns one card 0.2 s later; a press of a widget named in ``on_press``
    shows those frames (``(snapshot, "click" | "time" | "end", s)``: on after a click / by itself after ``s``); any
    other press does nothing. ``back_delay``: (the cut record) the untruncated tree, Back in it, that long after the
    first page turn."""

    def __init__(self, clock: Clock, *, before: list[U.Snapshot] = (), index: int = LAST, path: Path = REAL_ROOMS,
                 on_press: dict[str, list] | None = None, label: str | None = None,
                 back_delay: float | None = None) -> None:
        self.clock, self.before, self.index, self.label, self.path = clock, list(before), index, label, path
        self.on_press = on_press or {}
        self.back_delay, self.back_t = back_delay, None
        self.i = 0
        self.after: list | None = None
        self.j = 0
        self.t_shown = clock()
        self.due: tuple[float, Any] | None = None
        self.presses: list[tuple[str, int]] = []  # (the pressed widget's name, the carousel index)
        self._cache: dict[tuple, U.Snapshot] = {}

    def _step(self) -> None:
        now = self.clock()
        if self.due is not None and now >= self.due[0]:
            fn, self.due = self.due[1], None
            fn()
            self.t_shown = now
        if self.after is not None:
            _snap, how, s = self.after[self.j]
            if how == "time" and now - self.t_shown >= s and self.j < len(self.after) - 1:
                self.j, self.t_shown = self.j + 1, now

    def carousel(self) -> U.Snapshot:
        back = self.back_t is not None and self.clock() >= self.back_t
        k = (self.index, back)
        if k not in self._cache:
            self._cache[k] = carousel_at(self.index, path=self.path, back=back, label=self.label)
        return self._cache[k]

    def snapshot(self) -> U.Snapshot:
        self._step()
        if self.i < len(self.before):
            return self.before[self.i]
        if self.after is not None:
            return self.after[self.j][0]
        return self.carousel()

    def to_window(self, x: float, y: float):
        return U.game_to_window(x, y, self.snapshot().geometry)

    def _later(self, s: float, fn) -> None:
        if self.due is None:
            self.due = (self.clock() + s, fn)

    def press(self, x: float, y: float) -> None:
        s = self.snapshot()
        if self.i < len(self.before):
            self.presses.append((f"before:{s.top}", -1))
            self._later(0.5, lambda: setattr(self, "i", self.i + 1))
            return
        if self.after is not None:
            _snap, how, d = self.after[self.j]
            self.presses.append(("after", self.j))
            if how == "click" and self.j < len(self.after) - 1:
                self._later(d, lambda: setattr(self, "j", self.j + 1))
            return
        gx, gy = U.window_to_game(x, y, s.geometry)
        hits = [w for w in s.widgets if w.button and w.visible and w.enabled and w.rect.contains(gx, gy)]
        w = max(hits, key=lambda h: h.depth) if hits else None
        name = w.name if w is not None else ""
        self.presses.append((name, self.index))
        if name in ("PrevCard", "NextCard"):
            step = -1 if name == "PrevCard" else 1
            self._later(0.2, lambda: setattr(self, "index", max(0, min(LAST, self.index + step))))
            if self.back_delay is not None and self.back_t is None:
                self.back_t = self.clock() + self.back_delay
        elif name in self.on_press:
            frames = self.on_press[name]
            self._later(0.5, lambda: (setattr(self, "after", frames), setattr(self, "j", 0)))


class CarouselInput(Input):
    def __init__(self, game: CarouselGame) -> None:
        super().__init__()
        self.game = game

    def click(self, x: float, y: float) -> None:
        super().click(x, y)
        self.game.press(x, y)


def carousel_nav(game: CarouselGame, **kw: Any):
    clock = game.clock
    nav = N.Navigator2(game, CarouselInput(game), clock=clock, sleep=clock.sleep,
                       config=kw.pop("cfg", None) or N.NavConfig(tree_wait_s=2.0), **kw)
    return nav


def matchmaking_snapshot() -> U.Snapshot:
    return derived_snapshot(S.default_catalogue(), "CLiNKMatchmakingScreen", under="CMainMenuScreen", tick=9)


def menus_before() -> list[U.Snapshot]:
    return [U.load_record(REAL_MENU_FIXED), nav_record(REAL_SELECT_PLAY)[1]]


def test_the_real_room_select_record_is_observe_rooms_3s_carousel():
    """observe_rooms_3's record: Back (BACK) and Leaderboard (WEEKLY COMPETITION), no Upgrades / Deck; the named
    chevrons (CDeck's PrevCard / NextCard, NextCard disabled at the right end, alpha 220 / 100); nine cards with their
    named enter buttons (RoomYellow 'Entry Cost' 5 .. RoomMOAB_Club 10,000), the last two in view and enabled, the
    rest off the view to the left; its cap cut sprites only, no button."""
    d = json.loads(REAL_ROOMS.read_text(encoding="utf-8"))
    assert d["real"] is True and d["format"] == U.RECORD_FORMAT and d["session"].endswith("observe_rooms_3")
    s = U.load_record(REAL_ROOMS)
    assert (s.tick, s.top) == (781, "CMainMenuScreen") and s.truncated and s.cut_buttons == 0
    assert not N.buttons_cut(s) and N.buttons_cut(U.load_record(REAL_ROOMS_CUT))
    own = {w.name: w for w in s.widgets if w.button and w.screen == "CRoomSelectScreen"}
    assert own["Back"].cls == own["Leaderboard"].cls == "CFlashingButton"
    assert tuple(round(v, 1) for v in own["Back"].rect) == (-19.8, 321.8, 143.5, 64.5)
    assert "Upgrades" not in own and "Deck" not in own
    prev, nxt = own["PrevCard"], own["NextCard"]
    assert (prev.cls, tuple(round(v, 1) for v in prev.rect), prev.enabled) == (
        "CSpriteButton", (-14.0, 158.6, 38.0, 66.8), True)
    assert (nxt.cls, tuple(round(v, 1) for v in nxt.rect), nxt.enabled) == (
        "CSpriteButton", (488.0, 158.6, 38.0, 66.8), False)
    assert prev.extra["sprite"] == nxt.extra["sprite"] == "scroll_arrow_shared"
    # CDeck::Process's alpha: 220 enabled, 100 disabled (0x1006794fe / 0x1006794f5)
    assert (prev.extra["rgba"][3], prev.extra["grey"], nxt.extra["rgba"][3], nxt.extra["grey"]) == (220, False, 100,
                                                                                                    True)
    assert prev.path[-2] == "CDeck" and nxt.path[-2] == "CDeck"
    assert [round(w.rect.x) for w in s.widgets if w.cls == "CRoomScrollerItem"] == [-1264 + 190 * k for k in range(9)]
    enters = [w for w in s.widgets if w.button and re.fullmatch(r"Room\w+", w.name)]
    assert [w.name for w in enters] == ROOMS_3
    assert all(w.extra["sprite"] == ("golden_unlock_button_large" if w.name.endswith("_Club") else
                                     "unlock_button_large") for w in enters)
    assert [w.name for w in enters if w.visible and w.enabled] == ["RoomMOAB", "RoomMOAB_Club"]
    assert {w.name for w in s.widgets if w.button and w.name.startswith("Help")} == {
        "Help" + n[4:] for n in ROOMS_3}
    cut = U.load_record(REAL_ROOMS_CUT)  # observe_rooms_2: three cards, no Back
    assert cut.truncated and not any(w.name == "Back" for w in cut.widgets)
    assert [w.name for w in cut.widgets if w.button and w.name.startswith("Room")] == ROOMS_3[:2]


def test_the_room_rows_are_the_binarys_names_room_help_watchad_and_cdecks_chevrons():
    cat = S.default_catalogue()
    room, ad, hlp = (cat.derived[f"CRoomSelectScreen.{x}"] for x in ("Room", "Room_WATCHAD", "Help"))
    assert room.name is None and room.name_pattern and room.evidence["construct"] == "0x1000d0d87"
    assert "Room%s" in room.evidence["name"] and "0x1000c98ed" in room.evidence["name"]
    assert "0x1000cc8e6" in room.evidence["handler"] and "GoToMatchMakingScreen" in room.evidence["handler"]
    assert ad.evidence["construct"] == "0x1000d11b1" and "%s_WATCHAD" in ad.evidence["name"]
    assert hlp.name_prefix == "Help" and hlp.evidence["construct"] == "0x1000d24c1" and "FlipCard" in hlp.opens
    pat = re.compile(room.name_pattern)
    assert all(pat.search(n) for n in ROOMS_3) and not pat.search("RoomYellow_WATCHAD")
    assert re.search(ad.name_pattern, "RoomYellow_WATCHAD") and not re.search(ad.name_pattern, "RoomYellow")
    assert not any(r.id.startswith("CRoomSelectScreen.unnamed@") for r in cat.derived.values())
    on = {r.id for r in cat.derived_on("CRoomSelectScreen")}
    assert {"CDeck.PrevCard", "CDeck.NextCard", "CRoomSelectScreen.Room", "CRoomSelectScreen.Back"} <= on
    assert "CRoomSelectScreen.Upgrades" not in on and "CRoomSelectScreen.Deck" not in on  # not on this screen
    assert cat.derived["CDeck.PrevCard"].sprites == ("scroll_arrow_shared",)
    assert "clampi" in cat.derived["CDeck.NextCard"].evidence["handler"]
    assert cat.by_id("room_select").exits[0].derived == ("CRoomSelectScreen.Room",)
    s = U.load_record(REAL_ROOMS)  # the real tree's buttons take those identities
    ws = S.Catalogue.scope(s, "CRoomSelectScreen")
    rk = cat.rank(s, ws, "room_enter", ("CRoomSelectScreen.Room",), classes=["CRoomSelectScreen"])
    ids = {r.widget.name: r.identity for r in rk.rows}
    assert ids["RoomMOAB"] == ids["RoomMOAB_Club"] == "CRoomSelectScreen.Room"
    assert ids["PrevCard"] == "CDeck.PrevCard" and ids["Back"] == "CRoomSelectScreen.Back"
    assert ids["HelpMOAB"] == "CRoomSelectScreen.Help" and ids["Leaderboard"] == "CRoomSelectScreen.Leaderboard"


def test_the_chevrons_are_found_by_name_with_their_enabled_flags():
    s = U.load_record(REAL_ROOMS)
    nav = N.Navigator2(U.RecordTree([s]), Input())
    c = nav.cat.classify(s)
    assert (c.role, c.cls) == ("room_select", "CRoomSelectScreen")
    left, rl = nav.room_chevron(s, c, "left")
    right, rr = nav.room_chevron(s, c, "right")
    assert left is not None and left.name == "PrevCard" and (rl["state"], rl["row"]) == ("ready", "CDeck.PrevCard")
    assert right is None and rr["state"] == "end" and "NextCard is disabled" in rr["why"]
    assert nav.room_click_refused(s, c, left) is None  # a chevron: never refused
    s0 = carousel_at(0)  # eight page turns later: the first card centred, PrevCard disabled
    left, rl = nav.room_chevron(s0, c, "left")
    right, rr = nav.room_chevron(s0, c, "right")
    assert left is None and rl["state"] == "end" and right is not None and right.name == "NextCard"
    rows = [r for r in nav.rows if r["kind"] == "nav_chevron"]
    assert {r["state"] for r in rows} == {"ready", "end"}


def test_the_yellow_cards_enter_button_is_refused_outside_enter_arena_allowed_inside_for_the_chosen_room_only():
    s = carousel_at(1)  # the first view: RoomYellow the left card, visible, enabled
    nav = N.Navigator2(U.RecordTree([s]), Input())
    c = nav.cat.classify(s)
    by = {w.name: w for w in s.widgets if w.button}
    yellow, club = by["RoomYellow"], by["RoomYellow_Club"]
    assert yellow.visible and yellow.enabled and S.in_view(yellow, S.view_bounds(s))
    for w in (yellow, club, by["HelpYellow"], by["RoomWhite"]):  # every other goal: never a card's button
        assert nav.room_click_refused(s, c, w) == "inside a room card"
    assert nav.room_click_refused(s, c, yellow, allow=("RoomYellow",)) is None
    assert nav.room_click_refused(s, c, yellow, allow=("RoomWhite",)) == "inside a room card"
    assert "club room" in nav.room_click_refused(s, c, club, allow=("RoomYellow_Club",))
    assert nav.room_click_refused(s, c, club, allow=("RoomYellow",)) == "inside a room card"
    assert nav.room_click_refused(s, c, by["HelpYellow"], allow=("RoomYellow",)) == "inside a room card"
    assert nav.room_click_refused(s, c, by["Back"], allow=("RoomYellow",)) is None
    w, rec = nav.room_enter_button(s, c, "RoomYellow")
    assert w is yellow and rec["state"] == "ready" and rec["labels"] == ["Entry Cost"]
    assert "5" in rec["card_texts"]  # the fee digits sit deeper in the card (CreateCardEntryCost's value display)
    assert rec["rooms"] == sorted(ROOMS_3) and "PRIZE" in rec["card_texts"] and "FREE POWERUPS" in rec["card_texts"]
    w, rec = nav.room_enter_button(U.load_record(REAL_ROOMS), c, "RoomYellow")  # the record: off to the left
    assert rec["state"] == "left" and rec["x"] == -1264.0
    w, rec = nav.room_enter_button(U.load_record(REAL_ROOMS), c, "RoomMOAB")  # the record's own left card
    assert rec["state"] == "ready" and rec["labels"] == ["Entry Cost"] and "10,000" in rec["card_texts"]
    # the medallions short of the fee: the same card's label is 'Get More' (the press would open the store)
    g = carousel_at(1, label="Get More")
    gy = next(x for x in g.widgets if x.name == "RoomYellow")
    assert "Get More" in nav.room_click_refused(g, c, gy, allow=("RoomYellow",))
    assert nav.room_enter_button(g, c, "RoomYellow")[1]["state"] == "refused"


def test_room_button_names_from_the_owners_room_names():
    assert N.room_button_name("Yellow Stadium") == "RoomYellow"
    assert N.room_button_name("Yellow") == "RoomYellow"
    assert N.room_button_name("zomg") == "RoomZOMG" and N.room_button_name("BFB Arena") == "RoomBFB"
    assert N.room_button_name("RoomLead") == "RoomLead" and N.room_button_name("Ceramic Room") == "RoomCeramic"
    assert N.room_button_name("moab") == "RoomMOAB" and N.room_button_name("Rainbow") == "RoomRainbow"
    # every non-club enter button of the real carousel is reached from its room's plain name
    assert [N.room_button_name(n[4:]) for n in ROOMS_3 if not n.endswith("_Club")] == [
        n for n in ROOMS_3 if not n.endswith("_Club")]
    for bad in ("Yellow Club", "RoomYellow_Club", "ZOMG_Club", "RoomYellow_WATCHAD", "two words!"):
        with pytest.raises(ValueError):
            N.room_button_name(bad)
    nav = N.Navigator2(U.RecordTree([U.load_record(REAL_ROOMS)]), Input())
    with pytest.raises(ValueError):
        nav.enter_arena("Yellow Club")


def test_enter_arena_pages_left_to_the_yellow_card_and_presses_room_yellow_only():
    """From the real menu: QuickPlay, ArenaMode, then observe_rooms_3's carousel at its right end: RoomYellow is off
    the view to the left, so PrevCard seven times (one card each; the target card moves each time) until the Yellow
    card is the left card of the first view (e10_match1: '7 LEFT clicks to the first'), then RoomYellow (in view,
    enabled, 'Entry Cost'); matchmaking, the lobby. Never NextCard, never a club card, never RoomMOAB in view first."""
    clock = Clock()
    game = CarouselGame(clock, before=menus_before(),
                        on_press={"RoomYellow": [(matchmaking_snapshot(), "time", 3.0), (lobby_snapshot(), "end", 0)]})
    log = TimedLog(clock)
    nav = carousel_nav(game, log=log)
    r = nav.enter_arena("Yellow Stadium")
    assert r.ok and r.why == "in the Yellow Stadium lobby (RoomYellow)", r
    assert r.detail["page_turns"] == 7 and r.detail["entered"] == 1 and r.detail["button"] == "RoomYellow"
    names = [p[0] for p in game.presses]
    assert names == ["before:CMainMenuScreen", "before:CMainMenuScreen"] + ["PrevCard"] * 7 + ["RoomYellow"]
    assert [p[1] for p in game.presses[2:]] == [8, 7, 6, 5, 4, 3, 2, 1]
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["QuickPlay", "ArenaMode"] + ["PrevCard"] * 7 + ["RoomYellow"]
    assert "its enter button RoomYellow" in steps[-1]["why"] and steps[-1]["detail"]["labels"] == ["Entry Cost"]
    eff = [x["effect"] for x in nav.rows if x["kind"] == "nav_click_effect" and x["widget"] == "PrevCard"]
    # each turn's effect: the target card moved (or a flag flipped: NextCard enabled, a card into the view)
    assert len(eff) == 7 and all(e.startswith("content: ") for e in eff)
    assert not [x for x in nav.rows if x["kind"] in ("nav_click_no_effect", "nav_stuck")]
    targets = [x for x in nav.rows if x["kind"] == "nav_room_target"]
    assert targets[0]["state"] == "left" and targets[-1]["state"] == "ready"


def test_enter_arena_presses_the_record_s_own_moab_card_without_paging_never_its_club_twin():
    clock = Clock()
    game = CarouselGame(clock, on_press={"RoomMOAB": [(matchmaking_snapshot(), "time", 2.0),
                                                      (lobby_snapshot(), "end", 0)]})
    nav = carousel_nav(game)
    r = nav.enter_arena("MOAB")
    assert r.ok and r.detail["page_turns"] == 0 and [p[0] for p in game.presses] == ["RoomMOAB"]


def test_enter_arena_fails_for_a_room_the_untruncated_carousel_does_not_hold():
    """observe_rooms_3 holds every button (no ZOMG room that day): no sweep, no press, the rooms it has listed."""
    clock = Clock()
    game = CarouselGame(clock)
    nav = carousel_nav(game)
    r = nav.enter_arena("ZOMG")
    assert not r.ok and r.why.startswith("no RoomZOMG on the room carousel") and "RoomYellow" in r.why, r
    assert game.presses == []


def test_enter_arena_declines_the_ad_prompt_the_press_may_raise():
    """ShowVideoPrompt: a CConfirmationScreen (FREE MEDALLIONS, id VideoMedallions) after the press; its
    ConfirmNoVideoMedallions is the binary's decline (GoToMatchMakingScreen(true)), never its YES (an ad)."""
    prompt = U.snapshot_from_json({"tick": 20, "screens": [{"cls": "CMainMenuScreen", "widgets": [], "children": [
        {"cls": "CConfirmationScreen", "popup": True, "widgets": [
            {"cls": "CFlashingButton", "name": "ConfirmYesVideoMedallions", "button": True, "rect": [300, 250, 90, 40]},
            {"cls": "CFlashingButton", "name": "ConfirmNoVideoMedallions", "button": True,
             "rect": [120, 250, 90, 40]}]}]}]}, geometry=REAL_GEOM, source="derived:CConfirmationScreen")
    clock = Clock()
    game = CarouselGame(clock, index=1, on_press={"RoomYellow": [
        (prompt, "click", 0.5), (matchmaking_snapshot(), "time", 2.0), (lobby_snapshot(), "end", 0)]})
    nav = carousel_nav(game)
    r = nav.enter_arena("Yellow")
    assert r.ok and r.detail["declined"] == 1 and r.detail["page_turns"] == 0
    steps = [s["widget"]["name"] for s in nav.rows if s["kind"] == "nav_step"]
    assert steps == ["RoomYellow", "ConfirmNoVideoMedallions"]


def test_enter_arena_never_presses_a_get_more_room():
    """The medallions short of the fee: the Yellow card's label is 'Get More' (CreateCardEntryCost); the press would
    open the store: enter_arena pages to it and stops without pressing it."""
    clock = Clock()
    game = CarouselGame(clock, index=2, label="Get More", on_press={"RoomYellow": [(lobby_snapshot(), "end", 0)]})
    nav = carousel_nav(game)
    r = nav.enter_arena("Yellow Stadium")
    assert not r.ok and "Get More" in r.why
    assert [p[0] for p in game.presses] == ["PrevCard"]  # index 2 -> 1: the Yellow card in view, refused


def test_enter_arena_sweeps_a_cut_tree_for_a_room_it_does_not_hold():
    """observe_rooms_2's cut tree (layout 2: buttons may be cut) does not hold RoomZOMG: a sweep left to PrevCard's
    end (disabled at the first card), then right to NextCard's end, then the goal fails; nothing but the two chevrons
    is pressed."""
    clock = Clock()
    game = CarouselGame(clock, index=5, path=REAL_ROOMS_CUT)
    nav = carousel_nav(game)
    r = nav.enter_arena("ZOMG")
    assert not r.ok and "no RoomZOMG in the truncated tree after both ends" in r.why, r
    assert [p[0] for p in game.presses] == ["PrevCard"] * 5 + ["NextCard"] * 8
    assert r.detail["ends"] == ["left", "right"] and r.detail["entered"] == 0
    assert [x["side"] for x in nav.rows if x["kind"] == "nav_room_sweep_end"] == ["left", "right"]


def test_a_cut_room_screen_without_back_is_read_again_then_stuck():
    """observe_rooms_2: the room screen's Back cut by the record cap, the observe walk stuck after exit_wait_s. Now a
    cut tree is read again for truncated_wait_s ("truncated: Back may be cut"), then the stop, no click. The
    untruncated observe_rooms_3 tree has its Back: reach select play presses it at once."""
    nav, tree, inp, clock = real_nav(REAL_ROOMS_CUT)
    with pytest.raises(N.NavigationStuck) as e:
        nav.reach("select_play")
    assert "truncated: Back may be cut" in e.value.why and inp.clicks == []
    assert clock.now >= nav.cfg.truncated_wait_s > nav.cfg.exit_wait_s
    rows = [r for r in nav.rows if r["kind"] == "nav_truncated_wait"]
    assert rows and rows[0]["missing"] == ["Back"] and rows[0]["why"] == "truncated: Back may be cut"
    assert "CRoomSelectScreen" in rows[0]["screens"]
    nav, tree, inp, clock = real_nav(REAL_ROOMS)
    with pytest.raises(N.NavigationStuck):  # the record stays: the Back click changes nothing, the cap stops it
        nav.reach("select_play")
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert steps[0]["widget"]["name"] == "Back" and steps[0]["ranking"]["ranking"][0]["identity"] == (
        "CRoomSelectScreen.Back")
    assert not [r for r in nav.rows if r["kind"] == "nav_truncated_wait"]


def test_the_arena_route_on_observe_rooms_3_skips_the_right_end_pages_left_and_goes_back(tmp_path):
    """The observe walk over observe_rooms_3's carousel (observe_rooms_3 itself skipped both page turns: the old
    unnamed-chevron rule): NextCard disabled (the right end): that page turn and its record skipped at once;
    PrevCard: one card left (index 8 -> 7), recorded; Back, select play's Back, the menu. No click into a card."""
    clock = Clock()
    log = TimedLog(clock)
    game = CarouselGame(clock, before=menus_before(), on_press={"Back": [
        (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0), (U.load_record(REAL_MENU_FIXED), "end", 0)]})
    nav = carousel_nav(game, log=log, record_dir=tmp_path / "ui")
    r = nav.observe("arena")
    assert r.ok and "1 step(s) skipped" in r.why, r
    assert [s["step"] for s in r.detail["skipped"]] == ["chevron right"]
    assert r.detail["skipped"][0]["skipped"] == ["chevron right", "record page_right_1"]
    assert "NextCard is disabled" in r.detail["skipped"][0]["why"]
    assert [p[0] for p in game.presses] == ["before:CMainMenuScreen", "before:CMainMenuScreen", "PrevCard", "Back",
                                            "after"]
    assert [p[1] for p in game.presses if p[0] == "PrevCard"] == [8]
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert steps[2]["detail"]["chevron"]["name"] == "PrevCard" and steps[3]["widget"]["name"] == "Back"
    assert [v["key"] for v in r.detail["views"]] == ["CRoomSelectScreen", "CRoomSelectScreen_page_left_1"]
    assert not [x for x in nav.rows if x["kind"] in ("nav_stuck", "nav_truncated_wait")]


def test_the_arena_route_on_the_cut_tree_waits_for_the_cut_back(tmp_path):
    """observe_rooms_2's cut tree: Back missing, the walk reads again ('truncated: Back may be cut') until the
    untruncated tree shows it 6 s after the page turn (past exit_wait_s, within truncated_wait_s), then Back."""
    clock = Clock()
    log = TimedLog(clock)
    game = CarouselGame(clock, before=menus_before(), path=REAL_ROOMS_CUT, back_delay=6.0, on_press={"Back": [
        (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0), (U.load_record(REAL_MENU_FIXED), "end", 0)]})
    nav = carousel_nav(game, log=log, record_dir=tmp_path / "ui")
    r = nav.observe("arena")
    assert r.ok and "1 step(s) skipped" in r.why, r
    assert [p[0] for p in game.presses] == ["before:CMainMenuScreen", "before:CMainMenuScreen", "PrevCard", "Back",
                                            "after"]
    trunc = [kw for _t, k, kw in log.rows if k == "nav_truncated_wait"]
    assert trunc and trunc[0]["why"] == "truncated: Back may be cut"
    t_back = log.times("nav_step")[3]
    assert t_back - log.times("nav_step")[2] >= 6.0  # Back clicked only once the tree showed it
    assert not [x for x in nav.rows if x["kind"] == "nav_stuck"]


def carousel_snapshot(*, chevrons: bool = True, extra: list[dict] = (), popup: dict | None = None,
                      tick: int = 1) -> U.Snapshot:
    """A DERIVED CRoomSelectScreen for the cases no real record holds (a popup over the carousel): the screen's named
    derived rows (Back / Leaderboard) and, as observe_rooms_3's real tree has them, a CDeck with
    PrevCard / NextCard (``chevrons``) and three CRoomScrollerItem cards with their RoomX / HelpX buttons. Positions
    and the rooms after Yellow are invented."""
    cat = S.default_catalogue()
    named = [r for r in cat.derived_on("CRoomSelectScreen") if r.screen == "CRoomSelectScreen" and r.name]
    btns = [{"cls": r.type, "name": r.name, "button": True, "rect": [40 + i * 70, 340, 60, 30]}
            for i, r in enumerate(named)]
    cards = []
    for i, room in enumerate(("Yellow", "Yellow_Club", "White")):
        x = 66 + i * 190
        cards.append({"cls": "CRoomScrollerItem", "button": False, "rect": [x, 192, 0, 0], "children": [
            {"cls": "CFlipCard", "button": False, "rect": [x - 95, 61, 190, 262], "children": [
                {"cls": "CSpriteChangeButton", "name": f"Help{room}", "button": True, "rect": [x + 50, 135, 24, 26],
                 "extra": {"sprite": "blue_info_icon"}},
                {"cls": "CSpriteChangeButton", "name": f"Room{room}", "button": True, "rect": [x - 73, 196, 147, 48],
                 "extra": {"sprite": "unlock_button_large"},
                 "children": [{"cls": "CTextObject", "text": "Entry Cost", "button": False,
                               "rect": [x, 202, 0, 0]}]}]}]})
    deck = {"cls": "CDeck", "button": False, "rect": [-85.3, 0, 682.7, 384], "children": (
        [{"cls": "CSpriteButton", "name": "PrevCard", "button": True, "rect": [-14, 158.6, 38, 66.8],
          "extra": {"sprite": "scroll_arrow_shared"}},
         {"cls": "CSpriteButton", "name": "NextCard", "button": True, "rect": [488, 158.6, 38, 66.8],
          "extra": {"sprite": "scroll_arrow_shared"}}] if chevrons else []) + cards}
    room = {"cls": "CRoomSelectScreen", "widgets": btns + [deck] + list(extra)}
    kids = [room] + ([popup] if popup else [])
    return U.snapshot_from_json({"tick": tick, "screens": [{"cls": "CMainMenuScreen", "widgets": [],
                                                            "children": kids}]},
                                geometry=REAL_GEOM, source="derived:CRoomSelectScreen")


def _arena_frames(*, after_arena: U.Snapshot):
    """menu (real, fixed walker) -> select play (real, bench_ui_2's logged screen) -> ``after_arena``."""
    menu, sp = U.load_record(REAL_MENU_FIXED), nav_record(REAL_SELECT_PLAY)[1]
    return [(menu, "click", 1.0), (sp, "click", 1.0), (after_arena, "end", 0.0)]


def test_the_arena_route_stops_at_once_on_an_online_screen(tmp_path):
    """Belt and braces: a matchmaking screen after the ArenaMode click (never expected) ends the walk without a
    click on it (the bench then quits the game)."""
    mm = derived_snapshot(S.default_catalogue(), "CLiNKMatchmakingScreen", under="CMainMenuScreen", tick=9)
    clock = Clock()
    tree = GameTree(clock, _arena_frames(after_arena=mm))
    inp = GameInput(tree, clock)
    nav = N.Navigator2(tree, inp, clock=clock, sleep=clock.sleep, config=N.NavConfig(tree_wait_s=2.0),
                       record_dir=tmp_path / "ui")
    r = nav.observe("arena")
    assert not r.ok and r.why.startswith("observe: an online screen (matchmaking")
    assert [i for i, _t in tree.clicks] == [0, 1]


def test_a_popup_over_the_carousel_is_closed_only_by_its_derived_close(tmp_path):
    """CRuleSetPopup over the carousel: closed by its derived Continue (identity CRuleSetPopup.Continue), then the
    walk goes on to the chevrons (PrevCard / NextCard by name); an unknown popup whose only button says OK (a word, no
    derived identity) is never clicked: the walk stops."""
    cat = S.default_catalogue()
    rules = {"cls": "CRuleSetPopup", "popup": True,
             "widgets": derived_buttons(cat, "CRuleSetPopup", rect_of=lambda r, i: [200 + i * 70, 260, 60, 24])}
    over = carousel_snapshot(popup=rules, tick=10)
    frames = [(U.load_record(REAL_MENU_FIXED), "click", 1.0), (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0),
              (over, "click", 1.0), (carousel_snapshot(tick=11), "end", 0.0)]
    clock = Clock()
    tree = GameTree(clock, frames)
    nav = N.Navigator2(tree, GameInput(tree, clock), clock=clock, sleep=clock.sleep,
                       config=N.NavConfig(tree_wait_s=2.0), record_dir=tmp_path / "ui")
    with pytest.raises(N.NavigationStuck):  # the last frame stays: the chevrons' clicks turn no page
        nav.observe("arena")
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert steps[2]["popup"] == "CRuleSetPopup" and "its derived close CRuleSetPopup.Continue" in steps[2]["why"]
    assert steps[3]["widget"]["name"] == "NextCard"  # then the right chevron, by name
    assert all(s["widget"]["name"] not in ("RoomYellow", "RoomYellow_Club", "RoomWhite") for s in steps)
    odd = {"cls": "CZzzRoomInfoPopup", "popup": True, "widgets": [
        {"cls": "CSpriteButton", "name": "", "button": True, "rect": [240, 260, 60, 24],
         "children": [{"cls": "CTextObject", "text": "OK", "button": False, "rect": [240, 260, 60, 24]}]}]}
    frames = [(U.load_record(REAL_MENU_FIXED), "click", 1.0), (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0),
              (carousel_snapshot(popup=odd, tick=10), "end", 0.0)]
    clock = Clock()
    tree = GameTree(clock, frames)
    nav = N.Navigator2(tree, GameInput(tree, clock), clock=clock, sleep=clock.sleep,
                       config=N.NavConfig(tree_wait_s=2.0), record_dir=tmp_path / "ui2")
    with pytest.raises(N.NavigationStuck) as e:
        nav.observe("arena")
    assert "no derived close" in e.value.why and [i for i, _t in tree.clicks] == [0, 1]


def hud_snapshot(*, rules: bool = False, end: bool = False, tick: int = 1) -> U.Snapshot:
    """A DERIVED match screen: CGameScreen > CGameHudScreen_Tablet with the HUD's named derived buttons (its Quit flag,
    ...) and CInGameBorders, as bench_ui_2's logged match stack; ``rules``: CRuleSetPopup over it with its derived
    buttons (Continue); ``end``: CEndGameScreen over it with its derived buttons (Home, ...). Positions are invented
    (the HUD row at the bottom, the popup's in the centre)."""
    cat = S.default_catalogue()
    hud = derived_buttons(cat, "CGameHudScreen_Tablet", rect_of=lambda r, i: [10 + (i % 16) * 30, 350, 24, 20])
    kids = [{"cls": "CGameHudScreen_Tablet", "widgets": hud}, {"cls": "CInGameBorders"}]
    if rules:
        kids.append({"cls": "CRuleSetPopup", "popup": True,
                     "widgets": derived_buttons(cat, "CRuleSetPopup", rect_of=lambda r, i: [200 + i * 70, 260, 60, 24])})
    if end:
        kids.append({"cls": "CEndGameScreen",
                     "widgets": derived_buttons(cat, "CEndGameScreen", rect_of=lambda r, i: [120 + i * 70, 200, 60, 30])})
    return U.snapshot_from_json({"tick": tick, "screens": [{"cls": "CGameScreen", "widgets": [], "children": kids}]},
                                geometry=REAL_GEOM, source="derived:CGameHudScreen_Tablet")


def test_wait_match_start_closes_the_rules_popup_by_continue_and_is_done_only_on_the_bare_hud():
    """The match opens under CRuleSetPopup: wait_match_start presses the popup's derived Continue (identity
    CRuleSetPopup.Continue, never a HUD button), sends nothing until the click's effect shows (the popup leaves 1 s
    later), and is ok only on the HUD with no popup (role game). A popup the click never removes is never ok."""
    cat = S.default_catalogue()
    over, bare = hud_snapshot(rules=True, tick=20), hud_snapshot(rules=False, tick=21)
    c = cat.classify(over)
    assert (c.role, c.screen_role, c.popup_cls) == ("popup_rules", "game", "CRuleSetPopup") and not c.clean
    assert cat.classify(bare).clean and cat.classify(bare).role == "game"
    assert "Continue" in {b["name"] for b in derived_buttons(cat, "CRuleSetPopup")}
    hud_names = {b["name"] for b in derived_buttons(cat, "CGameHudScreen_Tablet")}
    assert hud_names and "Quit" in hud_names

    nav, tree, inp, clock = game_nav([(over, "click", 1.0), (bare, "end", 0.0)])
    r = nav.wait_match_start()
    assert r.ok and r.role == "game" and r.why == "the match is on, no popup over it"
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert len(steps) == 1 and steps[0]["popup"] == "CRuleSetPopup" and steps[0]["widget"]["name"] == "Continue"
    assert "CRuleSetPopup.Continue" in json.dumps(steps[0]), steps[0]
    assert [i for i, _t in tree.clicks] == [0] and len(inp.clicks) == 1  # one click, on the popup frame
    eff = [x for x in nav.rows if x["kind"] == "nav_click_effect"]
    assert len(eff) == 1 and eff[0]["effect"] == "screen: the stack changed" and 0.9 <= eff[0]["after_s"] <= 1.2
    assert clock.now >= 1.0  # done only after the popup left

    # the game never takes the click: the popup stays, the goal is never ok (two clicks at most, then stuck)
    nav, tree, inp, clock = game_nav([(over, "click", 1.0), (bare, "end", 0.0)], ignore=99)
    try:
        r = nav.wait_match_start()
        assert not r.ok
    except N.NavigationStuck as e:
        assert e.role == "popup_rules"
    assert len(inp.clicks) == 2 and tree.i == 0
    assert [s["widget"]["name"] for s in nav.rows if s["kind"] == "nav_step"] == ["Continue", "Continue"]


def test_every_goal_refuses_a_room_card_click_on_the_room_screen():
    """The guard of the loop: a goal other than enter_arena that ranks a card's enter button (reach matchmaking over
    the room_enter exit) is stuck before the click, never presses it."""
    clock = Clock()
    inp = Input()
    nav = N.Navigator2(U.RecordTree([carousel_at(0)]), inp, clock=clock, sleep=clock.sleep,
                       config=N.NavConfig(tree_wait_s=2.0))
    with pytest.raises(N.NavigationStuck) as e:
        nav.reach("matchmaking")
    assert "refused to click" in e.value.why and "inside a room card" in e.value.why
    assert inp.clicks == []


def test_observe_routes_and_the_training_route_unchanged(tmp_path):
    assert set(N.OBSERVE_ROUTES) == {"training", "arena"}
    assert [s for s in N.OBSERVE_ROUTES["arena"] if s[1] == "click"] == [
        ("menu", "click", "play"), ("select_play", "click", "arena"), ("room_select", "click", "back"),
        ("select_play", "click", "back")]
    nav, tree, inp, clock = real_nav(REAL_MENU_FIXED, record_dir=tmp_path / "ui")
    with pytest.raises(ValueError):
        nav.observe("rooms")
    frames = [(U.load_record(REAL_MENU_FIXED), "click", 1.0), (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0),
              (nav_record(REAL_TRAINING)[1], "click", 1.0), (nav_record(REAL_SELECT_PLAY)[1], "click", 1.0),
              (U.load_record(REAL_MENU_FIXED), "end", 0.0)]
    nav, tree, inp, clock = game_nav(frames, record_dir=tmp_path / "ui3")
    r = nav.observe()
    assert r.ok and r.detail["route"] == "training"
    assert [s["widget"]["name"] for s in nav.rows if s["kind"] == "nav_step"] == ["QuickPlay", "TrainingScreen",
                                                                                "Back", "Back"]


# ======================================================================================================================
# the rematch lobby on e10_match4's REAL records (nav-rematch). Match 4 ended in the rematch lobby: the navigator
# pressed its Quit (label BACK) at 16:39:39, the lobby went CLobbyModule_Rematch phase 3 -> CLobbyModule_BackOut
# (sliding out: no exit widget at all) and the navigator stopped with nav_stuck 'no exit widget' 0.5 s later, 4.2 s
# into the visit (exit_wait_s 3). real_rematch_lobby.json holds the trace's R_UI2 snapshots of that visit, keyed here
# by module + phase: Setup1, WaitForOpponent1, PayOut1, Rematch1 (entering, no Quit), Rematch2 (live: Quit, Rematch,
# Report, ShareReplay), Rematch3 (next 8: the press took), BackOut3. The trace ends there (the game was quit); the
# rooms after it are observe_rooms_3's real CRoomSelectScreen (match 3: BACK -> the rooms 1.6 s later)
# ======================================================================================================================
REAL_REMATCH = FIX / "real_rematch_lobby.json"


def rematch_records() -> dict[str, U.Snapshot]:
    d = json.loads(REAL_REMATCH.read_text(encoding="utf-8"))
    assert d["format"] == "btdb_ui_record_set/1" and d["real"] is True and d["session"] == "e10_match4"
    out: dict[str, U.Snapshot] = {}
    for r in d["records"]:
        s = U.snapshot_from_record(r, source=f"{REAL_REMATCH.name}#{r['trace_index']}")
        assert s.lobby_stage() == r["lobby_module"]
        out[r["lobby_module"].replace("CLobbyModule_", "") + str(r["lobby_phase"])] = s
    return out


def _without(snap: U.Snapshot, name: str) -> U.Snapshot:
    """The real tree with one button (and its subtree) gone."""
    s = copy.copy(snap)
    s.widgets = [w for w in snap.widgets if name not in tuple(w.path)]
    s._draw = None
    return s


def test_the_real_rematch_lobby_record_is_match_4s_visit_and_its_exit_is_the_rematch_modules_quit():
    """The real tree: the modules in the binary's order; the live REMATCH? module's quit exit ranks its 'Quit'
    (CFlashingButton, label BACK, quit_icon) with identity CLobbyModule_Rematch.Quit (the exit's first row: the
    lobby modules' Quit rows tie on the name); Rematch / Report / ShareReplay carry nothing; BackOut has no exit."""
    recs = rematch_records()
    assert list(recs) == ["Setup1", "WaitForOpponent1", "PayOut1", "Rematch1", "Rematch2", "Rematch3", "BackOut3"]
    cat = S.default_catalogue()
    nav = N.Navigator2(U.RecordTree([]), Input())
    e = cat.by_id("rematch_lobby").exits[0]
    for k, s in recs.items():
        c = cat.classify(s)
        assert c.role == "rematch_lobby" and c.stack == ("CLobbyScreen",), k
        assert N.Navigator2.lobby_info(s)["lobby_module"] == "CLobbyModule_" + k[:-1]
    live = recs["Rematch2"]
    info = N.Navigator2.lobby_info(live)
    assert (info["lobby_state"], info["lobby_phase"]) == (3, N.LOBBY_LIVE_PHASE)
    rk = cat.rank(live, S.Catalogue.scope(live, "CLobbyScreen"), "quit", e.derived, classes=["CLobbyScreen"],
                  never=cat.locs("recovery_never"))
    assert rk.best is not None and rk.best.name == "Quit" and rk.best.cls == "CFlashingButton"
    top = next(r for r in rk.rows if r.widget is rk.best)
    assert top.identity == "CLobbyModule_Rematch.Quit"
    texts, sprites = S.labels_of(live, rk.best)
    assert texts == ["BACK"] and "quit_icon" in sprites
    assert [round(v, 1) for v in rk.best.rect] == [-19.8, 321.8, 143.5, 64.5]
    others = {r.widget.name: r for r in rk.rows if r.widget is not rk.best}
    assert others["Rematch"].identity == "CLobbyModule_Rematch.Rematch" and others["Rematch"].score == 0
    assert {"Report", "ShareReplay", "Card_0", "Card_1"} <= set(others)
    assert all(r.score == 0 for r in others.values())
    assert N.Navigator2.lobby_info(recs["Rematch3"])["lobby_next"] == 8
    back = recs["BackOut3"]
    assert N.Navigator2.lobby_info(back)["lobby_state"] == 8 and N.LOBBY_BACKOUT == back.lobby_stage()
    rk2 = cat.rank(back, S.Catalogue.scope(back, "CLobbyScreen"), "quit", e.derived, classes=["CLobbyScreen"])
    assert rk2.best is None and not rk2.pending
    del nav


def _rematch_frames(recs: dict[str, U.Snapshot], *, entering_s: float = 0.5, backout_s: float = 2.0,
                    after: Any = "rooms"):
    """Match 4's visit at its pace (the trace's wall clock: Setup 0.2 s, WaitForOpponent 0.1 s, PayOut 2.3 s, REMATCH?
    entering 0.5 s, live until the press, phase 3 0.5 s, BackOut), then the rooms."""
    frames = [(recs["Setup1"], "time", 0.2), (recs["WaitForOpponent1"], "time", 0.1), (recs["PayOut1"], "time", 2.3),
              (recs["Rematch1"], "time", entering_s), (recs["Rematch2"], "click", 0.35),
              (recs["Rematch3"], "time", 0.5), (recs["BackOut3"], "time" if after else "end", backout_s)]
    if after == "rooms":
        frames.append((U.load_record(REAL_ROOMS), "end", 0.0))
    return frames


def test_leave_the_real_rematch_lobby_by_its_quit_then_wait_through_backout_to_the_rooms():
    """Match 4's stop, replayed on its real trees: one click, the live REMATCH? module's Quit (CLobbyModule_Rematch
    .Quit), sent only once the module is live and the button settled; then CLobbyModule_BackOut (no exit widget at
    all, well past exit_wait_s into the visit) is waited through to the rooms: done, never stuck, never Rematch."""
    recs = rematch_records()
    nav, tree, inp, clock = game_nav(_rematch_frames(recs))
    r = nav.leave_match()
    assert r.ok and r.role == "room_select", r
    steps = [s for s in nav.rows if s["kind"] == "nav_step"]
    assert [s["widget"]["name"] for s in steps] == ["Quit"]
    assert steps[0]["ranking"]["ranking"][0]["identity"] == "CLobbyModule_Rematch.Quit"
    assert "CLobbyModule_Rematch (state 3, phase 2" in steps[0]["why"]
    assert [i for i, _t in tree.clicks] == [4]  # the live REMATCH? frame, nothing before it
    quit_w = next(w for w in recs["Rematch2"].widgets if w.name == "Quit")
    rem = next(w for w in recs["Rematch2"].widgets if w.name == "Rematch")
    assert inp.clicks == [U.game_to_window(*S.centre(quit_w), recs["Rematch2"].geometry)]
    assert U.game_to_window(*S.centre(rem), recs["Rematch2"].geometry) not in inp.clicks
    leaving = [x for x in nav.rows if x["kind"] == "nav_rematch_leaving"]
    assert len(leaving) == 1 and leaving[0]["pressed"] is True
    back_t = [t for t, x in enumerate(nav.rows) if x["kind"] == "nav_lobby_stage"
              and x["stage"] == "CLobbyModule_BackOut"]
    assert back_t and not any(x["kind"] == "nav_stuck" for x in nav.rows)
    # the visit was older than exit_wait_s when BackOut showed (the old 'no exit widget' stop)
    assert sum(s for _snap, how, s in _rematch_frames(recs)[:6] if how == "time") + 0.35 > nav.cfg.exit_wait_s


def test_the_rematch_lobby_waits_for_its_exit_to_go_live():
    """The pending / not-live wait: through Setup / WaitForOpponent / PayOut and a long REMATCH? entry (phase 1: a
    press there is dropped by CLobbyScreen::Process) no input at all; the click comes on the live frame."""
    recs = rematch_records()
    nav, tree, inp, clock = game_nav(_rematch_frames(recs, entering_s=12.0))
    assert nav.leave_match().ok
    assert [i for i, _t in tree.clicks] == [4] and tree.clicks[0][1] > 12.0
    waits = [x["why"] for x in nav.rows if x["kind"] == "nav_wait" and x["role"] == "rematch_lobby"]
    assert any("CLobbyModule_PayOut (state 2, phase 1" in w and "not live yet" in w for w in waits)
    assert any("CLobbyModule_Rematch (state 3, phase 1" in w and "not live yet" in w for w in waits)


def test_a_rematch_lobby_whose_exit_never_goes_live_is_stuck_without_input():
    """PayOut forever: waited for rematch_exit_s, then stuck with the dump; nothing is clicked (the player cards are
    never an exit)."""
    recs = rematch_records()
    nav, tree, inp, clock = game_nav([(recs["PayOut1"], "end", 0.0)])
    with pytest.raises(N.NavigationStuck) as e:
        nav.leave_match()
    assert "no live exit within 45 s" in e.value.why and "CLobbyModule_PayOut" in e.value.why
    assert inp.clicks == []
    assert nav.rows[-1]["kind"] == "nav_stuck" and nav.rows[-1]["snapshot"]


def test_the_rematch_lobby_backing_out_by_itself_is_left_without_input():
    """The opponent declined / left or the offer ran out: the lobby backs out by itself (CLobbyModule_BackOut ->
    ReturnToMenu); the rooms are reached with no click."""
    recs = rematch_records()
    frames = [(recs["PayOut1"], "time", 2.0), (recs["Rematch1"], "time", 0.5), (recs["BackOut3"], "time", 1.5),
              (U.load_record(REAL_ROOMS), "end", 0.0)]
    nav, tree, inp, clock = game_nav(frames)
    r = nav.leave_match()
    assert r.ok and r.role == "room_select" and inp.clicks == []
    leaving = [x for x in nav.rows if x["kind"] == "nav_rematch_leaving"]
    assert len(leaving) == 1 and leaving[0]["pressed"] is False


def test_a_backout_that_never_reaches_the_menu_is_stuck_after_backout_s():
    recs = rematch_records()
    nav, tree, inp, clock = game_nav(_rematch_frames(recs, after=None))
    with pytest.raises(N.NavigationStuck) as e:
        nav.leave_match()
    assert "after it began leaving" in e.value.why and len(inp.clicks) == 1
    assert clock() >= nav.cfg.backout_s


def test_the_rematch_lobby_never_presses_rematch():
    """The live REMATCH? tree without its Quit: Rematch ('GO!', the rematch request) is never pressed, nothing else
    either; stuck after rematch_exit_s. A ranking that would hand the Rematch widget over is refused."""
    recs = rematch_records()
    nav, tree, inp, clock = game_nav([(_without(recs["Rematch2"], "Quit"), "end", 0.0)])
    with pytest.raises(N.NavigationStuck) as e:
        nav.leave_match()
    assert "no live exit" in e.value.why and inp.clicks == []
    nav, tree, inp, clock = game_nav([(recs["Rematch2"], "end", 0.0)])
    real_rank = nav.rank_exit

    def rank_rematch(snap, c, ex, **kw):
        rk = real_rank(snap, c, ex, **kw)
        rk.best = next(w for w in snap.widgets if w.name == "Rematch")
        return rk

    nav.rank_exit = rank_rematch
    with pytest.raises(N.NavigationStuck) as e:
        nav.leave_match()
    assert "refused" in e.value.why and "Rematch" in e.value.why and inp.clicks == []


# ======================================================================================================================
# [t9-powers-loadout] the lobby walk with the power read-back (fake walk: each click shows the next lobby frame)
# ======================================================================================================================
_LOBBY_SKIP = ("CLobbyModule_TowerSelect.TowerLoadout", "CLobbyModule_TowerSelect.Tower")


def _lobby_frame(filled: list[str], cards: list[str], powers: list[str] | None, *, ready: bool = True,
                 tick: int = 1) -> U.Snapshot:
    """The arena lobby: three loadout slots (``filled`` then empty), the picker ``cards``, the power slots showing
    ``powers`` (None: no power slot widget) and READY (``ready``)."""
    ws: list[dict] = []
    for i in range(3):
        ex = {"tower": filled[i]} if i < len(filled) else {"empty": True}
        ws.append({"cls": "CTowerButton", "name": "TowerLoadout", "button": True, "rect": [300 + 40 * i, 200, 36, 36],
                   "extra": ex})
    for i, t in enumerate(cards):
        ws.append({"cls": "CTowerButton", "name": "Tower", "button": True, "rect": [40 + 40 * i, 250, 36, 36],
                   "extra": {"tower": t}})
    for i, p in enumerate(powers or ()):
        ws.append({"cls": "CPowerButton", "name": f"Power_{i + 7}", "button": True,
                   "rect": [300 + 40 * i, 300, 30, 30], "extra": {"power": p}})
    skip = _LOBBY_SKIP + (() if ready else ("CLobbyModule_Loadout.Ready",))
    return derived_snapshot(S.default_catalogue(), "CLobbyScreen", under="CMainMenuScreen", extra_widgets=ws,
                            tick=tick, skip=skip)


def _lobby_walk(powers_shown: list[str] | None) -> tuple[N.GoalResult, list]:
    from bloonsim.decision.loadouts import LIVE_POWERS

    towers = ["BananaFarm", "Bloonchipper", "MonkeyAce"]
    cards = towers + ["DartMonkey"]
    frames = [_lobby_frame(towers[:k], cards, powers_shown, tick=10 + k) for k in range(4)]
    frames.append(_lobby_frame(towers, cards, powers_shown, ready=False, tick=20))
    nav, tree, inp, clock = derived_nav(frames)
    r = nav.pick_loadout(towers)
    assert r.detail["powers_wanted"] == list(LIVE_POWERS)
    return r, inp.clicks


def test_live_powers_are_tower_boost_red_hot_spikes_and_the_bloon_boost():
    from bloonsim.decision.loadouts import LIVE_POWERS, check_powers

    assert LIVE_POWERS == ("TowerPower_Boost", "TrackPower_RedHotSpikes", "BloonPower_ImprovedBoost")
    assert check_powers(LIVE_POWERS) == LIVE_POWERS


def test_the_lobby_walk_picks_the_towers_and_reads_back_the_three_configured_powers():
    """The dry run of T9: the lobby's power slots show Tower Boost / Red Hot Spikes / Improved Bloon Boost; the walk
    picks the three towers, presses READY and reads the three powers back (no click on a power slot)."""
    from bloonsim.decision.loadouts import LIVE_POWERS

    r, clicks = _lobby_walk(list(LIVE_POWERS))
    assert r.ok, r.why
    assert r.detail["picked"] == ["BananaFarm", "Bloonchipper", "MonkeyAce"] and r.detail["readied"]
    assert r.detail["powers_seen"] == list(LIVE_POWERS) and r.detail["powers_missing"] == []
    assert "every wanted power" in r.detail["powers_note"]
    assert len(clicks) == 4  # three cards and READY: no power slot click


def test_the_profiles_old_powers_are_reported_missing_and_never_block_ready():
    """Match 6's powers (Glue / Eco Boost / Improved Boost): Tower Boost and Red Hot Spikes are reported missing
    with the owner's fix (the profile's POWERS & TOWERS loadout); READY is still pressed."""
    r, clicks = _lobby_walk(["TrackPower_MonkeyGlue", "EconomyPower_EcoBoost", "BloonPower_ImprovedBoost"])
    assert r.ok, r.why
    assert r.detail["powers_missing"] == ["TowerPower_Boost", "TrackPower_RedHotSpikes"]
    assert "POWERS & TOWERS" in r.detail["powers_note"] and len(clicks) == 4


def test_a_lobby_without_power_slot_widgets_notes_the_profile_level_loadout():
    r, clicks = _lobby_walk(None)
    assert r.ok, r.why
    assert r.detail["powers_seen"] is None and "profile" in r.detail["powers_note"] and len(clicks) == 4


def test_a_power_loadout_with_two_of_one_category_is_refused():
    from bloonsim.decision.loadouts import check_powers

    with pytest.raises(ValueError, match="category"):
        check_powers(["TrackPower_RedHotSpikes", "TrackPower_LightningBolts"])
    with pytest.raises(ValueError, match="at most"):
        check_powers(["TowerPower_Boost", "TrackPower_RedHotSpikes", "BloonPower_Boost", "EconomyPower_EcoBoost"])
    nav, *_ = derived_nav([_lobby_frame([], [], None)])
    with pytest.raises(ValueError):
        nav.pick_loadout(["BananaFarm"], ["TowerPower_Boost", "TowerPower_LongBoost"])

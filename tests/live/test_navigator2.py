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
    assert "3 times" in e.value.why  # the one-frame record: the repeat rule, as with a focused window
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

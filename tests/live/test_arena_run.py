"""The arena route (``practice.Navigator.enter_arena``) and ``python -m bloonsim.live.run arena`` on a fake game
(``practice_fakes.py``: nothing launches, nothing reaches a game; ROADMAP E10).

The carousel: paged LEFT to its first view by the page dots (checked on the real shots when they are on disk), the
left card checked against the reference first view, blind or a repeated view stops before any room click; the room
click, the matchmaking wait (an opponent, or the timeout), the lobby's picks and READY!, the game screen, the shots.
The subcommand: every lock refuses before any launch (flags, stop file, mode file, the typed line, the once file);
the launch asks for matchmaking + the online trace file; the launch preconditions (another BTDB-Steam: the pgrep
check) refuse; the whole run launch -> arena -> session -> leave (end shot by the result) -> quit, after which a
second invocation is refused.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from practice_fakes import MM, SELECT_PLAY, Clock, FakeGame, FakeTrace, Log, S, world  # noqa: E402
from test_practice import FakeProcess, Ready  # noqa: E402

from bloonsim.live import practice as PR  # noqa: E402

ROOMS = MM + ("CRoomSelectScreen",)
CONNECTING = MM + ("CLiNKMatchmakingScreen",)
LOBBY = MM + ("CLobbyScreen",)
HUD = ("CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CIncomeBoostScreen_Tablet")
END = HUD + ("CEndGameScreen",)
READY_ART = {"lobby_screen/ready_icon": (1013.9, 712.4, 0.92)}
LOADOUT = ("BananaFarm", "DartlingGun", "GlueGunner")
#: BananaFarm and GlueGunner on picker page 1, DartlingGun on page 2: two page turns + three cards
PICK_INPUTS = 5


def carousel(lit: int, card: int = 0, bg: int = 60, slot: int | None = 0,
             others: dict[int, int] | None = None) -> np.ndarray:
    """A 218 x 154 frame of the carousel (1/5 of the window's points) with page dot ``lit`` (0-4) lit, a card logo of
    shade 100 + ``card`` in card slot ``slot`` (None: none; :data:`PR.ARENA_SLOTS_DX`), ``others`` {slot: shade} more
    cards (another arena, the club card) and background ``bg`` (keep it 70+ away from 100: an empty slot must not
    match)."""
    f = np.full((154, 218, 3), bg, np.uint8)
    for i, x in enumerate(PR.ARENA_DOTS_X):
        px, py = int(round(x * 218 / PR.REF_WINDOW[0])), int(round(PR.ARENA_DOTS_Y * 154 / PR.REF_WINDOW[1]))
        f[py - 2:py + 3, px - 2:px + 3] = 230 if i == lit else 130
    x0, y0, x1, y1 = (int(v / 5) for v in PR.ARENA_LOGO)
    cards = dict(others or {})
    if slot is not None:
        cards[slot] = 100 + card
    for s, shade in cards.items():
        fx0 = int((PR.ARENA_LOGO[0] + PR.ARENA_SLOTS_DX[s]) / 5)
        f[y0:y1, fx0:fx0 + (x1 - x0)] = shade
    return f


def view(k: int, slot: int | None = None, **kw) -> dict:
    """A carousel step: background 10 + 7 k (each view its own frame), the Yellow Stadium card in ``slot``."""
    return S("MAIN_MENU", ROOMS, img=carousel(4, bg=10 + 7 * k, slot=slot, **kw))


class ArenaGame(FakeGame):
    """FakeGame whose screens may carry a planted frame (``img``) and move on after ``grabs`` captures."""

    grabs = 0

    def _next(self) -> None:
        super()._next()
        self.grabs = 0

    def grab(self):
        st = self.cur
        img = st.get("img")
        out = (img, self.win) if img is not None else super().grab()
        self.grabs += 1
        if st.get("grabs") is not None and self.grabs >= st["grabs"]:
            self._next()
        return out


def lobby_frame(picker: bool) -> np.ndarray:
    """The arena lobby: the intro animation (dark) or the tower picker panel up (bright blue)."""
    return np.full((154, 218, 3), (90, 140, 170) if picker else (15, 0, 40), np.uint8)


RULES = HUD + (PR.RULES_POPUP,)
POSTMATCH = ("CLobbyScreen",)


def arena_route(start_dot: int = 2, *, hud_polls: int | None = None, popup: bool = True) -> list[dict]:
    """Main menu -> Quick Play -> BATTLE ARENAS -> the carousel ``start_dot`` views right of Yellow Stadium's (one
    view per left click; the last one holds the card in its left slot) -> the room click -> CONNECTING (a few reads) -> the lobby's intro (3 captures) -> the picker (5 picker
    inputs) -> READY! -> waiting -> HUD under the rules popup (its X) -> HUD."""
    steps = [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": (340.9, 387.7, 0.9)}),
             S("MAIN_MENU", SELECT_PLAY)]
    steps += [view(d, slot=0 if d == 0 else None) for d in range(start_dot, -1, -1)]
    steps += [S("MAIN_MENU", CONNECTING, polls=3), S("MAIN_MENU", LOBBY, img=lobby_frame(False), grabs=3),
              S("MAIN_MENU", LOBBY, img=lobby_frame(True))]
    steps += [S("MAIN_MENU", LOBBY, **({"finds": READY_ART} if k == PICK_INPUTS - 1 else {}))
              for k in range(PICK_INPUTS)]
    steps += [S("MAIN_MENU", LOBBY, polls=2)]
    if popup:
        steps += [S("UNKNOWN", RULES)]
    return steps + [S("UNKNOWN", HUD, polls=hud_polls)]


def make(steps, tmp_path, *, ref: np.ndarray | None = carousel(0), queue_s: float = 120.0):
    fake = ArenaGame(steps)
    clock = Clock()
    log = Log()
    shots = tmp_path / "shots"
    if ref is not None:
        from bloonsim.screen.imaging import save_png

        shots.mkdir(parents=True, exist_ok=True)
        save_png(shots / PR.ARENA_REF, ref)
    trace = FakeTrace(fake, list(LOADOUT) + ["MonkeyVillage"], place_after=999)
    pg = PR.PracticeGame(world(fake, clock, trace), tmp_path / "nav", log, echo=None,
                         timeouts=PR.Timeouts(queue_s=queue_s, match_start_s=180.0))
    return fake, pg, log, shots


def clicks(log):
    return [r["name"] for r in log.kinds("click")]


# ------------------------------------------------------------------------------------------------------------------
# the carousel
# ------------------------------------------------------------------------------------------------------------------
def _real_shots() -> Path | None:
    for root in (HERE.parents[1], HERE.parents[3]):  # this checkout, then the main checkout above wt/<branch>
        d = root / "screen_calibration" / "lobby"
        if (d / PR.ARENA_REF).is_file():
            return d
    return None


def test_first_view_by_the_page_dots_on_the_real_shots():
    d = _real_shots()
    if d is None:
        pytest.skip("screen_calibration/lobby/nav_arena*.png not on disk (git-ignored)")
    from bloonsim.screen.imaging import load_png

    lit = {p.name: PR.first_page_lit(load_png(p)) for p in sorted(d.glob("nav_arena*.png"))}
    assert lit["nav_arena_7.png"] is True  # Yellow Stadium on the left, dot 1 lit (2026-11-02 16:17)
    assert [n for n, v in lit.items() if v] == ["nav_arena_7.png"], lit
    ref = load_png(d / PR.ARENA_REF)
    assert PR.logo_diff(ref, ref) == 0.0
    for other in ("nav_arena_6.png", "nav_arena_5.png", "nav_arena.png"):
        if (d / other).is_file():
            assert PR.logo_diff(load_png(d / other), ref) > PR.ARENA_LOGO_DIFF, other


#: E10 match 2 attempt 1 (2026-11-03): the carousel's left end, Yellow Stadium in the centre slot, the Club Arena's
#: Yellow Stadium (red BANANZA! ribbon) on the right, the left slot empty, four page dots
MATCH2_SHOT = HERE.parents[3] / "game_data" / "live_sessions" / "e10_match2" / "nav" / "unknown_MAIN_MENU_152206.png"


def test_yellow_stadium_slot_on_the_real_shots():
    d = _real_shots()
    if d is None:
        pytest.skip("screen_calibration/lobby/nav_arena*.png not on disk (git-ignored)")
    from bloonsim.screen.imaging import load_png

    ref = load_png(d / PR.ARENA_REF)
    slots = {p.name: PR.arena_slot(load_png(p), ref)[0] for p in sorted(d.glob("nav_arena*.png"))}
    assert slots.pop(PR.ARENA_REF) == 0
    assert set(slots.values()) == {None}, slots  # no other 2026-11-02 view holds the card
    if MATCH2_SHOT.is_file():
        slot, diffs = PR.arena_slot(load_png(MATCH2_SHOT), ref)
        assert slot == 1, diffs  # the plain card in the centre
        assert diffs[2] > 2 * PR.ARENA_LOGO_DIFF - 10, diffs  # the club card (ribbon, banner) is not it
        assert PR.first_page_lit(load_png(MATCH2_SHOT)) is False  # the dots no longer say where the card is


def test_dots_and_logo_on_planted_frames():
    assert PR.first_page_lit(carousel(0)) is True
    assert PR.first_page_lit(carousel(2)) is False
    assert PR.first_page_lit(np.zeros((154, 218, 3), np.uint8)) is None  # black: blind
    assert PR.logo_diff(carousel(0), carousel(0)) == 0.0
    assert PR.logo_diff(carousel(0, card=80), carousel(0)) > PR.ARENA_LOGO_DIFF
    ref = carousel(0)
    for s in (0, 1, 2):
        assert PR.arena_slot(carousel(4, bg=20, slot=s), ref)[0] == s
    assert PR.arena_slot(carousel(4, bg=20, slot=None), ref)[0] is None
    # another card in a slot: the closer logo wins; a far one never matches
    assert PR.arena_slot(carousel(4, bg=20, slot=2, others={1: 160}), ref)[0] == 2
    assert PR.arena_slot(carousel(4, bg=20, slot=None, others={0: 170, 1: 160}), ref)[0] is None
    assert PR.logo_diff(carousel(0), ref, dx=2000.0) is None  # off the frame


def test_arena_route_pages_to_the_first_view_and_enters_the_match(tmp_path):
    fake, pg, log, shots = make(arena_route(2), tmp_path)
    r = pg.enter_arena(LOADOUT, shots_dir=shots)
    assert r.has(PR.CLASSES["game"]) and fake.cur["classes"] == HUD
    names = clicks(log)
    assert names[:5] == ["main_menu.quick_play", "quick_play.battle_arenas", "arena.page_left", "arena.page_left",
                         "arena.room_enter"]
    assert names[5:] == ["arena.picker_right", "arena.tower_card[0]", "arena.tower_card[1]", "arena.picker_right",
                         "arena.tower_card[2]", "arena.ready", "match.rules_popup_close"]
    pts = {r["name"]: (r["x"], r["y"]) for r in log.kinds("click")}
    assert pts["arena.room_enter"] == PR.ARENA_LEFT_CARD and pts["arena.page_left"] == PR.ARENA_LEFT
    assert pts["match.rules_popup_close"] == PR.RULES_CLOSE
    room = log.kinds("arena_room")[0]
    assert room["page_turns"] == 2 and room["logo_diff"] == 0.0 and room["slot"] == 0 and room["dx"] == 0.0
    assert not log.kinds("arena_retry")
    # the picks only once the picker is up (match 1: clicked during the intro, lost)
    assert log.kinds("arena_picker")[0]["visible"] is True and log.kinds("arena_picker")[0]["waited_s"] > 0
    assert log.kinds("rules_popup")[0]["closed"] is True and PR.RULES_POPUP not in fake.cur["classes"]
    assert pg.nav.lobby_reached and pg.nav.started
    # the lobby's shot before READY only (nothing from the READY press on: memscreen only in the match), into the
    # nav folder: the reference set (--shots-dir) is read-only
    assert {p.name for p in shots.iterdir()} == {PR.ARENA_REF}
    assert {p.name for p in (tmp_path / "nav").glob("*.png")} == {"lobby_loadout.png"}
    assert pg.nav.in_match and log.kinds("in_match_guard")[0]["on"] is True
    index = json.loads((tmp_path / "nav" / "shots.json").read_text())
    assert index["lobby_loadout.png"]["source"] == "arena" and pg.loadout[:3] == list(LOADOUT)


def test_already_on_the_first_view_clicks_no_chevron(tmp_path):
    fake, pg, log, shots = make(arena_route(0), tmp_path)
    pg.enter_arena(LOADOUT, shots_dir=shots)
    assert "arena.page_left" not in clicks(log) and "arena.room_enter" in clicks(log)


def _with_carousel(views: list[dict]) -> list[dict]:
    """:func:`arena_route` (0) with its carousel replaced by ``views``."""
    steps = arena_route(0)
    return steps[:2] + views + steps[3:]


@pytest.mark.parametrize("slot", [1, 2])
def test_the_card_in_another_slot_is_entered_by_that_slots_entry_box(tmp_path, slot):
    # 2026-11-03: the left end of the carousel shows Yellow Stadium in the CENTRE (the club card on the right)
    fake, pg, log, shots = make(_with_carousel([view(1), view(0, slot=slot, others={(slot % 2) + 1: 160})]),
                                tmp_path)
    pg.enter_arena(LOADOUT, shots_dir=shots)
    enter = [r for r in log.kinds("click") if r["name"] == "arena.room_enter"]
    assert len(enter) == 1 and (enter[0]["x"], enter[0]["y"]) == (PR.ARENA_LEFT_CARD[0] + PR.ARENA_SLOTS_DX[slot],
                                                                   PR.ARENA_LEFT_CARD[1])
    assert log.kinds("arena_room")[0]["slot"] == slot and pg.nav.started


def test_the_left_end_without_the_card_pages_right(tmp_path):
    # left: A -> B -> B (the view stopped moving: the left end) -> right: C -> the card on the right of D
    views = [view(1), view(2), view(2), view(3), view(4, slot=2)]
    fake, pg, log, shots = make(_with_carousel(views), tmp_path)
    pg.enter_arena(LOADOUT, shots_dir=shots)
    names = clicks(log)
    i = names.index("arena.room_enter")
    assert names[2:i] == ["arena.page_left", "arena.page_left", "arena.page_right", "arena.page_right"]
    assert log.kinds("arena_scan")[0]["direction"] == "right" and log.kinds("arena_room")[0]["slot"] == 2
    pts = {r["name"]: (r["x"], r["y"]) for r in log.kinds("click")}
    assert pts["arena.page_right"] == PR.ARENA_RIGHT


def test_a_capture_of_another_window_size_is_taken_again_before_a_click(tmp_path):
    # 2026-11-03: one capture came back at 589 x 418 points and the chevron click was scaled into it
    steps = arena_route(1)
    small = SimpleNamespace(x_pt=0.0, y_pt=0.0, w_pt=589.5, h_pt=418.0, backing_scale=2.0)
    fake, pg, log, shots = make(steps, tmp_path)
    real_grab = fake.grab
    odd = {"n": 0}

    def grab():
        frame, win = real_grab()
        if fake.i == 3 and odd["n"] == 0:  # the second view's first capture
            odd["n"] += 1
            return frame, small
        return frame, win

    fake.grab = grab
    pg.world.grab = grab
    pg.enter_arena(LOADOUT, shots_dir=shots)
    assert log.kinds("window_changed")[0]["got"] == [589.5, 418.0]
    enter = [r for r in log.kinds("click") if r["name"] == "arena.room_enter"][0]
    assert (enter["x"], enter["y"]) == PR.ARENA_LEFT_CARD


BLIND = np.zeros((154, 218, 3), np.uint8)
MENU = S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": (340.9, 387.7, 0.9)})


def _try(views: list[dict]) -> list[dict]:
    """One try of the route: the main menu, Quick Play, the carousel ``views``."""
    return [dict(MENU), S("MAIN_MENU", SELECT_PLAY)] + views


def test_a_failed_try_backs_out_and_the_next_try_enters(tmp_path):
    # try 1: blind three times (nothing clicked on the carousel) -> BACK -> try 2 finds the card
    steps = arena_route(0)
    steps = _try([S("MAIN_MENU", ROOMS, img=BLIND)]) + _try([view(0, slot=0)]) + steps[3:]
    fake, pg, log, shots = make(steps, tmp_path)
    r = pg.enter_arena(LOADOUT, shots_dir=shots)
    assert r.has(PR.CLASSES["game"]) and pg.nav.started
    names = clicks(log)
    assert names[:6] == ["main_menu.quick_play", "quick_play.battle_arenas", "arena.back", "main_menu.quick_play",
                         "quick_play.battle_arenas", "arena.room_enter"]
    assert [r["attempt"] for r in log.kinds("arena_retry")] == [1]
    assert log.kinds("arena_back")


@pytest.mark.parametrize("why", ["blind", "no_card"])
def test_every_try_failing_stops_before_any_room_click(tmp_path, why):
    if why == "blind":
        one = [S("MAIN_MENU", ROOMS, img=BLIND)]
    else:  # left end, then right end, the card in no view; the wrong arena's card in the left slot
        one = [view(1, others={0: 190}), view(2), view(2), view(3), view(3)]
    steps = []
    for _ in range(PR.ARENA_ROUTE_TRIES):
        steps += _try([dict(s) for s in one])
    steps += [dict(MENU)]
    fake, pg, log, shots = make(steps, tmp_path)
    with pytest.raises(PR.Abort) as e:
        pg.enter_arena(LOADOUT, shots_dir=shots)
    assert not e.value.hard
    assert "arena.room_enter" not in clicks(log) and not pg.nav.lobby_reached
    assert clicks(log).count("arena.back") == PR.ARENA_ROUTE_TRIES - 1
    assert len(log.kinds("arena_retry")) == PR.ARENA_ROUTE_TRIES - 1
    assert log.kinds("unknown") and any(p.name.startswith("unknown_") for p in (tmp_path / "nav").iterdir())


@pytest.mark.parametrize("why", ["no_reference", "matchmaking"])
def test_a_hard_stop_is_not_retried(tmp_path, why):
    steps = arena_route(1)
    ref = carousel(0)
    if why == "no_reference":
        ref = None
    else:  # a matchmaking screen right after BATTLE ARENAS
        steps[2] = S("MAIN_MENU", CONNECTING + ("CRoomSelectScreen",))
    fake, pg, log, shots = make(steps, tmp_path, ref=ref)
    with pytest.raises(PR.Abort) as e:
        pg.enter_arena(LOADOUT, shots_dir=shots)
    assert e.value.hard
    assert "arena.room_enter" not in clicks(log) and "arena.back" not in clicks(log)
    assert not log.kinds("arena_retry")


def _shot_entry(d: Path, name: str) -> dict:
    """The reference set's ``shots.json`` row of ``name`` (empty when there is none)."""
    try:
        return json.loads((d / "shots.json").read_text()).get(name) or {}
    except (OSError, ValueError):
        return {}


def _lobby_shot(d: Path, name: str):
    """``name`` from the reference set when its recorded classes are the lobby's, else a skip that says why (E10
    match 2, 2026-11-03, wrote the run's shots into the reference set before it became read-only: ``lobby_wait.png``
    and ``end_loss.png`` are the CTransitionScreen loading frame now; match 1's lobby frames are lost)."""
    from bloonsim.screen.imaging import load_png

    if d is None or not (d / name).is_file():
        pytest.skip(f"screen_calibration/lobby/{name} not on disk (git-ignored)")
    classes = _shot_entry(d, name).get("classes") or []
    if "CLobbyScreen" not in classes:
        pytest.skip(f"{name} is not a lobby frame (recorded classes {classes}): the reference was overwritten by a "
                    "run (E10 match 2); retake it with tools/take_lobby_shots.py")
    return load_png(d / name)


def test_picker_panel_on_the_real_lobby_shots():
    """The picker is up on the arena run's ``lobby_loadout.png`` (E10 match 2: taken after :meth:`wait_picker`; match
    1's intro frame without the picker was overwritten) and on the practice / private loadout stages; not on the
    practice lobby's map picker."""
    d = _real_shots()
    frame = _lobby_shot(d, "lobby_loadout.png")
    entry = _shot_entry(d, "lobby_loadout.png")
    if entry.get("source") != "arena":
        pytest.skip("lobby_loadout.png was not taken by the arena run after the picker wait (a tools/"
                    "take_lobby_shots.py shot may show the intro)")
    assert PR.picker_visible(frame) is True
    for n in ("nav_training_loadout.png", "nav_private_loadout.png"):
        if (d / n).is_file():
            assert PR.picker_visible(_lobby_shot(d, n)) is True, n
    if (d / "nav_training_0.png").is_file():
        assert PR.picker_visible(_lobby_shot(d, "nav_training_0.png")) is False


def test_picker_panel_on_the_real_lobby_wait_shot():
    """Match 1's ``lobby_wait.png`` (the lobby after READY!, the picker up). E10 match 2 overwrote it with the loading
    frame and the run no longer takes it: skipped until the reference is retaken."""
    frame = _lobby_shot(_real_shots(), "lobby_wait.png")
    assert PR.picker_visible(frame) is True


@pytest.mark.parametrize("how", ["blind", "never"])
def test_picker_wait_blind_or_never_shown_still_picks(tmp_path, how):
    steps = arena_route(0)
    i = next(k for k, s in enumerate(steps) if s.get("grabs"))
    if how == "blind":
        steps[i]["img"] = np.zeros((154, 218, 3), np.uint8)
        steps[i]["grabs"] = 1
        steps[i + 1]["img"] = np.zeros((154, 218, 3), np.uint8)
    else:
        del steps[i]["grabs"]
        steps[i]["polls"] = 2  # leaves the intro on the second screen read (the keep shot), never by a capture
    fake, pg, log, shots = make(steps, tmp_path)
    pg.enter_arena(LOADOUT, shots_dir=shots)
    row = log.kinds("arena_picker")[0]
    if how == "blind":
        assert row["visible"] is None and row["blind"] is True
    else:
        assert row["visible"] is False and row["waited_s"] >= PR.PICKER_WAIT_S
    assert "arena.tower_card[2]" in clicks(log)


def test_a_rules_popup_that_stays_is_logged_and_the_match_goes_on(tmp_path):
    steps = arena_route(0)
    steps[-2:] = [S("UNKNOWN", RULES), S("UNKNOWN", RULES), S("UNKNOWN", RULES)]
    fake, pg, log, shots = make(steps, tmp_path)
    r = pg.enter_arena(LOADOUT, shots_dir=shots)
    assert r.has(PR.CLASSES["game"])
    assert clicks(log).count("match.rules_popup_close") == 2
    assert log.kinds("rules_popup")[-1]["closed"] is False


# ------------------------------------------------------------------------------------------------------------------
# no capture in the match (the owner, 2026-11-03: "if you are using memory there is no reason to take a screenshot")
# ------------------------------------------------------------------------------------------------------------------
class ExitingGame(ArenaGame):
    """ArenaGame whose process is gone once a step marked ``exited`` is current (E10 match 2: the game quit by itself
    on the rematch screen)."""

    def alive(self) -> bool:
        return self._alive and not self.cur.get("exited")


def watch_captures(monkeypatch, pg, log):
    """Every capture (the world's grab), art lookup, popup art, PNG write, window listing and activation becomes a
    ``seen`` row of the navigation log, so its place among the rows shows whether it came inside the match."""
    from bloonsim.screen import backends as B
    from bloonsim.screen import imaging

    real_grab, real_locate, real_save = pg.world.grab, pg.world.locate, imaging.save_png

    def grab():
        log.row("seen", what="grab")
        return real_grab()

    def locate(frame, win, template):
        log.row("seen", what="locate")
        return real_locate(frame, win, template)

    def save_png(path, frame):
        log.row("seen", what="png", file=Path(path).name)
        return real_save(path, frame)

    pg.world.grab, pg.world.locate = grab, locate
    pg.world.popup_button = lambda frame, win: log.row("seen", what="popup_art") and None
    monkeypatch.setattr(imaging, "save_png", save_png)
    monkeypatch.setattr(PR, "activate_pid", lambda pid: log.row("seen", what="activate"))
    monkeypatch.setattr(B, "list_windows", lambda onscreen_only=True: log.row("seen", what="list_windows") and [])


def in_match_rows(log):
    """The rows from the READY click until the guard goes off (or the log's end)."""
    rows = log.rows
    start = next(i for i, r in enumerate(rows) if r["kind"] == "click" and r["name"] == "arena.ready")
    end = next((i for i, r in enumerate(rows) if r["kind"] == "in_match_guard" and r["on"] is False), len(rows))
    return rows[start:end]


TRANSITION = ("CTransitionScreen",)
WIN_DICT = {"id": None, "x": 0.0, "y": 0.0, "w": 1089.0, "h": 770.0, "owner": "", "title": ""}


@pytest.mark.parametrize("end", ["moves_on", "home"])
def test_no_capture_from_ready_through_the_end_and_rematch_screens(monkeypatch, tmp_path, end):
    steps = arena_route(1, hud_polls=4)
    if end == "moves_on":  # match 2: the end screen went to the rematch screen by itself (a transition between)
        steps += [S("END_GAME", END, polls=1), S("LOADING", TRANSITION, polls=2), S("UNKNOWN", POSTMATCH)]
    else:  # the end screen waits for its home click
        steps += [S("END_GAME", END), S("UNKNOWN", POSTMATCH)]
    steps += [S("MAIN_MENU", MM, detect="MAIN_MENU")]
    fake, pg, log, shots = make(steps, tmp_path)
    watch_captures(monkeypatch, pg, log)
    pg.enter_arena(LOADOUT, shots_dir=shots)
    assert pg.match_window() == WIN_DICT  # the live session's window: the last capture before READY
    pg.leave_match(to_menu=True, wait_end_s=60.0)
    inside = in_match_rows(log)
    assert [r for r in inside if r["kind"] in ("seen", "capture")] == []
    assert not log.kinds("capture_refused")  # nothing in the walk even asked for one
    assert log.kinds("in_match_guard")[-1]["on"] is False and not pg.nav.in_match
    assert [r["name"] for r in inside if r["kind"] == "click"] == \
        ["arena.ready", "match.rules_popup_close"] + (["end.home"] if end == "home" else []) + ["postmatch.back"]
    pts = {r["name"]: (r["x"], r["y"]) for r in inside if r["kind"] == "click"}
    assert pts["postmatch.back"] == PR.POSTMATCH_BACK == (71.0, 708.0)
    assert pts["match.rules_popup_close"] == PR.RULES_CLOSE
    assert fake.cur["classes"] == MM and log.kinds("left_match")[-1]["memscreen_only"] is True
    # before READY the lobby shot was taken (and the menu's detector may capture again once the match is left)
    assert any(r["kind"] == "seen" and r.get("file") == "lobby_loadout.png" for r in log.rows)
    assert {p.name for p in shots.iterdir()} == {PR.ARENA_REF}  # the reference set is read-only
    assert {p.name for p in (tmp_path / "nav").glob("*.png")} == {"lobby_loadout.png"}


def test_a_capture_asked_for_in_the_match_is_refused_and_logged(tmp_path):
    fake, pg, log, shots = make(arena_route(0), tmp_path)
    pg.enter_arena(LOADOUT, shots_dir=shots)
    with pytest.raises(PR.CaptureRefused):
        pg.nav.grab()
    assert pg.nav.find("probe", ["lobby_screen/ready_icon"]) is None
    assert pg.nav.keep("in_match_arena.png", "x") is False
    assert [r["what"] for r in log.kinds("capture_refused")] == ["grab", "find probe", "shot in_match_arena.png"]
    assert not (shots / "in_match_arena.png").exists()


def test_a_surrender_in_the_match_uses_fixed_points_only(monkeypatch, tmp_path):
    surrender = HUD + ("CConfirmationScreen",)
    steps = arena_route(0) + [S("POPUP", surrender), S("END_GAME", END), S("UNKNOWN", POSTMATCH),
                              S("MAIN_MENU", MM, detect="MAIN_MENU")]
    fake, pg, log, shots = make(steps, tmp_path)
    watch_captures(monkeypatch, pg, log)
    pg.enter_arena(LOADOUT, shots_dir=shots)
    pg.leave_match(to_menu=True, wait_end_s=0.0)
    inside = in_match_rows(log)
    assert [r for r in inside if r["kind"] in ("seen", "capture", "capture_refused")] == []
    assert [r["name"] for r in inside if r["kind"] == "click"] == \
        ["arena.ready", "match.rules_popup_close", "hud.quit", "quit.confirm", "end.home", "postmatch.back"]
    assert not (tmp_path / "nav" / "nav_quit_popup.png").exists()


def test_the_game_exiting_on_the_rematch_screen_is_a_normal_end(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R
    from bloonsim.screen.imaging import save_png

    seen = {}

    def fake_session(a, *, probe, opener, confirm, out, window_finder, sink=None):
        seen["window"] = window_finder()
        sink.append({"ended": "match ended", "final": {"result": "loss", "my_lives": 0, "opp_lives": 120}})
        return R.EXIT_OK

    monkeypatch.setattr(R, "_session", fake_session)
    steps = arena_route(1, hud_polls=4) + [S("END_GAME", END, polls=1), S("LOADING", TRANSITION, polls=2),
                                           S("UNKNOWN", POSTMATCH, exited=True)]
    (tmp_path / "shots").mkdir()
    save_png(tmp_path / "shots" / PR.ARENA_REF, carousel(0))
    store = {}

    def factory(nav_dir, **kw):
        fake = ExitingGame(steps)
        trace = FakeTrace(fake, list(LOADOUT) + ["MonkeyVillage"], place_after=999)
        log = Log()
        g = PR.PracticeGame(world(fake, Clock(), trace), nav_dir, log, echo=None, timeouts=kw.get("timeouts"))
        watch_captures(monkeypatch, g, log)
        store.update(fake=fake, game=g, log=log)
        return g

    lines = []
    rc = R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE, "--loadout",
                            ",".join(LOADOUT)), out=lines.append, confirm=no_stdin, arena_game=factory)
    assert rc == R.EXIT_OK, lines
    assert seen["window"] == WIN_DICT
    log = store["log"]
    assert [r for r in in_match_rows(log) if r["kind"] in ("seen", "capture", "capture_refused")] == []
    block = json.loads((tmp_path / "sum.json").read_text())["arena"]
    assert block["left"] == "game exited after the match" and block["result"] == "loss"
    assert block["shots"] == ["lobby_loadout.png"] and block["end_shot"] is None
    assert "arena: the game exited after the match" in lines
    # the session's nav dir holds the run's shot; the reference set (--shots-dir) is never written
    assert {p.name for p in (tmp_path / "shots").iterdir()} == {PR.ARENA_REF}
    assert (tmp_path / "nav" / "lobby_loadout.png").is_file()


def test_no_opponent_within_the_queue_wait_stops_and_nothing_started(tmp_path):
    steps = arena_route(0)
    steps[3] = S("MAIN_MENU", CONNECTING)  # matchmaking forever
    fake, pg, log, shots = make(steps, tmp_path, queue_s=30.0)
    with pytest.raises(PR.Abort, match="arena: opponent"):
        pg.enter_arena(LOADOUT, shots_dir=shots)
    assert not pg.nav.lobby_reached and not pg.nav.started
    assert clicks(log)[-1] == "arena.room_enter"


def test_launch_passes_matchmaking_and_the_online_file_and_the_pgrep_check_refuses(tmp_path):
    fp = FakeProcess(problems=["another BTDB-Steam is running (pid 5)"])
    with pytest.raises(PR.LaunchRefused, match="another BTDB-Steam"):
        PR.PracticeGame.launch(tmp_path, log=Log(), process=fp, echo=lambda s: None, allow_matchmaking=True,
                               online_file=True)
    assert fp.launched == []

    def world_factory(proc, *, stop_file, log, echo):
        return PR.World(proc=proc, read_screen=None, grab=None,
                        backend=SimpleNamespace(wait_ready=lambda t, alive=None: (True, "")))

    fp = FakeProcess(ready=Ready(True))
    PR.PracticeGame.launch(tmp_path, log=Log(), process=fp, echo=lambda s: None, world_factory=world_factory,
                           allow_matchmaking=True, online_file=True)
    kw = fp.launched[0]
    assert kw["allow_matchmaking"] is True and kw["online_file"] is True and kw["features"] == "trace,ring,screen,input"


# ------------------------------------------------------------------------------------------------------------------
# python -m bloonsim.live.run arena
# ------------------------------------------------------------------------------------------------------------------
LINE = "I accept the ban risk"


def _arena_args(tmp_path, *extra):
    return ["arena", "--calib", str(tmp_path / "calib_{map}_{side}.json"), "--session-dir", str(tmp_path),
            "--trace-dir", str(tmp_path), "--workers", "0", "--shots-dir", str(tmp_path / "shots"),
            "--actuation-log", str(tmp_path / "act.jsonl"), "--latency-log", str(tmp_path / "lat.jsonl"),
            "--summary", str(tmp_path / "sum.json"), "--quiet", *extra]


@pytest.fixture(autouse=True)
def session_root(monkeypatch, tmp_path):
    """The default session dirs' root: never the repo's game_data/live_sessions in a test."""
    import bloonsim.live.run as R

    root = tmp_path / "live_sessions"
    monkeypatch.setattr(R, "DEFAULT_SESSION_ROOT", root)
    return root


@pytest.fixture
def mode_file(monkeypatch, tmp_path):
    import bloonsim.live.run as R

    p = tmp_path / "btdb_recorder.mode"
    p.write_text("matchmaking\n")
    monkeypatch.setattr(R, "MODE_FILE", p)
    return p


def no_stdin(prompt):
    raise AssertionError(f"asked on stdin: {prompt}")


def factory_for(steps, store, ref=carousel(0)):
    def factory(nav_dir, **kw):
        store.setdefault("launches", []).append(kw)
        fake = ArenaGame(steps)
        trace = FakeTrace(fake, list(LOADOUT) + ["MonkeyVillage"], place_after=999)
        g = PR.PracticeGame(world(fake, Clock(), trace), nav_dir, Log(), echo=None, timeouts=kw.get("timeouts"))
        store["fake"], store["game"] = fake, g
        return g

    if ref is not None:
        from bloonsim.screen.imaging import save_png

        store["ref_writer"] = lambda d: (d.mkdir(parents=True, exist_ok=True), save_png(d / PR.ARENA_REF, ref))
    return factory


@pytest.mark.parametrize("extra,setup", [
    (["--online", "--accept-ban-risk", LINE], None),  # no --armed
    (["--armed", "--accept-ban-risk", LINE], None),  # no --online
    (["--armed", "--online", "--matches", "2", "--accept-ban-risk", LINE], None),
    (["--armed", "--online", "--allow-private", "--accept-ban-risk", LINE], None),
    (["--armed", "--online", "--accept-ban-risk", LINE], "stop"),
    (["--armed", "--online", "--accept-ban-risk", LINE], "mode_default"),
    (["--armed", "--online", "--accept-ban-risk", LINE], "mode_missing"),
    (["--armed", "--online", "--accept-ban-risk", "I accept"], None),  # a wrong line
    (["--armed", "--online"], "eof"),  # no line on stdin
    (["--armed", "--online", "--accept-ban-risk", LINE], "started"),
    (["--armed", "--online", "--accept-ban-risk", LINE], "three_attempts"),
])
def test_every_lock_refuses_before_any_launch(tmp_path, mode_file, extra, setup):
    import bloonsim.live.run as R

    once = tmp_path / "nav" / "arena_once.json"
    confirm = no_stdin
    if setup == "stop":
        (tmp_path / "STOP").write_text("")
    elif setup == "mode_default":
        mode_file.write_text("default\n")
    elif setup == "mode_missing":
        mode_file.unlink()
    elif setup == "eof":
        def confirm(prompt):
            raise EOFError
    elif setup == "started":
        once.parent.mkdir(parents=True)
        once.write_text(json.dumps({"attempts": 1, "started": True, "started_session": "s1"}))
    elif setup == "three_attempts":
        once.parent.mkdir(parents=True)
        once.write_text(json.dumps({"attempts": 3, "started": False}))
    store = {}
    lines = []
    rc = R.main(_arena_args(tmp_path, *extra), out=lines.append, confirm=confirm,
                arena_game=factory_for([], store))
    assert rc == R.EXIT_REFUSED, lines
    assert "launches" not in store


def test_a_refused_launch_counts_as_an_attempt(tmp_path, mode_file):
    import bloonsim.live.run as R

    def refused(nav_dir, **kw):
        raise PR.LaunchRefused("cannot launch: another BTDB-Steam is running (pid 5)")

    for k in range(1, 4):
        rc = R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE), out=lambda s: None,
                    confirm=no_stdin, arena_game=refused)
        assert rc == R.EXIT_NAV
        once = json.loads((tmp_path / "nav" / "arena_once.json").read_text())
        assert once["attempts"] == k and not once.get("started")
    assert R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE), out=lambda s: None,
                  confirm=no_stdin, arena_game=refused) == R.EXIT_REFUSED
    block = json.loads((tmp_path / "sum.json").read_text())["arena"]
    assert "another BTDB-Steam" in block["stop"]


def test_default_loadout_has_no_manual_aim_tower(tmp_path, mode_file):
    """[live-no-manual-aim] Without ``--loadout`` the arena (and practice) lobby picks ``default_live_loadout``: the
    table's pooled choice with the Dartling / Mortar rows skipped (owner rule 2026-11-03), not the harness's
    pooled row; the arena block records it."""
    import bloonsim.live.run as R
    from bloonsim.decision import loadouts as Lo

    lo = R.default_live_loadout()
    assert not set(lo) & set(Lo.MANUAL_AIM_TOWERS) and len(lo) == Lo.SELECTABLE
    assert lo == tuple(Lo.choice("practice", "left", exclude=Lo.MANUAL_AIM_TOWERS)["towers"])
    assert lo == ("BananaFarm", "Bloonchipper", "MonkeyAce")

    def refused(nav_dir, **kw):
        raise PR.LaunchRefused("cannot launch: planted")

    lines = []
    assert R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE), out=lines.append,
                  confirm=no_stdin, arena_game=refused) == R.EXIT_NAV
    block = json.loads((tmp_path / "sum.json").read_text())["arena"]
    assert block["loadout"] == list(lo)
    assert any(s.startswith(f"loadout: {','.join(lo)} ") for s in lines), lines


def test_arena_launch_enter_session_leave_quit_and_never_a_second_match(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    seen = {}

    def fake_session(a, *, probe, opener, confirm, out, window_finder, sink=None):
        seen["online_line"] = confirm("armed in a live online Arena match: ...")
        seen["online"], seen["armed"], seen["max_ticks"] = a.online, a.armed, a.max_ticks
        sink.append({"ended": "match ended", "final": {"result": "loss", "my_lives": 0, "opp_lives": 120}})
        return R.EXIT_OK

    monkeypatch.setattr(R, "_session", fake_session)
    store = {}
    # match 1's way out: no CEndGameScreen, the rematch screen (CLobbyScreen alone) and its BACK
    steps = arena_route(1, hud_polls=4) + [S("UNKNOWN", POSTMATCH), S("MAIN_MENU", MM, detect="MAIN_MENU")]
    factory = factory_for(steps, store)
    store["ref_writer"](tmp_path / "shots")
    lines = []
    rc = R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE, "--max-ticks", "60000",
                            "--loadout", ",".join(LOADOUT)),
                out=lines.append, confirm=no_stdin, arena_game=factory)
    assert rc == R.EXIT_OK, lines
    kw = store["launches"][0]
    assert kw["allow_matchmaking"] is True and kw["online_file"] is True and kw["stop_file"] == tmp_path / "STOP"
    assert seen == {"online_line": LINE, "online": True, "armed": True, "max_ticks": 60000}
    fake = store["fake"]
    assert fake.quit_calls == 1 and fake.cur["classes"] == MM
    names = clicks(store["game"].log)
    assert names[-1] == "postmatch.back" and "hud.quit" not in names  # the match ended by itself: no surrender
    assert not (tmp_path / "shots" / "end_loss.png").exists()  # no capture in the match
    block = json.loads((tmp_path / "sum.json").read_text())["arena"]
    assert block["result"] == "loss" and block["end_shot"] is None and block["entered"]
    assert block["left"] == "ok" and block["quit"] == "term" and block["arena"] == "Yellow Stadium"
    assert block["shots"] == ["lobby_loadout.png"]
    once = json.loads((tmp_path / "nav" / "arena_once.json").read_text())
    assert once["started"] is True and once["attempts"] == 1
    # never a second match in this session dir
    store2 = {}
    lines2 = []
    assert R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE), out=lines2.append,
                  confirm=no_stdin, arena_game=factory_for(steps, store2)) == R.EXIT_REFUSED
    assert "launches" not in store2
    assert any(s.startswith("refusing arena: the one arena match was played already") and f"session dir {tmp_path}"
               in s for s in lines2), lines2


# ------------------------------------------------------------------------------------------------------------------
# the end-of-session reading (<summary's folder>/reading.md)
# ------------------------------------------------------------------------------------------------------------------
PLANTED_MD = "# Match reading: planted\n\n## 6. Classification\n\nThe fatal moment: **rush01**. Class: **verdict**.\n"


def _fake_tool(calls, *, fail=None):
    """``tools/match_reading.py`` stand-in: records the (trace, session) it was asked for."""

    def read_match(trace=None, session=None, *, sim=True, **kw):
        calls.append((trace, session, sim))
        if fail is not None:
            raise fail
        return {"classification": {"class": "verdict", "fix": "rebuild the position before the fatal moment"}}

    return SimpleNamespace(read_match=read_match, markdown=lambda R: PLANTED_MD)


def _arena_run(monkeypatch, tmp_path, *extra, session_raises=None):
    """A whole arena run on the fake game (the session faked: a lost match), the session folder = tmp_path."""
    import bloonsim.live.run as R

    def fake_session(a, *, probe, opener, confirm, out, window_finder, sink=None):
        if session_raises is not None:
            raise session_raises
        sink.append({"ended": "match ended", "final": {"result": "loss", "my_lives": 0, "opp_lives": 120}})
        return R.EXIT_OK

    monkeypatch.setattr(R, "_session", fake_session)
    store = {}
    steps = arena_route(1, hud_polls=4) + [S("UNKNOWN", POSTMATCH), S("MAIN_MENU", MM, detect="MAIN_MENU")]
    factory = factory_for(steps, store)
    store["ref_writer"](tmp_path / "shots")
    lines = []
    try:
        rc = R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE, *extra),
                    out=lines.append, confirm=no_stdin, arena_game=factory)
    except Exception as e:  # the bot's error goes on up (after the quit and the reading)
        rc = e
    return rc, lines, store


def _plant_traces(sdir):
    import os

    v = sdir / "traces" / "validation"
    v.mkdir(parents=True)
    old, new = v / "btdb_old_patch_Arena_m1.btrace", v / "btdb_new_patch_Arena_m1.btrace"
    for p, t in ((old, 1_000_000), (new, 2_000_000)):
        p.write_bytes(b"x")
        os.utime(p, (t, t))
    return new


def test_session_end_writes_the_reading_of_the_newest_trace(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    newest = _plant_traces(tmp_path)
    calls = []
    monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool(calls))
    rc, lines, store = _arena_run(monkeypatch, tmp_path)
    assert rc == R.EXIT_OK, lines
    assert calls == [(newest, tmp_path, True)]
    text = (tmp_path / "reading.md").read_text()
    assert "Class: **verdict**." in text and text.rstrip().endswith("Class: **verdict**.")
    assert f"with the trace `{newest.name}`" in text.split("# Match reading")[0]
    assert lines[-1] == (f"reading: {tmp_path / 'reading.md'} (class verdict; first fix: rebuild the position "
                         "before the fatal moment)")
    assert store["fake"].quit_calls == 1


def test_no_trace_reads_without_one_and_says_so(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    calls = []
    monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool(calls))
    rc, lines, _ = _arena_run(monkeypatch, tmp_path)
    assert rc == R.EXIT_OK and calls == [(None, tmp_path, True)]
    head = (tmp_path / "reading.md").read_text().split("# Match reading")[0]
    assert "> No .btrace in" in head and "the reading ran without a trace" in head


@pytest.mark.parametrize("where", ["read", "tool_import"])
def test_a_failed_reading_is_a_header_line_and_the_run_still_quits(monkeypatch, tmp_path, mode_file, where):
    import bloonsim.live.run as R

    _plant_traces(tmp_path)
    if where == "read":
        monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool([], fail=ValueError("planted failure")))
    else:
        def broken():
            raise ImportError("planted failure")

        monkeypatch.setattr(R, "_match_reading_tool", broken)
    rc, lines, store = _arena_run(monkeypatch, tmp_path)
    assert rc == R.EXIT_OK, lines
    assert store["fake"].quit_calls == 1
    text = (tmp_path / "reading.md").read_text()
    err = "ValueError: planted failure" if where == "read" else "ImportError: planted failure"
    assert text.splitlines()[0].startswith("<!-- written by `bloonsim.live.run arena`")
    assert f"> The reading failed: {err}" in text and "Class:" not in text
    assert lines[-1] == f"reading: {tmp_path / 'reading.md'} (failed: {err})"
    assert json.loads((tmp_path / "sum.json").read_text())["arena"]["quit"] == "term"


def test_the_bots_error_still_gets_a_reading_and_goes_on_up(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    calls = []
    monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool(calls))
    rc, lines, store = _arena_run(monkeypatch, tmp_path, session_raises=RuntimeError("the bot crashed"))
    assert isinstance(rc, RuntimeError) and store["fake"].quit_calls == 1
    assert len(calls) == 1 and (tmp_path / "reading.md").is_file() and lines[-1].startswith("reading: ")


def test_ctrl_c_in_the_session_still_gets_a_reading(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    calls = []
    monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool(calls))
    rc, lines, store = _arena_run(monkeypatch, tmp_path, session_raises=KeyboardInterrupt())
    assert rc == R.EXIT_NAV and "arena: interrupted" in lines and store["fake"].quit_calls == 1
    assert len(calls) == 1 and (tmp_path / "reading.md").is_file()


def test_no_reading_writes_nothing(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    _plant_traces(tmp_path)
    calls = []
    monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool(calls))
    rc, lines, store = _arena_run(monkeypatch, tmp_path, "--no-reading")
    assert rc == R.EXIT_OK and calls == [] and not (tmp_path / "reading.md").exists()
    assert not any(s.startswith("reading:") for s in lines) and store["fake"].quit_calls == 1


def test_no_reading_before_the_match_started(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    calls = []
    monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool(calls))
    store = {}
    steps = arena_route(0)
    steps[3] = S("MAIN_MENU", CONNECTING)  # matchmaking forever: stopped before any match
    factory = factory_for(steps, store)
    store["ref_writer"](tmp_path / "shots")
    rc = R.main(_arena_args(tmp_path, "--armed", "--online", "--accept-ban-risk", LINE, "--queue-s", "1"),
                out=lambda s: None, confirm=no_stdin, arena_game=factory)
    assert rc == R.EXIT_NAV and calls == [] and not (tmp_path / "reading.md").exists()


def test_the_interactive_line_is_asked_when_not_given(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    asked = []

    def confirm(prompt):
        asked.append(prompt)
        return LINE

    def refused(nav_dir, **kw):
        raise PR.LaunchRefused("cannot launch: Steam is not running")

    assert R.main(_arena_args(tmp_path, "--armed", "--online"), out=lambda s: None, confirm=confirm,
                  arena_game=refused) == R.EXIT_NAV
    assert len(asked) == 1 and LINE in asked[0]


# ------------------------------------------------------------------------------------------------------------------
# --session-dir: every per-session path defaults into one folder; one match per folder
# ------------------------------------------------------------------------------------------------------------------
GO = ("--armed", "--online", "--accept-ban-risk", LINE)
PATH_KEYS = ("session_dir", "trace_dir", "nav_dir", "once_file", "summary", "latency_log", "decision_log",
             "actuation_log")


def _bare_args(tmp_path, *extra):
    """Only what a session dir cannot default: the calibration, the shots (reference) dir."""
    return ["arena", "--calib", str(tmp_path / "calib_{map}_{side}.json"), "--workers", "0",
            "--shots-dir", str(tmp_path / "shots"), "--quiet", *GO, *extra]


def _full_run(monkeypatch, tmp_path, *extra):
    """A whole arena run on the fake game; returns (rc, printed lines, the store, the paths the session saw)."""
    import bloonsim.live.run as R

    seen = {}

    def fake_session(a, *, probe, opener, confirm, out, window_finder, sink=None):
        seen.update({k: getattr(a, k) for k in PATH_KEYS})
        sink.append({"ended": "match ended", "final": {"result": "win", "my_lives": 50, "opp_lives": 0}})
        return R.EXIT_OK

    monkeypatch.setattr(R, "_session", fake_session)
    monkeypatch.setattr(R, "_match_reading_tool", lambda: _fake_tool([]))
    store = {}
    steps = arena_route(1, hud_polls=4) + [S("UNKNOWN", POSTMATCH), S("MAIN_MENU", MM, detect="MAIN_MENU")]
    factory = factory_for(steps, store)
    store["ref_writer"](tmp_path / "shots")
    lines = []
    rc = R.main(_bare_args(tmp_path, *extra), out=lines.append, confirm=no_stdin, arena_game=factory)
    return rc, lines, store, seen


def _refused_launch(store):
    def refused(nav_dir, **kw):
        store.setdefault("launches", []).append((nav_dir, kw))
        raise PR.LaunchRefused("cannot launch: Steam is not running")

    return refused


def test_every_session_path_defaults_into_the_session_dir(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    sdir = tmp_path / "match2"
    rc, lines, store, seen = _full_run(monkeypatch, tmp_path, "--session-dir", str(sdir))
    assert rc == R.EXIT_OK, lines
    assert f"session dir {sdir}" in lines
    assert seen == {"session_dir": str(sdir), "trace_dir": str(sdir / "traces"), "nav_dir": str(sdir / "nav"),
                    "once_file": str(sdir / "nav" / "arena_once.json"), "summary": str(sdir / "summary.json"),
                    "latency_log": str(sdir / "lat.jsonl"), "decision_log": str(sdir / "dec.jsonl.gz"),
                    "actuation_log": str(sdir / "act.jsonl")}
    kw = store["launches"][0]
    assert kw["trace_dir"] == str(sdir / "traces") and kw["stop_file"] == sdir / "traces" / "STOP"
    once = json.loads((sdir / "nav" / "arena_once.json").read_text())
    assert once["started"] is True and once["attempts"] == 1 and once["session_dir"] == str(sdir)
    block = json.loads((sdir / "summary.json").read_text())["arena"]
    assert block["session_dir"] == str(sdir) and block["nav_dir"] == str(sdir / "nav")
    assert block["once_file"] == str(sdir / "nav" / "arena_once.json") and block["result"] == "win"
    assert (sdir / "reading.md").is_file() and lines[-1] == (f"reading: {sdir / 'reading.md'} (class verdict; "
                                                              "first fix: rebuild the position before the fatal "
                                                              "moment)")
    assert not (tmp_path / "live_sessions").exists()  # no default dir when one is given


def test_a_second_run_in_the_same_session_dir_is_refused_a_new_one_launches(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    sdir = tmp_path / "match2"
    rc, lines, _, _ = _full_run(monkeypatch, tmp_path, "--session-dir", str(sdir))
    assert rc == R.EXIT_OK, lines
    store, lines = {}, []
    assert R.main(_bare_args(tmp_path, "--session-dir", str(sdir)), out=lines.append, confirm=no_stdin,
                  arena_game=_refused_launch(store)) == R.EXIT_REFUSED
    assert "launches" not in store
    once_path = sdir / "nav" / "arena_once.json"
    refusal = [s for s in lines if s.startswith("refusing arena: the one arena match was played already")]
    assert len(refusal) == 1 and str(once_path) in refusal[0] and f"session dir {sdir}" in refusal[0], lines
    # a fresh session dir allows exactly one new launch
    new = tmp_path / "match3"
    assert R.main(_bare_args(tmp_path, "--session-dir", str(new)), out=lambda s: None, confirm=no_stdin,
                  arena_game=_refused_launch(store)) == R.EXIT_NAV
    assert len(store["launches"]) == 1 and store["launches"][0][0] == new / "nav"
    assert json.loads((new / "nav" / "arena_once.json").read_text())["attempts"] == 1
    assert json.loads(once_path.read_text())["attempts"] == 1  # the played dir untouched


def test_the_default_session_dir_is_new_created_and_unique(tmp_path, mode_file, session_root):
    import bloonsim.live.run as R

    store, seen_dirs = {}, []
    for _ in range(2):
        lines = []
        assert R.main(_bare_args(tmp_path), out=lines.append, confirm=no_stdin,
                      arena_game=_refused_launch(store)) == R.EXIT_NAV
        printed = [s[len("session dir "):] for s in lines if s.startswith("session dir ")]
        assert len(printed) == 1
        seen_dirs.append(Path(printed[0]))
    a, b = seen_dirs
    assert a != b and a.parent == b.parent == session_root
    assert a.name.startswith("arena_") and b.name.startswith(a.name)  # same second: arena_<t>_2
    for d in seen_dirs:
        assert d.is_dir()
        once = json.loads((d / "nav" / "arena_once.json").read_text())
        assert once["attempts"] == 1 and once["session_dir"] == str(d)
        assert json.loads((d / "summary.json").read_text())["arena"]["session_dir"] == str(d)
    assert [x[0] for x in store["launches"]] == [a / "nav", b / "nav"]
    assert [x[1]["trace_dir"] for x in store["launches"]] == [str(a / "traces"), str(b / "traces")]


def test_new_session_dir_names(tmp_path):
    import bloonsim.live.run as R

    t = 1_793_750_400.0  # 2026-11-04T00:00:00Z
    first = R.new_arena_session_dir(tmp_path, now=t)
    assert first == tmp_path / "arena_20261104T000000Z" and not first.exists()  # created by cmd_arena, not here
    first.mkdir()
    assert R.new_arena_session_dir(tmp_path, now=t) == tmp_path / "arena_20261104T000000Z_2"
    (tmp_path / "arena_20261104T000000Z_2").mkdir()
    assert R.new_arena_session_dir(tmp_path, now=t) == tmp_path / "arena_20261104T000000Z_3"


def test_refused_by_a_flag_creates_no_session_dir(tmp_path, mode_file, session_root):
    import bloonsim.live.run as R

    args = [x for x in _bare_args(tmp_path) if x != "--online"]
    assert R.main(args, out=lambda s: None, confirm=no_stdin, arena_game=_refused_launch({})) == R.EXIT_REFUSED
    assert not session_root.exists()


def test_explicit_paths_override_the_session_dir(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    sdir, other = tmp_path / "match2", tmp_path / "elsewhere"
    rc, lines, store, seen = _full_run(
        monkeypatch, tmp_path, "--session-dir", str(sdir), "--summary", str(other / "s.json"),
        "--nav-dir", str(other / "navx"), "--decision-log", str(other / "d.jsonl.gz"),
        "--trace-dir", str(other / "tr"), "--latency-log", str(other / "l.jsonl"))
    assert rc == R.EXIT_OK, lines
    assert seen == {"session_dir": str(sdir), "trace_dir": str(other / "tr"), "nav_dir": str(other / "navx"),
                    "once_file": str(other / "navx" / "arena_once.json"), "summary": str(other / "s.json"),
                    "latency_log": str(other / "l.jsonl"), "decision_log": str(other / "d.jsonl.gz"),
                    "actuation_log": str(sdir / "act.jsonl")}
    assert store["launches"][0]["stop_file"] == other / "tr" / "STOP"
    assert json.loads((other / "navx" / "arena_once.json").read_text())["started"] is True
    assert json.loads((other / "s.json").read_text())["arena"]["session_dir"] == str(sdir)
    assert (sdir / "reading.md").is_file()  # the reading belongs to the session dir
    # an explicit once file wins over <nav dir>/arena_once.json
    once = tmp_path / "once.json"
    once.write_text(json.dumps({"attempts": 1, "started": True, "started_session": "s9"}))
    store2, lines2 = {}, []
    assert R.main(_bare_args(tmp_path, "--session-dir", str(tmp_path / "match4"), "--once-file", str(once)),
                  out=lines2.append, confirm=no_stdin, arena_game=_refused_launch(store2)) == R.EXIT_REFUSED
    assert "launches" not in store2 and any(str(once) in s and "s9" in s for s in lines2)


def test_pending_buttons_are_refused_at_submit_and_not_capped():
    """The arena HUD's send panel is pending: a SendBloons can only fail before any input, so the actuator writes a
    ``pending:`` row and does not count it towards the rate / action caps (else the bot's eco sends disarm it)."""
    from bloonsim.live.actuate import MemoryActionPlanner, ScreenActuator
    from bloonsim.match.actions import PlaceTower, SendBloons
    from bloonsim.screen.actuator import DryRunBackend

    layout = SimpleNamespace(name="tablet", options={"pending_buttons": ["send_panel", "send:", "ability"]})
    planner = MemoryActionPlanner.__new__(MemoryActionPlanner)
    planner.calib = SimpleNamespace(layout=layout)
    assert "send_panel" in planner.pending_reason(SendBloons("RedGroup1"))
    assert planner.pending_reason(PlaceTower("DartMonkey", 10.0, 10.0)) is None

    submitted = []
    ex = SimpleNamespace(backend=DryRunBackend(echo=False), planner=planner, clock=lambda: 0.0, verify=False,
                         submit=lambda action: submitted.append(action) or SimpleNamespace(seq=len(submitted)))
    act = ScreenActuator(SimpleNamespace(), ex, max_rate_s=1.0, max_actions=3, dry_run=True)
    for _ in range(50):
        assert act.submit(SendBloons("RedGroup1"), decision=1, tick=10, early=False) is None
    assert act.disarmed is None and submitted == [] and act.pending == {"SendBloons": 50}
    assert all(r["reason"].startswith("pending: ") for r in act.rows)
    act.submit(PlaceTower("DartMonkey", 10.0, 10.0), decision=2, tick=11, early=False)
    assert len(submitted) == 1 and act.summary()["pending"] == {"SendBloons": 50}


# ------------------------------------------------------------------------------------------------------------------
# --ui: Navigator2 over the UI tree (test_navigator2's fake game: its snapshots are ui_tree.Snapshots built from the
# fixtures/ui screens; it is the tree and the input), the old navigator only as the fallback before the match
# ------------------------------------------------------------------------------------------------------------------
import test_navigator2 as N2T  # noqa: E402


def ui_make(tmp_path, *, start: str = "menu", tree_kw: dict | None = None):
    """A PracticeGame whose process / screen segment / capture is a practice fake that must never be used (no
    input, no capture), and test_navigator2's fake game as the UI tree and input on one clock."""
    clock = N2T.Clock()
    tree = N2T.FakeGame(start, clock, **(tree_kw or {"queue_s": 20}))
    proc = FakeGame([S("MAIN_MENU", MM, detect="MAIN_MENU")])
    w = world(proc, clock, FakeTrace(proc, list(N2T.LOADOUT), place_after=999))

    def no_grab():
        raise AssertionError("a capture on the --ui path")

    w.grab = no_grab
    log = Log()
    pg = PR.PracticeGame(w, tmp_path / "nav", log, echo=None,
                         timeouts=PR.Timeouts(queue_s=120.0, match_start_s=180.0))
    return tree, proc, pg, log


def test_ui_arena_route_into_the_match_and_out_without_fixed_points(tmp_path):
    import bloonsim.live.run as R

    tree, proc, pg, log = ui_make(tmp_path)
    g = R.UIGame(pg, tree=tree, input=tree)
    r = g.enter_arena(N2T.LOADOUT, shots_dir=tmp_path / "shots")
    assert r.ok and r.role == "game", r
    assert tree.entered_rooms == ["Yellow Stadium"]  # by its title, never the club card
    assert tree.lobby.slots == N2T.LOADOUT and tree.lobby.ready_t is not None
    assert tree.screen == "game" and tree.popup is None  # the rules popup closed by its Continue
    assert "rules_continue" in N2T.clicked(tree) and "dont_show" not in N2T.clicked(tree)
    assert pg.nav.lobby_reached and pg.nav.started and pg.nav.in_match
    assert pg.loadout == list(N2T.LOADOUT)  # the trace's loadout check as before
    assert [x["step"] for x in log.kinds("ui_goal")] == ["enter arena", "pick loadout", "wait match start"]
    assert not log.kinds("click") and proc.inputs == []  # no fixed point, nothing through the old navigator
    assert not log.kinds("nav_fallback") and N2T.paced(tree)
    # the match ends by itself: the end screen moves to the rematch lobby, its Quit, then back to the main menu
    tree.goto("end_arena")
    r = g.leave_match(to_menu=True, wait_end_s=60.0)
    assert r.ok and r.role == "menu" and tree.screen == "menu", r
    assert "rematch_quit" in N2T.clicked(tree) and "rematch_button" not in N2T.clicked(tree)
    assert "quit_flag" not in N2T.clicked(tree)  # no surrender
    assert not pg.nav.in_match and proc.inputs == []


def test_ui_practice_route_confirm_pick_ready_and_surrender(tmp_path):
    import bloonsim.live.run as R

    tree, proc, pg, log = ui_make(tmp_path, tree_kw={"rules": False})
    g = R.UIGame(pg, tree=tree, input=tree)
    g.enter_practice(["DartMonkey", "MortarTower", "DartlingGun"])
    assert tree.screen == "game" and "confirm_button" in N2T.clicked(tree)
    assert tree.lobby.slots == ["DartMonkey", "MortarTower", "DartlingGun"]
    g.leave_match(to_menu=True)
    assert tree.screen == "menu" and N2T.clicked(tree)[-3:] == ["quit_flag", "yes_button", "home_button"]
    assert proc.inputs == [] and not log.kinds("click")


def test_ui_tree_never_published_falls_back_to_the_whole_old_route(tmp_path):
    """No snapshot within tree_wait_s before any match screen: Navigator2 hands enter_arena to the old navigator
    (the whole fixed-point route of the tests above: lobby, picks, READY, the match), the lobby goals are done by
    then."""
    import bloonsim.live.run as R

    fake, pg, log, shots = make(arena_route(2), tmp_path)
    tree = N2T.FakeGame("menu", pg.world.clock, available_after=1e9)
    g = R.UIGame(pg, tree=tree, input=tree)
    g.enter_arena(LOADOUT, shots_dir=shots)
    assert fake.cur["classes"] == HUD and pg.nav.lobby_reached and pg.nav.started
    fb = log.kinds("nav_fallback")
    assert [x["goal"] for x in fb] == ["enter_arena"] and "no UI tree snapshot" in fb[0]["why"]
    assert clicks(log)[:2] == ["main_menu.quick_play", "quick_play.battle_arenas"]
    assert "arena.ready" in clicks(log) and tree.clicks == []
    assert [x["via"] for x in log.kinds("ui_goal")] == ["fallback"]


def test_ui_stuck_goal_is_an_abort_and_a_dead_game_is_exited(tmp_path):
    import bloonsim.live.run as R
    from bloonsim.live.navigator2 import NavConfig

    tree, proc, pg, log = ui_make(tmp_path, start="login")
    g = R.UIGame(pg, tree=tree, input=tree, config=NavConfig(tree_wait_s=1.0))
    with pytest.raises(PR.Abort) as e:
        g.enter_arena(N2T.LOADOUT)
    assert not e.value.hard and not pg.nav.lobby_reached and not pg.nav.started
    proc._alive = False
    with pytest.raises(PR.Abort) as e:
        g.leave_match(to_menu=True)
    assert e.value.state == "EXITED" and e.value.hard


def ui_factory_for(store, *, tree_kw=None):
    def factory(nav_dir, **kw):
        store.setdefault("launches", []).append(kw)
        tree, proc, pg, log = ui_make(Path(nav_dir).parent, tree_kw=tree_kw)
        pg.ui_tree, pg.ui_input = tree, tree
        store.update(tree=tree, proc=proc, game=pg, log=log)
        return pg

    return factory


def test_arena_ui_launch_enter_session_leave_quit_and_never_a_second_match(monkeypatch, tmp_path, mode_file):
    """``arena --ui`` end to end on the fake tree: the same locks, once file, session, leave and quit as the old
    route's test above; the walk is Navigator2's (no fixed point, no capture)."""
    import bloonsim.live.run as R

    seen = {}

    def fake_session(a, *, probe, opener, confirm, out, window_finder, sink=None):
        seen["ui"], seen["online_line"] = a.ui, confirm("armed in a live online Arena match: ...")
        store["tree"].goto("end_arena")  # the match ends by itself
        sink.append({"ended": "match ended", "final": {"result": "win", "my_lives": 50, "opp_lives": 0}})
        return R.EXIT_OK

    monkeypatch.setattr(R, "_session", fake_session)
    store = {}
    lines = []
    rc = R.main(_arena_args(tmp_path, "--armed", "--online", "--ui", "--accept-ban-risk", LINE, "--loadout",
                            ",".join(N2T.LOADOUT)), out=lines.append, confirm=no_stdin,
                arena_game=ui_factory_for(store))
    assert rc == R.EXIT_OK, lines
    assert seen == {"ui": True, "online_line": LINE}
    tree, proc = store["tree"], store["proc"]
    assert tree.entered_rooms == ["Yellow Stadium"] and tree.lobby.slots == N2T.LOADOUT
    assert tree.screen == "menu" and proc.quit_calls == 1 and proc.inputs == []
    assert store["log"].kinds("ui_navigation") and not store["log"].kinds("click")
    block = json.loads((tmp_path / "sum.json").read_text())["arena"]
    assert block["result"] == "win" and block["entered"] and block["lobby_reached"]
    assert block["left"] == "ok" and block["quit"] == "term" and block["shots"] == [] and block["end_shot"] is None
    once = json.loads((tmp_path / "nav" / "arena_once.json").read_text())
    assert once["started"] is True and once["attempts"] == 1
    store2 = {}
    assert R.main(_arena_args(tmp_path, "--armed", "--online", "--ui", "--accept-ban-risk", LINE), out=lambda s: None,
                  confirm=no_stdin, arena_game=ui_factory_for(store2)) == R.EXIT_REFUSED
    assert "launches" not in store2


def test_arena_ui_stopped_before_the_match_counts_no_match(monkeypatch, tmp_path, mode_file):
    import bloonsim.live.run as R

    monkeypatch.setattr(R, "_session", lambda *a, **k: pytest.fail("no session before the match"))
    store = {}
    rc = R.main(_arena_args(tmp_path, "--armed", "--online", "--ui", "--accept-ban-risk", LINE), out=lambda s: None,
                confirm=no_stdin, arena_game=ui_factory_for(store, tree_kw={"queue_s": 1e9}))
    assert rc == R.EXIT_NAV
    block = json.loads((tmp_path / "sum.json").read_text())["arena"]
    assert block["stop"].startswith("before the match") and not block["entered"] and block["quit"] == "term"
    once = json.loads((tmp_path / "nav" / "arena_once.json").read_text())
    assert not once.get("started") and once["attempts"] == 1


def test_ui_stop_hook_on_disconnect_screens_and_texts():
    import bloonsim.live.run as R
    from bloonsim.live.ui_tree import FakeUITree, snapshot_from_json

    clock = N2T.Clock()
    tree = N2T.FakeGame("game", clock, rules=False)
    hook = R.UIStopHook(tree)
    assert hook() is None
    tree.popup = "disconnect"
    assert hook() == "disconnect screen CDisconnectScreen" and hook.hits == 1

    def hud(text):
        return snapshot_from_json({"screens": [{"cls": "CGameScreen", "top": True, "widgets": [
            {"cls": "CTextObject", "text": text, "rect": [100, 100, 300, 40], "button": False}]}]})

    for text in ("Your opponent has disconnected, waiting for their response.", "Reconnecting...",
                 "Your connection has been lost, attempting to reconnect..."):
        fake = FakeUITree([hud(text)])
        h = R.UIStopHook(fake)
        assert h() and h() and h.hits == 1, text  # once per snapshot
    assert R.UIStopHook(FakeUITree([hud("$650")]))() is None
    assert R.UIStopHook(FakeUITree([]))() is None  # no tree yet: no reason
    # ui-tree-2: a minimised / overlaid window holds the submissions too (and says why)
    from dataclasses import replace

    from bloonsim.live.ui_tree import W_MINIATURIZED, W_ON_SCREEN, W_READ

    g = replace(FakeUITree.DEFAULT_GEOMETRY, win_state=W_READ | W_ON_SCREEN | W_MINIATURIZED)
    snap = hud("$650")
    snap.geometry = g
    assert R.UIStopHook(FakeUITree([snap]))() == "the game window is not usable for input (minimised, occluded)"


def test_lazy_tree_and_the_ui_window_input():
    import bloonsim.live.run as R
    from bloonsim.live.ui_tree import FakeUITree

    calls = []
    clock = N2T.Clock()

    def attach(names=None):
        calls.append(names)
        if len(calls) == 1:
            raise FileNotFoundError("/btdb_ui")
        return FakeUITree([N2T.FakeGame("menu", clock).snapshot()], geometry=FakeUITree.DEFAULT_GEOMETRY)

    lazy = R.LazyUITree(names="N", attach=attach, retry_s=1.0, clock=clock)
    assert lazy.snapshot() is None and "FileNotFoundError" in lazy.error
    assert lazy.snapshot() is None and len(calls) == 1  # not retried within retry_s
    clock.sleep(1.0)
    assert lazy.snapshot() is not None and calls == ["N", "N"]
    assert lazy.to_window(256.0, 192.0) == (512.0, 412.0)  # the default fake geometry: x2 + the 28 pt title bar
    sent = []
    inner = type("I", (), {"click": lambda self, x, y, b="left": sent.append((x, y)), "key": lambda self, k: None,
                           "move": lambda self, x, y: None, "sleep": lambda self, s: None})()
    ui_in = R.UIWindowInput(inner, lazy)
    ui_in.click(512.0, 412.0)
    with pytest.raises(ValueError):
        ui_in.click(2000.0, 10.0)  # outside the 1024 x 796 window: refused, never sent
    with pytest.raises(ValueError):
        R.UIWindowInput(inner, R.LazyUITree(attach=lambda names=None: (_ for _ in ()).throw(OSError("x")))).click(1, 1)
    from dataclasses import replace

    from bloonsim.live.ui_tree import W_ON_SCREEN, W_READ

    hidden = FakeUITree([], geometry=replace(FakeUITree.DEFAULT_GEOMETRY, win_state=W_READ | W_ON_SCREEN))  # occluded
    with pytest.raises(ValueError, match="not usable"):
        R.UIWindowInput(inner, hidden).click(512.0, 412.0)
    assert sent == [(512.0, 412.0)]

"""Open the game, walk it to the lobby / HUD screens the live bot needs, screenshot each one, quit.  [IO]

The shots land where ``bloonsim.live.lobby`` and the layout work look for them::

    screen_calibration/lobby/<name>.png     one PNG per screen (lossless, the whole game window)
    screen_calibration/lobby/shots.json     per shot: window x / y / w / h (points), backing scale, frame px, time
    screen_calibration/lobby/nav.jsonl      autonomous runs: every screen seen, click sent, capture, stop reason
    screen_calibration/lobby/nav_*.png      autonomous runs: the in-between screens (diagnostics, also in shots.json)
    screen_calibration/lobby/unknown_<state>_<time>.png   the screen an autonomous run stopped on

Usage (from the repo root)::

    python3 -I tools/venv_run.py . tools/take_lobby_shots.py              # autonomous, offline screens, then quit
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --arena --arena-room X,Y   # + the Battle Arena lobby
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --guided     # the owner brings up each screen
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --only settings_version.png weekly_leaderboard.png
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --no-launch  # use the running game (it has the dylib)
    python3 -I tools/venv_run.py . tools/take_lobby_shots.py --list       # just print the list

**Autonomous (default).** Launches the game binary with the recorder dylib (``bloonsim.live.practice.PracticeGame``
over ``bloonsim.btv.process.launch``, features ``trace,screen,input``; no online variable is set), waits for the dylib,
the window and the main menu, then walks: settings (``settings_version.png``), the Weekly Boards
(``weekly_leaderboard.png``, the Battles TV script's route), a Training match (the practice route of
``bloonsim.live.practice.Navigator``, shared with ``python -m bloonsim.live.run practice``: Quick Play -> BATTLE
SCHOOL -> ``nav_battle_school.png`` -> its practice button -> the practice lobby -> Dart Monkey, Mortar, Dartling Gun
picked -> READY! -> ``in_match.png``; a Mortar from the match's own loadout (the trace's setup record) placed on our
field, selected (``in_match_mortar_target.png``), its Set Target button (``--mortar-target``,
``in_match_mortar_aim_screen.png``), the aim screen closed; then the HUD's Quit? flag -> SURRENDER? YES ->
``end_training.png`` -> home), and quits the game. Screens come from the dylib's screen segment
(``bloonsim.btv.memscreen``: the top screen's classes) with fixed waits; buttons are found by the game's own art
(``screenstate.Detector.locate``) or are fixed window points of the 1089 x 770 window (scaled to the real window). The
news / events panel (``CEventsPanelPopup``) and popups over the main menu are dismissed (BACK / close / no / ok) before
every menu step; every screen change and every 4 s of waiting is printed; the main-menu wait stops after 30 s. Input
goes only through the dylib's in-process ring (``InProcBackend`` behind ``GuardedBackend``: the stop file
``game_data/traces/STOP``, pacing, a click cap). Any timeout or unexpected screen saves ``unknown_<state>_<time>.png``,
logs it and quits the game; Ctrl-C and errors quit it too.

**``--arena``** (off by default; matchmaking against a real opponent): Quick Play -> BATTLE ARENAS -> the room at
``--arena-room X,Y`` (window points, read from ``nav_arena.png`` of an earlier run; without it every carousel page is
saved as ``nav_arena_<n>.png``, paging left until a page repeats (it wraps) or 8 pages, and the run stops there) -> the
lobby: ``lobby_loadout.png``; ``lobby_tower_select.png`` / ``lobby_power_select.png`` only when the lobby
click maps (``python -m bloonsim.live.lobby --status``) hold ``slot[0]`` / ``power_slot[0]``; ready ->
``lobby_wait.png``; then NO input at all until the end screen: ``end_loss.png``; quit. Nothing is placed or sent.

**Guided only** (``--guided``): ``end_win.png`` and the three disconnect shots (E5 private match against the second
account). At each prompt: Enter = capture, ``r`` = retake the last one, ``s`` = skip, ``q`` = quit (saved stays).
Keep the window at one size for the whole session (the click maps assume one frame size).
"""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bloonsim.live.practice import (  # noqa: E402 - the navigation shared with `live.run practice`
    AIM_CLOSE, CLASSES, DEFAULT_LOADOUT, FIND_SCORE, QUICK_FIXED, REF_WINDOW, SCHOOL_FIXED, T_BACK, T_QUICK, T_READY,
    Abort, InputClosed, LaunchRefused, Navigator, PracticeGame, ScreenRead, Timeouts, World, load_index, shot_row,
    wait_window_onscreen)

__all__ = ["AIM_CLOSE", "CLASSES", "DEFAULT_LOADOUT", "FIND_SCORE", "QUICK_FIXED", "REF_WINDOW", "SCHOOL_FIXED",
           "Abort", "InputClosed", "Nav", "ScreenRead", "Timeouts", "World", "main", "run_autonomous",
           "wait_window_onscreen"]

STEAM_URL = "steam://rungameid/444640"
DEFAULT_OUT = ROOT / "screen_calibration" / "lobby"
DEFAULT_STOP = ROOT / "game_data" / "traces" / "STOP"

#: shots beyond the lobby state machine's own list: the Mortar's target button (the aim actuator's `aim` placeholder),
#: the two flag-sign screens (ACCOUNT_SAFETY §5 item 8), the screen after leaving a Training match
EXTRA_SHOTS: tuple[tuple[str, str], ...] = (
    ("in_match_mortar_target.png", "a match with a Mortar placed and SELECTED: its upgrade panel open so the target "
                                   "button (the one that opens the aim screen) is visible"),
    ("in_match_mortar_aim_screen.png", "the Mortar's aim screen itself (after the target button): the reticle over "
                                       "the map, before any click"),
    ("weekly_leaderboard.png", "the Weekly Competition leaderboard as this account sees it (flag check: a flagged "
                               "account sees 'No data found')"),
    ("settings_version.png", "the settings screen with the version string visible (flag check: a flagged account's "
                             "version string has a space in it)"),
    ("end_training.png", "the screen right after leaving a Training match through the pause menu's home button"),
)

#: what each autonomous route can take; anything else is --guided only
OFFLINE_SHOTS = ("settings_version.png", "weekly_leaderboard.png", "in_match.png", "in_match_mortar_target.png",
                 "in_match_mortar_aim_screen.png", "end_training.png")
ARENA_SHOTS = ("lobby_loadout.png", "lobby_tower_select.png", "lobby_power_select.png", "lobby_wait.png",
               "end_loss.png")
GUIDED_ONLY = ("end_win.png", "opponent_disconnected.png", "reconnecting.png", "disconnect.png")


def shot_list() -> list[tuple[str, str]]:
    from bloonsim.live.lobby import SCREENS

    shots = [(s.screenshot, s.shows) for s in SCREENS]
    seen = {n for n, _ in shots}
    shots += [x for x in EXTRA_SHOTS if x[0] not in seen]
    return shots


# ======================================================================================================================
# guided mode (the owner brings up each screen; nothing is sent to the game)
# ======================================================================================================================
def launch_game() -> None:
    print(f"launching the game through Steam ({STEAM_URL}) ...", flush=True)
    subprocess.run(["open", STEAM_URL], check=False)


def wait_for_window(timeout_s: float, pid: int | None = None) -> dict:
    from bloonsim.screen import backends as B

    t0 = time.monotonic()
    while True:
        w = B.find_game_window(pid=pid) if pid is not None else B.find_game_window()
        if w is not None:
            return w
        if time.monotonic() - t0 > timeout_s:
            raise SystemExit("game window not found; start the game, then rerun with --no-launch "
                             "(tools/record_frames.py --list-windows shows the windows seen)")
        time.sleep(1.0)


def capture(cap, out: Path, name: str) -> dict:
    from bloonsim.screen.imaging import save_png

    frame, win = cap.grab()
    save_png(out / name, frame)
    return shot_row(name, frame, win)


def guided(shots: list[tuple[str, str]], out: Path, *, no_launch: bool, cli: bool, wait_s: float) -> int:
    from bloonsim.screen import backends as B

    if not no_launch:
        launch_game()
    w = wait_for_window(wait_s)
    cap = B.ScreencaptureCapture(int(w["id"])) if cli else B.QuartzCapture(int(w["id"]))
    out.mkdir(parents=True, exist_ok=True)
    index_path = out / "shots.json"
    index = load_index(out)
    print(f"game window {w.get('owner', '')!s} id {w['id']}; shots go to {out}")
    print("Enter = capture, r = retake, s = skip, q = quit\n")

    done = 0
    i = 0
    while i < len(shots):
        name, shows = shots[i]
        mark = " (exists, Enter overwrites)" if (out / name).exists() else ""
        print(f"[{i + 1}/{len(shots)}] {name}{mark}\n    bring up: {shows}")
        try:
            ans = input("    > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if ans == "q":
            break
        if ans == "s":
            i += 1
            continue
        if ans == "r":
            i = max(0, i - 1)
            continue
        try:
            row = capture(cap, out, name)
        except RuntimeError as exc:  # window gone / no screen-recording permission
            print(f"    capture failed: {exc}")
            continue
        index[name] = {**row, "shows": shows}
        index_path.write_text(json.dumps(index, indent=1), encoding="utf-8")
        print(f"    saved {out / name} ({row['frame_w']}x{row['frame_h']} px, window {row['w']}x{row['h']} pt, "
              f"scale {row['scale']})")
        done += 1
        i += 1

    missing = [n for n, _ in shots if not (out / n).exists()]
    print(f"\n{done} captured this run; {len(shots) - len(missing)}/{len(shots)} present in {out}")
    if missing:
        print("still missing: " + ", ".join(missing))
    return 0


# ======================================================================================================================
# autonomous mode (the practice route itself is bloonsim.live.practice.Navigator)
# ======================================================================================================================
#: fixed window points (REF_WINDOW): the Weekly Boards button and the boards' BACK (session.DEFAULT_SCRIPT);
#: settings / Social Play where the art matched on the real main-menu shots (fallbacks when the template is not found)
WEEKLY_BOARDS = (1011.8, 646.2)
BOARD_BACK = (68.0, 719.0)
SETTINGS_FIXED = (43.6, 628.9)
SOCIAL_FIXED = (341.0, 524.8)
#: Quick Play's BATTLE ARENAS button (CSelectPlayScreen, run 3 2026-11-01: the top of five, highlighted)
ARENAS_FIXED = (540.0, 364.0)
#: the arena screen's carousel chevrons (CRoomSelectScreen, run 4 2026-11-01): left = towards the first page. Only the
#: left one is ever clicked (paging); the room cards, BACK and WEEKLY COMPETITION never are
ARENA_LEFT = (63.0, 401.0)
ARENA_RIGHT = (1025.0, 401.0)
#: pages of the arena carousel saved by ``--arena`` without ``--arena-room`` (run 4: 5-6 pages, opened on the last one
#: used; run 6: the carousel wraps around and holds only room cards, no practice entry)
MAX_ARENA_PAGES = 8
#: a page whose frame differs from an earlier page's by less than this (mean absolute difference, 0-255) is that page
#: again: the carousel wrapped
PAGE_DIFF = 2.0
#: Social Play's two buttons (CSocialPlayScreen, run 3): TOURNAMENTS (upper, ~(540, 418)) and PLAY WITH FRIENDS (lower,
#: ~(540, 490)). The private-match route (E5, runs 7-12, never used by this tool now): PLAY WITH FRIENDS ->
#: CPlayWithFriendsScreen (CREATE BATTLE ~(545, 414), JOIN BATTLE ~(545, 492)) -> CREATE BATTLE -> CSelectPlayScreen
#: (CUSTOM CLUB / CARD BATTLES / ASSAULT MODE ~(537, 493) / DEFENSE MODE) -> CRoomSelectScreen (CLASSIC RULES'
#: "Enter Battle!" ~(180, 450) on page 1, no medallion cost) -> CONNECTING (CLiNKMatchmakingScreen, a few seconds) ->
#: CLobbyScreen: our card, the map picker, INVITE, the room code, QUIT, CONFIRM ~(883, 718); after CONFIRM the same
#: screen is the loadout: the tower picker of ``practice.PICKER_COLUMNS``, powers, READY! ~(894, 718) (its checkmark
#: matches the ready art); then it waits for the second player.
#: the tablet HUD has no pause button (run 15); kept for the spectator HUD
PAUSE_FIXED = (542.0, 708.5)
#: a selected Mortar's panel (CTowerUpgradeScreen_Tablet, run 16, in_match_mortar_target.png): its "Set Target" button
MORTAR_SET_TARGET = (293.0, 738.0)
#: the tablet HUD's four shop cards (CGameHudScreen_Tablet, run 15: in_match.png), left to right in loadout order
SHOP_CARDS = ((172.0, 689.0), (248.0, 689.0), (322.0, 689.0), (401.0, 689.0))
#: candidate Mortar spots on our (left) field, tried in order until the trace shows a new tower of ours
FIELD_POINTS = (AIM_CLOSE, (160.0, 250.0), (430.0, 520.0), (200.0, 560.0), (440.0, 180.0), (300.0, 610.0))

#: the game's own art (``assets_local``) for the buttons only this tool looks for
T_SETTINGS = ("shared_sheet/settings_icon",)
T_SOCIAL = ("lobby_screen/play_with_friends_icon",)
T_ARENA = ("main_menu/icon_championship", "lobby_screen/icon_championship")
T_PAUSE = ("in_game_hud/pause_icon",)

#: screen classes seen on the real client (memscreen, demangled; runs of 2026-11-01 / 02); the practice route's classes
#: are listed in ``bloonsim.live.practice``
SEEN_CLASSES = {
    "CDGSplashScreen": "the splash at launch (transient: waited through)",
    "CMainMenuScreen": "the main menu (top screen; children CTitleOverlayScreen, CPlayerStatsOverlayScreen)",
    "CTitleOverlayScreen": "a child of the main menu",
    "CPlayerStatsOverlayScreen": "a child of the main menu",
    "CEventsPanelPopup": "the news / events panel on top of the main menu (dismissed with its BACK)",
    "CSelectPlayScreen": "Quick Play's mode menu: BATTLE ARENAS, CARD BATTLES, ASSAULT MODE, DEFENSE MODE, BATTLE "
                         "SCHOOL",
    "CSocialPlayScreen": "Social Play: TOURNAMENTS (upper, ~(540, 418), never clicked), PLAY WITH FRIENDS (lower, "
                         "~(540, 490))",
    "CRoomSelectScreen": "BATTLE ARENAS' room carousel, a child of CMainMenuScreen: only room cards (three per page, the "
                         "centre one highlighted), 5-6 pages that wrap around, opened on the last page used, chevrons "
                         "left (63, 401) / right (1025, 401), BACK bottom-left, WEEKLY COMPETITION bottom-right; no "
                         "practice entry",
    "CTrainingScreen": "Battle School (its practice button opens the practice lobby)",
}
LAUNCH_FEATURES = "trace,screen,input"
MORTAR = "MortarTower"


def frame_diff(a: Any, b: Any) -> float | None:
    """Mean absolute difference of two frames (0-255); None when one is missing or the shapes differ."""
    if a is None or b is None or getattr(a, "shape", None) != getattr(b, "shape", None):
        return None
    import numpy as np

    return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))


class Nav(Navigator):
    """The autonomous walk (module docstring) over the practice navigator. ``wanted``: the shot names to take;
    ``log``: a ``SessionLog`` (``nav.jsonl``)."""

    def __init__(self, world: World, out: Path, log: Any, *, wanted, arena: bool = False,
                 arena_room: tuple[float, float] | None = None, mortar_target: tuple[float, float] | None = None,
                 timeouts: Timeouts | None = None, echo=print) -> None:
        super().__init__(world, out, log, wanted=wanted, timeouts=timeouts, echo=echo)
        self.arena = arena
        self.arena_room = arena_room
        self.mortar_target = mortar_target

    def shows(self, name: str) -> str:
        return next((s for n, s in shot_list() if n == name), "")

    # ---- routes ----
    def settings(self) -> None:
        self.say("settings ...")
        base = self.main_menu("settings: main menu")
        self.press("main_menu.settings", T_SETTINGS, SETTINGS_FIXED)
        self.wait("settings screen", None, change_from=base.classes)
        self.sleep(self.t.settle_s)
        self.shot("settings_version.png")
        if not self.press("settings.back", T_BACK):
            self.key("escape", "settings: no back button found")
        self.main_menu("settings: back to the main menu")

    def weekly(self) -> None:
        self.say("weekly leaderboard ...")
        self.main_menu("weekly: main menu")
        self.click(WEEKLY_BOARDS[0], WEEKLY_BOARDS[1], "main_menu.weekly_boards", "fixed")
        self.wait("weekly boards", CLASSES["leaderboard"])
        self.sleep(self.t.settle_s + 2.0)  # the rows load from the server
        self.shot("weekly_leaderboard.png")
        self.click(BOARD_BACK[0], BOARD_BACK[1], "leaderboard.back", "fixed")
        self.main_menu("weekly: back to the main menu")

    def open_arenas(self, step: str) -> ScreenRead:
        """Main menu -> Quick Play (CSelectPlayScreen) -> BATTLE ARENAS -> the arena screen (CRoomSelectScreen under
        CMainMenuScreen, run 4; logged), saved as ``nav_arena.png``. Nothing on the arena screen is clicked here: a
        room click starts matchmaking."""
        base = self.main_menu(f"{step}: main menu")
        self.press("main_menu.quick_play", T_QUICK, QUICK_FIXED)
        r = self.wait(f"{step}: quick play menu", None, change_from=base.classes)
        if r.has(CLASSES["matchmaking"]) or r.has(CLASSES["lobby"]) or r.has(CLASSES["game"]):
            raise self.unknown(f"{step}: quick play", r, "a matchmaking / lobby / game screen right after Quick Play "
                                                          "(expected the mode menu; stopped before anything queued)")
        self.sleep(1.5)
        self.save("nav_quick_play.png", shows="what Quick Play opens (CSelectPlayScreen)", diagnostic=True)
        self.press("quick_play.battle_arenas", T_ARENA, ARENAS_FIXED)
        r = self.wait(f"{step}: arena screen", CLASSES["rooms"], change_from=r.classes, not_top="CSelectPlayScreen")
        self.log.row("arena_screen", classes=list(r.classes))
        if r.has(CLASSES["matchmaking"]) or r.has(CLASSES["lobby"]) or r.has(CLASSES["game"]):
            raise self.unknown(f"{step}: arena screen", r, "a matchmaking / lobby / game screen right after BATTLE "
                                                            "ARENAS (stopped)")
        self.sleep(2.0)
        self.save("nav_arena.png", shows="the Battle Arenas screen (rooms; --arena-room is read from it)",
                  diagnostic=True)
        return r

    def page_arenas(self, r: ScreenRead) -> int:
        """``--arena`` without ``--arena-room``: every page of the room carousel (CRoomSelectScreen, run 4: three cards
        per page, the centre one highlighted, 5-6 pages, opened on the last page used) saved as
        ``nav_arena_<n>.png`` for the owner to pick the room from. Only the LEFT chevron is clicked. Paging ends when
        a page's frame matches ANY earlier page (mean absolute difference < :data:`PAGE_DIFF`: the carousel wraps
        around, run 6) or after :data:`MAX_ARENA_PAGES` pages; a turn that leaves the screen stops the run. Returns
        the number of distinct pages seen."""
        frames = [self.last_frame]
        for page in range(1, MAX_ARENA_PAGES):
            self.click(ARENA_LEFT[0], ARENA_LEFT[1], "arena.page_left", "fixed", page=page)
            self.sleep(1.5)
            now = self.read()
            if now.classes != r.classes or now.has(CLASSES["matchmaking"]) or now.has(CLASSES["lobby"]):
                raise self.unknown("arena pages", now, "the page turn left the arena screen (stopped)")
            self.save(f"nav_arena_{page}.png", shows=f"arena page {page} to the left of the opened one",
                      diagnostic=True)
            diffs = [d for d in (frame_diff(f, self.last_frame) for f in frames) if d is not None]
            low = min(diffs) if diffs else None
            self.log.row("arena_page", page=page, diff=None if low is None else round(low, 2))
            if low is not None and low < PAGE_DIFF:
                self.log.row("arena_wrap", page=page, same_as=diffs.index(low))
                return len(frames)
            frames.append(self.last_frame)
        return len(frames)

    def training(self) -> None:
        """The practice match through :meth:`Navigator.enter_practice` (Dart Monkey, Mortar, Dartling Gun picked),
        ``in_match.png``, the Mortar shots (:meth:`mortar`), then :meth:`Navigator.leave_match` (``end_training.png``)."""
        r = self.enter_practice(DEFAULT_LOADOUT)
        self.shot("in_match.png")
        if {"in_match_mortar_target.png", "in_match_mortar_aim_screen.png"} & self.wanted:
            self.mortar(r)
        self.leave_match()

    def mortar(self, game: ScreenRead) -> None:
        names = ("in_match_mortar_target.png", "in_match_mortar_aim_screen.png")
        tr = self.w.trace
        towers = None
        deadline = self.w.clock() + 20.0
        while tr is not None and towers is None and self.w.clock() < deadline:
            towers = tr.loadout()
            if towers is None:
                self.sleep(1.0)
        self.log.row("loadout", towers=towers)
        if not towers:
            return self.skip(names, "the match's loadout is unknown (no trace setup record)")
        if MORTAR not in towers or towers.index(MORTAR) >= len(SHOP_CARDS):
            return self.skip(names, f"no Mortar in this account's loadout {towers} (pick one in the lobby, or "
                                    f"--guided)")
        i = towers.index(MORTAR)
        n0 = tr.towers() or 0
        placed = None
        k = 0
        deadline = self.w.clock() + self.t.place_s
        while placed is None and self.w.clock() < deadline:
            card = SHOP_CARDS[i]
            self.click(card[0], card[1], f"shop[{i}] {MORTAR}", "fixed")
            self.sleep(0.8)
            pt = FIELD_POINTS[k % len(FIELD_POINTS)]
            k += 1
            self.click(pt[0], pt[1], "place mortar", "fixed", attempt=k)
            self.sleep(4.0)  # one read of the growing trace per try (it is re-read whole each time)
            n = tr.towers()
            self.log.row("towers", n=n, before=n0)
            if n is not None and n > n0:
                placed = pt
            else:
                self.sleep(5.0)  # cash, or an illegal spot: the next try uses the next point
        self.log.row("mortar_placed", point=placed, attempts=k)
        if placed is None:
            return self.skip(names, f"the Mortar was not placed in {self.t.place_s:g} s ({k} tries)")
        self.sleep(1.0)
        self.click(placed[0], placed[1], "select mortar", "fixed")
        self.sleep(1.5)
        self.shot("in_match_mortar_target.png")
        if self.mortar_target is None:
            self.skip(names[1:], "the Mortar's target button is not known yet: pass --mortar-target X,Y (window "
                                 "points from in_match_mortar_target.png)")
        else:
            here = self.read()
            self.click(self.mortar_target[0], self.mortar_target[1], "mortar.target", "option")
            self.wait("mortar aim screen", CLASSES["target"], 10.0, change_from=here.classes)
            self.sleep(1.0)
            self.shot("in_match_mortar_aim_screen.png")
        self.key("escape", "close the aim screen / deselect")
        self.sleep(1.0)
        if self.read().has(CLASSES["target"]):  # run 17: Escape leaves the aim screen up; it closes on a map click,
            # which sets the aim point there (the gesture the static analysis named: press and release on the map)
            self.click(FIELD_POINTS[0][0], FIELD_POINTS[0][1], "mortar.aim_point", "fixed")
            self.sleep(1.0)
            self.key("escape", "deselect")
            self.sleep(1.0)

    def arena_route(self) -> None:
        self.say("battle arena (--arena) ...")
        r = self.open_arenas("arena")
        if self.arena_room is None:
            n = self.page_arenas(r)
            raise self.unknown("arena: rooms", r, f"no --arena-room X,Y: {n} carousel page(s) saved as nav_arena*.png; "
                                                  "read the lowest room's point from the page the game opens on "
                                                  "(nav_arena.png) and rerun with it")
        self.click(self.arena_room[0], self.arena_room[1], "arena.room", "option")
        r = self.wait("arena: matchmaking -> lobby", CLASSES["lobby"], self.t.queue_s, change_from=r.classes,
                      queue_ok=True)
        self.shot("lobby_loadout.png")
        for slot, name in (("slot[0]", "lobby_tower_select.png"), ("power_slot[0]", "lobby_power_select.png")):
            pt = self.w.lobby_points.get(slot)
            if pt is None or name not in self.wanted:
                self.skip([name], f"the lobby click map has no {slot} yet (python -m bloonsim.live.lobby --status)")
                continue
            self.click(pt[0], pt[1], f"lobby.{slot}", "click_map")
            self.wait(f"arena: {name}", None, 10.0, change_from=r.classes)
            self.sleep(1.0)
            self.shot(name)
            self.key("escape", "back to the lobby")
            r = self.wait("arena: back in the lobby", CLASSES["lobby"], 10.0)
        pt = self.w.lobby_points.get("ready")
        if pt is not None:
            self.click(pt[0], pt[1], "lobby.ready", "click_map")
        elif not self.press("lobby.ready", T_READY):
            raise self.unknown("arena: lobby", r, "no ready button")
        self.input_closed = True  # from here on: no input at all (the match is lost without towers)
        self.log.row("input_closed", reason="arena match: no input after ready")
        self.sleep(1.5)
        self.shot("lobby_wait.png")
        self.say("  arena match running without input; waiting for the end screen ...")
        deadline = self.w.clock() + self.t.arena_match_s
        while True:
            self.check_alive()
            r = self.read()  # the recorder goes dormant in a live online match: then only the detector knows
            if r.has(CLASSES["end"]) and r.classes:
                break
            if self.w.detect is not None:
                frame, _win = self.grab()
                st = self.w.detect(frame)
                if st == "END_GAME":
                    self.log.row("detect", step="arena end", state=st)
                    break
                if st == "DISCONNECT":
                    raise self.unknown("arena match", r, "connection lost")
            if self.w.clock() > deadline:
                raise self.unknown("arena match", r, f"no end screen in {self.t.arena_match_s:g} s")
            self.sleep(5.0)
        self.sleep(self.t.settle_s)
        self.shot("end_loss.png")

    def run(self) -> dict[str, Any]:
        """The whole walk; the caller quits the game. Returns the summary (``ok``, ``taken``, ``skipped``, ``stop``)."""
        stop = None
        try:
            self.main_menu("launch: main menu", settle_s=self.t.settle_s + 3.0)  # the events panel's own delay
            if "settings_version.png" in self.wanted:
                self.settings()
            if "weekly_leaderboard.png" in self.wanted:
                self.weekly()
            if {"in_match.png", "in_match_mortar_target.png", "in_match_mortar_aim_screen.png",
                    "end_training.png"} & self.wanted:
                self.training()
            if self.arena and set(ARENA_SHOTS) & self.wanted:
                self.main_menu("arena: back at the main menu")
                self.arena_route()
        except Abort as e:
            stop = f"{e} (screen {e.state})"
        except InputClosed as e:
            stop = f"refused: {e}"
        except KeyboardInterrupt:
            stop = "interrupted (Ctrl-C)"
            self.log.row("interrupted")
        except Exception as e:  # noqa: BLE001 - any failure ends the run; the game is quit by the caller
            stop = f"{type(e).__name__}: {e}"
            self.log.row("error", error=stop)
        summary = {"ok": stop is None, "stop": stop, "taken": self.taken, "skipped": self.skipped,
                   "missing": sorted(n for n in self.wanted if n not in self.taken and n not in self.skipped)}
        self.log.row("summary", **summary)
        return summary


def run_autonomous(world: World, out: Path, log: Any, *, quit_grace_s: float = 10.0, **kw: Any) -> dict[str, Any]:
    """:class:`Nav` over ``world``, then always quit the game (also after an abort, Ctrl-C or an error)."""
    try:
        summary = Nav(world, out, log, **kw).run()
    finally:
        proc = world.proc
        try:
            log.row("quit", pid=getattr(proc, "pid", None))
            how = proc.quit(quit_grace_s) if proc is not None else None
            log.row("quit_done", how=how)
        except Exception as e:  # noqa: BLE001
            log.row("quit_failed", error=f"{type(e).__name__}: {e}")
    return summary


# ----------------------------------------------------------------------------------------------------------------------
# the real world
# ----------------------------------------------------------------------------------------------------------------------
def lobby_points(maps_dir: Path = DEFAULT_OUT) -> dict[str, tuple[float, float]]:
    """Filled points of the lobby click maps (``slot[0]``, ``power_slot[0]``, ``ready``), window points."""
    try:
        from bloonsim.live.lobby import LOBBY_LOADOUT, load_maps

        cm = load_maps(maps_dir).click_map
    except Exception:  # noqa: BLE001 - malformed maps: none
        return {}
    out = {}
    for b in ("slot[0]", "power_slot[0]", "ready"):
        e = cm.get(LOBBY_LOADOUT, b)
        if e is not None and e.w > 0 and e.h > 0:
            out[b] = e.centre
    return out


def _point(s: str | None) -> tuple[float, float] | None:
    if not s:
        return None
    try:
        x, y = (float(v) for v in s.split(","))
    except ValueError:
        raise SystemExit(f"expected X,Y (window points), got {s!r}")
    return x, y


def autonomous(a: argparse.Namespace, wanted: list[str]) -> int:
    from bloonsim.btv.session import SessionLog

    out: Path = a.out
    out.mkdir(parents=True, exist_ok=True)
    log = SessionLog(out / "nav.jsonl", echo=None)
    log.row("start", argv=sys.argv[1:], wanted=wanted, arena=a.arena, features=LAUNCH_FEATURES)
    stop_file = Path(a.stop_file)
    if stop_file.exists():
        print(f"stop file {stop_file} exists: delete it first")
        return 3
    echo = lambda s: print(s, flush=True)  # noqa: E731
    try:
        if a.no_launch:
            game = PracticeGame.attach(out, stop_file=stop_file, log=log, echo=echo)
        else:
            game = PracticeGame.launch(out, stop_file=stop_file, log=log, features=LAUNCH_FEATURES, echo=echo)
    except LaunchRefused as e:
        print(str(e))
        return 3 if str(e).startswith(("cannot launch", "attaching")) else 4
    world = game.world
    world.lobby_points = lobby_points()
    print("(screen changes and waits are printed below)", flush=True)

    def on_term(*_: Any) -> None:
        raise KeyboardInterrupt  # a SIGTERM to this tool stops the walk like Ctrl-C (the game is still quit)

    old = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, on_term)
    try:
        summary = run_autonomous(world, out, log, wanted=wanted, arena=a.arena, arena_room=_point(a.arena_room),
                                 mortar_target=_point(a.mortar_target),
                                 echo=lambda s: print(time.strftime("%H:%M:%S ") + s, flush=True))
    finally:
        signal.signal(signal.SIGTERM, old)
        log.close()
    print(f"\n{'done' if summary['ok'] else 'STOPPED: ' + str(summary['stop'])}; game quit")
    print(f"taken: {', '.join(summary['taken']) or '-'}")
    for n, why in summary["skipped"].items():
        print(f"skipped {n}: {why}")
    if summary["missing"]:
        print("not reached: " + ", ".join(summary["missing"]))
    guided_left = [n for n, _ in shot_list() if n not in summary["taken"] and not (out / n).exists()]
    if guided_left:
        print("still missing in the folder (--guided --only ...): " + " ".join(guided_left))
    print(f"log: {out / 'nav.jsonl'}")
    return 0 if summary["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"output dir (default {DEFAULT_OUT})")
    ap.add_argument("--no-launch", action="store_true", help="use the running game (autonomous: it must have the "
                                                              "dylib with screen + input; it is quit at the end)")
    ap.add_argument("--only", nargs="*", default=None, help="take only these shots (file names)")
    ap.add_argument("--list", action="store_true", help="print the shot list and exit")
    ap.add_argument("--guided", action="store_true", help="the owner brings up each screen, Enter captures")
    ap.add_argument("--arena", action="store_true", help="also the Battle Arena lobby shots (matchmaking against a "
                                                          "real opponent; the match runs without input)")
    ap.add_argument("--arena-room", default=None, help="X,Y window points of the arena room to join (--arena)")
    ap.add_argument("--mortar-target", default="%g,%g" % MORTAR_SET_TARGET,
                    help="X,Y window points of a selected Mortar's Set Target button (default: the tablet HUD's, run 16)")
    ap.add_argument("--stop-file", default=str(DEFAULT_STOP), help="touch it to stop the run (default %(default)s)")
    ap.add_argument("--cli", action="store_true", help="guided: capture with the screencapture CLI instead of Quartz")
    ap.add_argument("--wait", type=float, default=180.0, help="guided: seconds to wait for the game window")
    a = ap.parse_args(argv)

    shots = shot_list()
    if a.only:
        wanted = set(a.only)
        unknown = wanted - {n for n, _ in shots}
        if unknown:
            raise SystemExit(f"unknown shot names: {sorted(unknown)}")
        shots = [s for s in shots if s[0] in wanted]
    if a.list:
        for i, (name, shows) in enumerate(shots, 1):
            how = ("auto" if name in OFFLINE_SHOTS else "--arena" if name in ARENA_SHOTS else "--guided")
            print(f"{i:2d}. {name} [{how}]: {shows}")
        return 0
    if a.guided:
        return guided(shots, a.out, no_launch=a.no_launch, cli=a.cli, wait_s=a.wait)
    wanted = [n for n, _ in shots if n in OFFLINE_SHOTS or (a.arena and n in ARENA_SHOTS)]
    if not wanted:
        print("nothing autonomous to take (these need --guided" + ("" if a.arena else " or --arena") + ")")
        return 2
    return autonomous(a, wanted)


if __name__ == "__main__":
    raise SystemExit(main())

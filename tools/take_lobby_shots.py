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

**Autonomous (default).** Launches the game binary with the recorder dylib (``bloonsim.btv.process.launch``,
features ``trace,screen,input``; no online variable is set), waits for the dylib, the window and the main menu, then
walks: settings (``settings_version.png``), the Weekly Boards (``weekly_leaderboard.png``, the Battles TV script's
route), a Training match (Quick Play -> BATTLE SCHOOL -> ``nav_battle_school.png`` -> its practice button, by its
art or its word; nothing else there is clicked -> the lobby / ready -> ``in_match.png``; a Mortar
from the match's own loadout (the trace's setup record) placed on our field, selected (``in_match_mortar_target.png``),
its target button when ``--mortar-target X,Y`` gives it (``in_match_mortar_aim_screen.png``), Escape; then the pause
menu's home button -> ``end_training.png``), and quits the game. Which screen the game is on comes from the dylib's
screen segment (``bloonsim.btv.memscreen``: the top screen's classes) with fixed waits; buttons are found by the
game's own art (``screenstate.Detector.locate``) or are fixed window points of the 1089 x 770 window (scaled to the
real window). The news / events panel (``CEventsPanelPopup``) and popups over the main menu are dismissed (BACK /
close / no / ok) before every menu step; every screen change and every 4 s of waiting is printed; the main-menu wait
stops after 30 s. Input goes only through the dylib's in-process ring (``InProcBackend`` behind ``GuardedBackend``: the
stop file ``game_data/traces/STOP``, pacing, a click cap). Any timeout or unexpected screen saves
``unknown_<state>_<time>.png``, logs it and quits the game; Ctrl-C and errors quit it too.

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
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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


WINDOW_WAIT_S = 20.0
#: a captured frame whose mean brightness (0-255) is below this is black: the window is on another Space or hidden
BLACK_MEAN = 3.0
BLACK_RETRIES = 4


def activate_pid(pid: int) -> None:
    """Bring the game's process to the front (switches to its Space when it runs full-screen there). Not an input
    to the game: a System Events call, the same as clicking its Dock icon."""
    script = f'tell application "System Events" to set frontmost of (first process whose unix id is {pid}) to true'
    r = subprocess.run(["osascript", "-e", script], check=False, capture_output=True, timeout=10, text=True)
    if r.returncode != 0:  # usually: the terminal has no Automation / Accessibility permission for System Events
        print(f"  activation failed (osascript exit {r.returncode}): {r.stderr.strip()[:200]}", flush=True)


def _fmt_window(w: dict) -> str:
    return f"id {w.get('id')} at ({w.get('x', 0):.0f}, {w.get('y', 0):.0f}) {w.get('w', 0):.0f}x{w.get('h', 0):.0f}"


def wait_window_onscreen(pid: int | None, find, *, timeout_s: float = WINDOW_WAIT_S, activate=activate_pid,
                         sleep=time.sleep, clock=time.monotonic, find_all=None, fallback_after_s: float = 6.0
                         ) -> dict:
    """The game window as the on-screen window list reports it. Right after launch the window may not exist yet, or
    it sits on another Space (full-screen game, the terminal's Space in front) or at an off-screen position (the
    coordinates of a display that is no longer connected): after 2 s without it the game is brought to the front
    once; after ``fallback_after_s`` a window that exists in the ALL-windows list (``find_all``) is returned anyway,
    since the capture of a window by id works on another Space too; then we keep polling until ``timeout_s``."""
    t0 = clock()
    activated = False
    reported = False
    while True:
        w = find(pid=pid) if pid is not None else find()
        if w is not None:
            return w
        el = clock() - t0
        anywhere = None
        if find_all is not None and el >= 2.0:
            anywhere = find_all(pid=pid) if pid is not None else find_all()
            if anywhere is not None and not reported:
                print(f"  the game window exists but is not on screen: {_fmt_window(anywhere)}", flush=True)
                reported = True
        if not activated and el >= 2.0 and pid is not None:
            print(f"game window not on screen after {el:.0f} s: bringing the game to the front", flush=True)
            activate(pid)
            activated = True
        if anywhere is not None and el >= fallback_after_s:
            print("  capturing it where it is", flush=True)
            return anywhere
        if el >= timeout_s:
            raise RuntimeError(f"the game window is not on screen after {timeout_s:.0f} s (full-screen on another "
                               "Space, minimised, or no window yet; tools/record_frames.py --list-windows shows "
                               "what the on-screen list holds)")
        sleep(0.5)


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


def shot_row(name: str, frame: Any, win: Any) -> dict:
    return {"file": name, "wall": round(time.time(), 3), "x": win.x_pt, "y": win.y_pt, "w": win.w_pt, "h": win.h_pt,
            "scale": win.backing_scale, "frame_w": int(frame.shape[1]), "frame_h": int(frame.shape[0])}


def load_index(out: Path) -> dict:
    p = out / "shots.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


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
# autonomous mode
# ======================================================================================================================
#: the window the fixed points were measured on (window points incl. the title bar; the Battles TV shots of
#: 2026-10-26 / 27, 2178 x 1540 px at backing scale 2); other sizes scale them per axis
REF_WINDOW = (1089.0, 770.0)
#: fixed window points (REF_WINDOW): the Weekly Boards button and the boards' BACK (session.DEFAULT_SCRIPT), the news
#: panel's BACK (session.NEWS_BACK); settings / Social Play / Quick Play where the art matched on the real main-menu
#: shots (fallbacks when the template is not found); the HUD's pause button and the left player's shop cards (the
#: spectator HUD shot of 2026-10-27 23:03, the same HUD layout as a played match, our field on the left)
WEEKLY_BOARDS = (1011.8, 646.2)
BOARD_BACK = (68.0, 719.0)
NEWS_BACK = (68.0, 705.0)
SETTINGS_FIXED = (43.6, 628.9)
SOCIAL_FIXED = (341.0, 524.8)
QUICK_FIXED = (340.9, 387.7)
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
#: Quick Play's BATTLE SCHOOL button (CSelectPlayScreen, run 3: the lowest of its five; runs 3-12 showed no practice
#: entry anywhere else: not on Quick Play's modes, not on any BATTLE ARENAS page (rooms only), not in the private
#: friends lobby, which only waits for a player who has its code). The Training traces of 2026-10-17 carry
#: Modes/Training.mode + Modes/Assault.mode with a scripted local opponent (RUNBOOK: "Tutorial / offline practice").
SCHOOL_FIXED = (537.0, 618.0)
#: the practice lobby (CLobbyScreen, run 14): CONFIRM / READY! bottom-right (their checkmark matches the ready art;
#: these are the fallbacks), QUIT / BACK bottom-left (never clicked); the loadout stage's tower picker, first page:
#: (193, 455) Dart Monkey, (354, 455) Bomb Tower, (193, 556) Dartling Gun (the three picked)
LOBBY_CONFIRM = (883.0, 718.0)
LOBBY_READY = (894.0, 718.0)
#: the CONNECTING screen (runs 10 and 13: after the private room's Enter Battle! and after Battle School's practice
#: button, a second or two before CLobbyScreen): transient in those waits only, a stop anywhere else
CONNECTING_CLASS = "CLiNKMatchmakingScreen"
#: Social Play's two buttons (CSocialPlayScreen, run 3): TOURNAMENTS (upper, ~(540, 418)) and PLAY WITH FRIENDS (lower,
#: ~(540, 490)). The private-match route (E5, runs 7-12, never used by this tool now): PLAY WITH FRIENDS ->
#: CPlayWithFriendsScreen (CREATE BATTLE ~(545, 414), JOIN BATTLE ~(545, 492)) -> CREATE BATTLE -> CSelectPlayScreen
#: (CUSTOM CLUB / CARD BATTLES / ASSAULT MODE ~(537, 493) / DEFENSE MODE) -> CRoomSelectScreen (CLASSIC RULES'
#: "Enter Battle!" ~(180, 450) on page 1, no medallion cost) -> CONNECTING (CLiNKMatchmakingScreen, a few seconds) ->
#: CLobbyScreen: our card, the map picker, INVITE, the room code, QUIT, CONFIRM ~(883, 718); after CONFIRM the same
#: screen is the loadout: tower cards ~(193, 455) / (354, 455) / (193, 556), powers, READY! ~(894, 718) (its checkmark
#: matches the ready art); then it waits for the second player.
#: the practice match's tablet HUD (CGameHudScreen_Tablet, run 15): no pause button; the "Quit?" flag under the cash /
#: income panel leaves the match (a confirmation popup is expected); the four shop cards sit at y ~689
QUIT_FIXED = (531.0, 749.0)
PAUSE_FIXED = (542.0, 708.5)
#: the practice lobby's tower picker: the right chevron pages it (run 15: the Mortar is not on page 1, which holds
#: Dart Monkey, Sniper, Bomb Tower, Wizard / Tack Shooter, Ninja, Super Monkey, Buccaneer); pages saved as
#: nav_picker_<n>.png so the Mortar's card can be given a fixed point
PICKER_RIGHT = (490.0, 498.0)
#: the picks, as (right-clicks from the first page, card point): the picker scrolls three columns per click (run
#: 16: page 1 Dart / Sniper / Bomb / Wizard over Tack / Ninja / Super / Buccaneer; page 2 Wizard / Engineer / Ice /
#: MORTAR over Buccaneer / Glue / Ace / Farm; page 3 Mortar / Super / DARTLING / Engineer over Farm / Village /
#: Heli / Sub): Dart Monkey, Mortar Monkey, Dartling Gun, the towers the live aim work needs
LOADOUT_PICKS = ((0, (193.0, 455.0)), (1, (431.0, 455.0)), (2, (354.0, 455.0)))
#: the surrender dialog (CConfirmationScreen, run 16): NO ~(290, 540), YES ~(690, 540) with its tick ~(818, 537)
QUIT_YES = (690.0, 540.0)
#: a selected Mortar's panel (CTowerUpgradeScreen_Tablet, run 16, in_match_mortar_target.png): its "Set Target" button
MORTAR_SET_TARGET = (293.0, 738.0)
#: the tablet HUD's four shop cards (CGameHudScreen_Tablet, run 15: in_match.png), left to right in loadout order
SHOP_CARDS = ((172.0, 689.0), (248.0, 689.0), (322.0, 689.0), (401.0, 689.0))
#: candidate Mortar spots on our (left) field, tried in order until the trace shows a new tower of ours
FIELD_POINTS = ((300.0, 350.0), (160.0, 250.0), (430.0, 520.0), (200.0, 560.0), (440.0, 180.0), (300.0, 610.0))

#: the game's own art (``assets_local``) for the buttons a run looks for
T_SETTINGS = ("shared_sheet/settings_icon",)
T_SOCIAL = ("lobby_screen/play_with_friends_icon",)
T_QUICK = ("lobby_screen/play_icon",)
T_PRACTICE = ("lobby_screen/practice_icon",)
T_ARENA = ("main_menu/icon_championship", "lobby_screen/icon_championship")
T_BACK = ("lobby_screen/back_icon",)
T_READY = ("lobby_screen/ready_icon", "lobby_screen/ready_icon_green", "in_game_pop_ups/ready_icon")
T_PAUSE = ("in_game_hud/pause_icon",)
T_HOME = ("in_game_pop_ups/home_icon", "lobby_screen/home_icon")
#: a template counts as found at this masked NCC (the real main-menu buttons score 0.86-0.96, look-alikes <= 0.64)
FIND_SCORE = 0.8
#: the practice button's label as a word (the game's bitmap fonts). Words are a weaker vote than the art: on the real
#: main menu 'NEWS' scored 0.96 in oetztype_30_yellow_grey_stroke at its label but 0.90 in another font on the title,
#: and a wrong click on the friends screen could invite / join someone, so a word counts only at WORD_SCORE
PRACTICE_WORDS = tuple(f"word:{f}:{t}" for t in ("PRACTICE", "TRAINING", "PRACTICE MODE", "TRAINING MODE")
                       for f in ("oetztype_30_yellow_grey_stroke", "banner_red_stroke"))
WORD_SCORE = 0.92
#: Quick Play's mode menu (its class, run 3)
SELECT_PLAY = "CSelectPlayScreen"

#: screen classes seen on the real client (memscreen, demangled; first autonomous run 2026-11-01): the launch splash,
#: the main menu with its two overlay children, the news / events panel the client opens over the menu ~4 s later
SEEN_CLASSES = {
    "CDGSplashScreen": "the splash at launch (transient: waited through)",
    "CMainMenuScreen": "the main menu (top screen; children CTitleOverlayScreen, CPlayerStatsOverlayScreen)",
    "CTitleOverlayScreen": "a child of the main menu",
    "CPlayerStatsOverlayScreen": "a child of the main menu",
    "CEventsPanelPopup": "the news / events panel on top of the main menu (dismissed with its BACK)",
    # run 3 (2026-11-01)
    "CSelectPlayScreen": "Quick Play's mode menu: BATTLE ARENAS, CARD BATTLES, ASSAULT MODE, DEFENSE MODE, BATTLE "
                         "SCHOOL (no practice button)",
    "CSocialPlayScreen": "Social Play: TOURNAMENTS (upper, ~(540, 418), never clicked), PLAY WITH FRIENDS (lower, "
                         "~(540, 490): the way to Training)",
    # runs 4 and 6 (2026-11-01)
    "CRoomSelectScreen": "BATTLE ARENAS' room carousel, a child of CMainMenuScreen: only room cards (three per page, the "
                         "centre one highlighted), 5-6 pages that wrap around, opened on the last page used, chevrons "
                         "left (63, 401) / right (1025, 401), BACK bottom-left, WEEKLY COMPETITION bottom-right; no "
                         "practice entry",
    # in the binary (not seen yet): the Training screen the private lobby's practice option opens
    "CTrainingScreen": "Training (expected after the friends screen's practice button)",
}
#: screens a wait passes through without a verdict (memscreen LOADING = CTransitionScreen)
TRANSIENT = r"^(CDGSplashScreen|CTransitionScreen)$"
#: overlays dismissed whenever they are on top during a menu wait (memscreen POPUP / NEWS and the detector's verdict
#: route there too)
NEWS_PANEL = r"^CEventsPanelPopup$"
#: screen classes (memscreen, demangled) by role; a role matches when any class of the top screen's subtree does
CLASSES = {
    "main_menu": r"^CMainMenuScreen$",
    "leaderboard": r"^CLeaderboardScreen$",
    "game": r"^CGameScreen$|GameHud",
    "lobby": r"Lobby",
    "rooms": r"^CRoomSelectScreen$",  # BATTLE ARENAS' carousel (run 4), a child of CMainMenuScreen
    "social": r"^CSocialPlayScreen$",
    "select_play": r"^CSelectPlayScreen$",  # the mode chooser (Quick Play, and CREATE BATTLE: run 8)
    "training": r"^CTrainingScreen$",
    "matchmaking": r"Matchmak",
    "end": r"^(CEndGameScreen|CWinScreen|CGameOverScreen)$",
    "target": r"ManualTarget",
}
#: memscreen states that end a run at once
STOP_STATES = ("DISCONNECT", "LOGIN")
LAUNCH_FEATURES = "trace,screen,input"
MORTAR = "MortarTower"


class Abort(RuntimeError):
    """The run stops here (unknown screen, timeout, the game gone); ``state`` names the screen."""

    def __init__(self, why: str, state: str = "UNKNOWN") -> None:
        super().__init__(why)
        self.state = state


class InputClosed(RuntimeError):
    """An input after the arena's ready click (never allowed: the arena match runs without input)."""


@dataclass(frozen=True)
class ScreenRead:
    """One read of the dylib's screen segment: the memscreen state, the classes of the top screen's subtree
    (pre-order, demangled), why the state is UNKNOWN (no segment, dormant, stale)."""

    state: str
    classes: tuple[str, ...] = ()
    why: str = ""

    def has(self, pattern: str | None) -> bool:
        return pattern is None or any(re.search(pattern, c) for c in self.classes)


@dataclass
class World:
    """Everything the navigator talks to (tests pass fakes; :func:`real_world` builds the real ones).

    * ``proc``: ``alive()``, ``quit(grace_s)``, ``pid``
    * ``read_screen() -> ScreenRead``; ``grab() -> (frame, WindowInfo)``
    * ``backend``: ``click(x, y)``, ``key(name)`` in window points (the guarded in-process ring)
    * ``locate(frame, win, template) -> (x_pt, y_pt, score) | None``; ``detect(frame) -> screenstate state``;
      ``popup_button(frame, win) -> (name, x_pt, y_pt) | None``
    * ``trace``: ``loadout() -> [tower names] | None`` (our slot's setup record), ``towers() -> int | None`` (our
      towers in the newest frame)
    * ``lobby_points``: filled lobby click-map points (``slot[0]``, ``power_slot[0]``, ``ready``)"""

    proc: Any
    read_screen: Callable[[], ScreenRead]
    grab: Callable[[], tuple[Any, Any]]
    backend: Any
    locate: Callable[[Any, Any, str], tuple[float, float, float] | None] | None = None
    detect: Callable[[Any], str] | None = None
    popup_button: Callable[[Any, Any], tuple[str, float, float] | None] | None = None
    trace: Any = None
    lobby_points: dict[str, tuple[float, float]] = field(default_factory=dict)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


@dataclass
class Timeouts:
    menu_s: float = 30.0  # launch -> main menu (6 s on the first real run), and every later main-menu wait
    step_s: float = 25.0  # one menu transition
    match_start_s: float = 120.0  # ready -> the game screen
    place_s: float = 150.0  # waiting for the cash / a legal spot for the Mortar
    queue_s: float = 300.0  # arena matchmaking
    arena_match_s: float = 45 * 60.0
    poll_s: float = 0.5
    settle_s: float = 3.0  # after a screen appears, before its shot (animations, rows loading)


def frame_diff(a: Any, b: Any) -> float | None:
    """Mean absolute difference of two frames (0-255); None when one is missing or the shapes differ."""
    if a is None or b is None or getattr(a, "shape", None) != getattr(b, "shape", None):
        return None
    import numpy as np

    return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))


def _pts(row: Any) -> str:
    return f"({row[0]:.1f}, {row[1]:.1f})"


class Nav:
    """The autonomous walk (module docstring). ``wanted``: the shot names to take; ``log``: a ``SessionLog``
    (``nav.jsonl``)."""

    def __init__(self, world: World, out: Path, log: Any, *, wanted: Iterable[str], arena: bool = False,
                 arena_room: tuple[float, float] | None = None, mortar_target: tuple[float, float] | None = None,
                 timeouts: Timeouts | None = None, echo: Callable[[str], None] | None = print) -> None:
        self.w = world
        self.out = Path(out)
        self.log = log
        self.wanted = set(wanted)
        self.arena = arena
        self.arena_room = arena_room
        self.mortar_target = mortar_target
        self.t = timeouts or Timeouts()
        self.echo = echo or (lambda s: None)
        self.index = load_index(self.out)
        self.taken: list[str] = []
        self.skipped: dict[str, str] = {}
        self.input_closed = False
        self.win: Any = None
        self.last_frame: Any = None  # the frame of the last save()
        self._last_classes: tuple[str, ...] | None = None

    # ---- primitives ----
    def say(self, msg: str) -> None:
        self.echo(msg)

    def sleep(self, s: float) -> None:
        if s > 0:
            self.w.sleep(s)

    def check_alive(self) -> None:
        alive = getattr(self.w.proc, "alive", None)
        if callable(alive) and not alive():
            self.log.row("game_exited")
            raise Abort("the game exited", "EXITED")

    def read(self) -> ScreenRead:
        r = self.w.read_screen()
        if r.classes != self._last_classes:
            self.log.row("state", state=r.state, classes=list(r.classes), why=r.why)
            self.say(f"  screen: {r.state} {list(r.classes)}" + (f" ({r.why})" if r.why else ""))
            self._last_classes = r.classes
        return r

    def grab(self) -> tuple[Any, Any]:
        frame, win = self.w.grab()
        self.win = win
        return frame, win

    def scale(self, x: float, y: float) -> tuple[float, float]:
        """A REF_WINDOW point in the current window."""
        win = self.win
        if win is None or not getattr(win, "w_pt", 0) or not getattr(win, "h_pt", 0):
            return x, y
        return x * win.w_pt / REF_WINDOW[0], y * win.h_pt / REF_WINDOW[1]

    def click(self, x: float, y: float, name: str, source: str, **extra: Any) -> None:
        """One click in window points. ``source``: ``fixed`` (a REF_WINDOW point, scaled), ``discovered`` (the art),
        ``click_map`` (a lobby map), ``option`` (a command-line point)."""
        if self.input_closed:
            self.log.row("input_refused", name=name, reason="arena: no input after ready")
            raise InputClosed(f"{name}: no input after the arena's ready click")
        if source == "fixed":
            if self.win is None:
                try:
                    self.grab()
                except RuntimeError:
                    pass
            x, y = self.scale(x, y)
        self.log.row("click", name=name, x=round(x, 1), y=round(y, 1), source=source, **extra)
        self.say(f"  click {name} at {_pts((x, y))} [{source}]")
        self.w.backend.click(x, y)

    def key(self, name: str, why: str = "") -> None:
        if self.input_closed:
            self.log.row("input_refused", name=f"key {name}", reason="arena: no input after ready")
            raise InputClosed(f"key {name}: no input after the arena's ready click")
        self.log.row("key", name=name, why=why)
        self.say(f"  key {name}" + (f" ({why})" if why else ""))
        self.w.backend.key(name)

    def save(self, name: str, *, shows: str = "", diagnostic: bool = False) -> str:
        from bloonsim.screen.imaging import save_png

        frame, win = self.grab()
        self.last_frame = frame
        self.out.mkdir(parents=True, exist_ok=True)
        save_png(self.out / name, frame)
        row = shot_row(name, frame, win)
        r = self.read()
        row.update(shows=shows, state=r.state, classes=list(r.classes), diagnostic=diagnostic, source="auto")
        self.index[name] = row
        (self.out / "shots.json").write_text(json.dumps(self.index, indent=1), encoding="utf-8")
        self.log.row("capture", file=name, diagnostic=diagnostic, state=r.state, classes=list(r.classes),
                     frame=[row["frame_w"], row["frame_h"]], window=[row["w"], row["h"]])
        if not diagnostic:
            self.taken.append(name)
        self.say(f"  saved {name}" + (" (diagnostic)" if diagnostic else ""))
        return name

    def shot(self, name: str) -> bool:
        if name not in self.wanted:
            return False
        shows = next((s for n, s in shot_list() if n == name), "")
        self.save(name, shows=shows)
        return True

    def skip(self, names: Sequence[str], why: str) -> None:
        for n in names:
            if n in self.wanted and n not in self.taken:
                self.skipped[n] = why
                self.log.row("skipped", file=n, reason=why)
                self.say(f"  skipped {n}: {why}")

    def unknown(self, step: str, r: ScreenRead | None, why: str) -> Abort:
        """Save ``unknown_<state>_<time>.png``, log, and return the Abort to raise (the caller quits the game)."""
        st = r.state if r is not None else "UNKNOWN"
        tag = st if st != "UNKNOWN" or r is None or not r.classes else r.classes[0]
        tag = re.sub(r"[^A-Za-z0-9]+", "_", tag).strip("_") or "UNKNOWN"
        name = f"unknown_{tag}_{time.strftime('%H%M%S')}.png"
        try:
            self.save(name, shows=f"{step}: {why}", diagnostic=True)
        except Exception as e:  # noqa: BLE001 - the window may be gone; the log row says so
            name = f"(not saved: {type(e).__name__}: {e})"
        self.log.row("unknown", step=step, why=why, state=st, classes=list(r.classes) if r else [], screenshot=name)
        self.say(f"STOP at {step}: {why} (screen {st} {list(r.classes) if r else []}); saved {name}")
        return Abort(f"{step}: {why}", st)

    def wait(self, step: str, pattern: str | None = None, timeout: float | None = None, *,
             change_from: tuple[str, ...] | None = None, popups: bool = False,
             not_top: str | None = None, new_class: tuple[str, ...] | None = None,
             queue_ok: bool = False, transient_classes: tuple[str, ...] = ()) -> ScreenRead:
        """Poll the screen segment until a non-transient screen whose classes match ``pattern`` (and differ from
        ``change_from``; the top is not ``not_top``; with ``new_class``, at least one class is not in that earlier
        list: a screen whose name is not known yet) is on top. DISCONNECT / LOGIN stop at once; with ``popups`` (the
        menu waits) a news panel or
        popup on top is dismissed (:meth:`dismiss`, at most 4 times); the timeout stops (unknown shot). A line is
        printed on every screen change (:meth:`read`) and every 4 s of waiting."""
        limit = self.t.step_s if timeout is None else timeout
        start = self.w.clock()
        deadline, note = start + limit, start + 4.0
        want = f"/{pattern}/" if pattern else "a new screen"
        dismissed = 0
        while True:
            self.check_alive()
            r = self.read()
            if r.state in STOP_STATES:
                raise self.unknown(step, r, f"{r.state} screen")
            if not queue_ok and r.has(CLASSES["matchmaking"]) and r.classes \
                    and not any(c in transient_classes for c in r.classes):
                # matchmaking anywhere but the arena's own queue wait: quit before an opponent is found
                raise self.unknown(step, r, "a matchmaking screen (not expected here: stopped at once)")
            if popups and self.overlay(r):
                if dismissed >= 4:
                    raise self.unknown(step, r, "the overlay is still on top after 4 dismissals")
                if not self.dismiss(step, r):
                    raise self.unknown(step, r, "an overlay without a known close button")
                dismissed += 1
                self.sleep(2.0)
                continue
            transient = r.state == "LOADING" or (bool(r.classes) and re.search(TRANSIENT, r.classes[0]) is not None) \
                or any(c in transient_classes for c in r.classes)
            if not transient and r.classes and (change_from is None or r.classes != change_from) and r.has(pattern) \
                    and (not_top is None or r.classes[0] != not_top) \
                    and (new_class is None or any(c not in new_class for c in r.classes)):
                return r
            now = self.w.clock()
            if now > deadline:
                raise self.unknown(step, r, f"no {want} within {limit:g} s")
            if now >= note:
                note += 4.0
                top = r.classes[0] if r.classes else (r.why or r.state)
                self.say(f"  waiting for {want} ({step}), top screen {top}, {now - start:.0f} s of {limit:g} ...")
            self.sleep(self.t.poll_s)

    @staticmethod
    def overlay(r: ScreenRead, detected: str | None = None) -> bool:
        """A news panel or popup on top (memscreen POPUP / NEWS, the events panel's class, the detector's verdict)."""
        return (r.state in ("POPUP", "NEWS") or (bool(r.classes) and r.has(NEWS_PANEL))
                or detected in ("NEWS", "POPUP"))

    def dismiss(self, step: str, r: ScreenRead, detected: str | None = None) -> bool:
        """Close the overlay on top the way the Battles TV navigator does: the news / events panel with its BACK
        (art, else the fixed NEWS_BACK point), a popup with its close / no / ok (the art's discovery); False when
        the popup has none."""
        news = r.state == "NEWS" or (bool(r.classes) and r.has(NEWS_PANEL)) or detected == "NEWS"
        self.log.row("overlay", step=step, state=r.state, classes=list(r.classes), detected=detected,
                     overlay="news" if news else "popup")
        self.say(f"  overlay on top ({r.classes[0] if r.classes else detected or r.state}): dismissing")
        if news:
            return self.press("news.back", T_BACK, NEWS_BACK)
        if self.w.popup_button is None:
            return False
        frame, win = self.grab()
        b = self.w.popup_button(frame, win)
        if b is None:
            return False
        self.click(b[1], b[2], f"popup.{b[0]}", "discovered")
        return True

    def find(self, step: str, templates: Sequence[str], *, min_score: float = FIND_SCORE,
             region: tuple[float, float, float, float] | None = None) -> tuple[float, float, float, str] | None:
        """The best of ``templates`` on a fresh frame at ``min_score`` (``region``: x0, y0, x1, y1 in window points)."""
        if self.w.locate is None:
            return None
        frame, win = self.grab()
        best = None
        scores = {}
        for t in templates:
            h = self.w.locate(frame, win, t)
            if h is None:
                continue
            x, y, s = h
            scores[t] = round(float(s), 3)
            if region is not None and not (region[0] <= x <= region[2] and region[1] <= y <= region[3]):
                continue
            if s >= min_score and (best is None or s > best[2]):
                best = (float(x), float(y), float(s), t)
        self.log.row("find", step=step, scores=scores, found=None if best is None else best[3])
        return best

    def press(self, name: str, templates: Sequence[str], fixed: tuple[float, float] | None = None, *,
              region: tuple[float, float, float, float] | None = None) -> bool:
        """Click a button found by its art, else its fixed point; False when neither exists."""
        hit = self.find(name, templates, region=region)
        if hit is not None:
            self.click(hit[0], hit[1], name, "discovered", template=hit[3], score=round(hit[2], 3))
            return True
        if fixed is not None:
            self.click(fixed[0], fixed[1], name, "fixed")
            return True
        return False

    # ---- the main menu ----
    def main_menu(self, step: str, timeout: float | None = None, settle_s: float | None = None) -> ScreenRead:
        """The main menu, settled and with no overlay on top: the events panel opens by itself ~4 s after the menu
        (first real run: menu at 6.1 s, CEventsPanelPopup at 10.1 s), so after the wait and the settle the screen is
        checked again (memscreen, then the detector) and any overlay dismissed before the menu step runs."""
        limit = self.t.menu_s if timeout is None else timeout
        r = self.wait(step, CLASSES["main_menu"], limit, popups=True)
        self.sleep(self.t.settle_s if settle_s is None else settle_s)
        for _ in range(4):
            r = self.read()
            det = None
            if not self.overlay(r) and self.w.detect is not None:
                frame, _win = self.grab()
                det = self.w.detect(frame)
                self.log.row("detect", step=step, state=det)
            if not self.overlay(r, det):
                if r.has(CLASSES["main_menu"]) and r.classes:
                    return r
                return self.wait(step, CLASSES["main_menu"], limit, popups=True)
            if not self.dismiss(step, r, det):
                raise self.unknown(step, r, f"an overlay ({det or r.state}) without a known close button")
            self.sleep(2.0)
            self.wait(step, CLASSES["main_menu"], limit, popups=True)
            self.sleep(1.0)
        raise self.unknown(step, self.read(), "overlays kept coming over the main menu")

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
        r = self.wait(f"{step}: arena screen", CLASSES["rooms"], change_from=r.classes, not_top=SELECT_PLAY)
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

    def open_practice(self) -> tuple[ScreenRead, bool]:
        """Main menu -> Quick Play (CSelectPlayScreen) -> BATTLE SCHOOL (:data:`SCHOOL_FIXED`) -> the school screen
        (class expected ``CTrainingScreen``; any new class is logged as ``school_screen`` and saved as
        ``nav_battle_school.png``) -> its practice button (art, else the words at :data:`WORD_SCORE`). Nothing else
        there is clicked. Returns (the school screen's read, False: the Training loop waits for the next screen)."""
        base = self.main_menu("training: main menu")
        self.press("main_menu.quick_play", T_QUICK, QUICK_FIXED)
        r = self.wait("training: quick play menu", CLASSES["select_play"], change_from=base.classes)
        self.sleep(1.5)
        self.click(SCHOOL_FIXED[0], SCHOOL_FIXED[1], "quick_play.battle_school", "fixed")
        r = self.wait("training: battle school", None, change_from=r.classes, new_class=r.classes,
                      not_top=SELECT_PLAY)
        self.log.row("school_screen", classes=list(r.classes), training=r.has(CLASSES["training"]))
        if r.has(CLASSES["matchmaking"]) or r.has(CLASSES["game"]):
            raise self.unknown("training: battle school", r, "a matchmaking / game screen right after BATTLE SCHOOL "
                                                              "(stopped)")
        self.sleep(2.0)
        self.save("nav_battle_school.png", shows="what BATTLE SCHOOL opens (the practice / lesson screen)",
                  diagnostic=True)
        hit = self.find("training: practice in battle school", T_PRACTICE)
        if hit is None:
            hit = self.find("training: practice word in battle school", PRACTICE_WORDS, min_score=WORD_SCORE)
        if hit is None:
            self.log.row("practice_missing", menu="battle_school")
            raise self.unknown("training: practice button", r, "no practice button in Battle School (art or word); "
                                                               "see nav_battle_school.png")
        self.click(hit[0], hit[1], "battle_school.practice", "discovered", template=hit[3], score=round(hit[2], 3))
        return r, False

    def training(self) -> None:
        """The practice match (run 14): the practice button -> CONNECTING -> the practice lobby (CLobbyScreen, "PRACTICE
        MODE": our card, the map picker, QUIT, CONFIRM; ``nav_training_0.png``) -> CONFIRM (the checkmark, found by the
        ready art) -> the same screen's loadout stage (tower picker, three slots + bonus, powers, BACK, READY!;
        ``nav_training_loadout.png``): three tower cards of the picker's first page (:data:`LOADOUT_CARDS`) -> READY!
        -> the game screen."""
        self.say("training match ...")
        prev_read, _ = self.open_practice()
        r = self.wait("training: practice lobby", CLASSES["lobby"], self.t.match_start_s,
                      change_from=prev_read.classes, transient_classes=(CONNECTING_CLASS,))
        self.log.row("training_screen", step=0, classes=list(r.classes), training=r.has(CLASSES["training"]))
        self.sleep(2.0)
        self.save("nav_training_0.png", shows="the practice lobby: map picker + CONFIRM", diagnostic=True)
        if not self.press("training.confirm", T_READY, LOBBY_CONFIRM):
            raise self.unknown("training", r, "no confirm button in the practice lobby")
        self.sleep(3.0)
        r = self.read()
        if not r.has(CLASSES["game"]):  # the loadout stage: pick three towers, READY!
            if not r.has(CLASSES["lobby"]):
                raise self.unknown("training: loadout", r, "neither the lobby nor the game after CONFIRM")
            page = 0
            for i, (want, (x, y)) in enumerate(LOADOUT_PICKS):
                while page < want:
                    self.click(PICKER_RIGHT[0], PICKER_RIGHT[1], "training.picker_right", "fixed", page=page + 1)
                    self.sleep(1.0)
                    page += 1
                self.click(x, y, f"training.tower_card[{i}]", "fixed", page=page)
                self.sleep(0.8)
            self.sleep(1.0)
            self.save("nav_training_loadout.png", shows="the practice lobby's loadout stage with Dart Monkey, Mortar "
                                                        "and Dartling picked, before READY!", diagnostic=True)
            self.press("training.ready", T_READY, LOBBY_READY)
            r = self.wait("training: match start", CLASSES["game"], self.t.match_start_s,
                          transient_classes=(CONNECTING_CLASS,))
        self.sleep(self.t.settle_s + 2.0)
        self.shot("in_match.png")
        if {"in_match_mortar_target.png", "in_match_mortar_aim_screen.png"} & self.wanted:
            self.mortar(r)
        self.leave_training()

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

    def leave_training(self) -> None:
        """Run 15: the practice HUD has no pause button; its "Quit?" flag (:data:`QUIT_FIXED`) opens the SURRENDER?
        dialog (``nav_quit_popup.png``), answered with YES (:data:`QUIT_YES`), then whatever the client shows is
        ``end_training.png``."""
        here = self.read()
        self.click(QUIT_FIXED[0], QUIT_FIXED[1], "hud.quit", "fixed")
        r = self.wait("quit popup", None, 10.0, change_from=here.classes)
        self.sleep(1.0)
        self.save("nav_quit_popup.png", shows="what the HUD's Quit? flag opens", diagnostic=True)
        self.press("quit.confirm", T_READY, QUIT_YES)  # SURRENDER? NO / YES: the tick art does not match its tick
        r = self.wait("after the quit confirmation", None, self.t.step_s, change_from=r.classes)
        self.sleep(self.t.settle_s)
        self.shot("end_training.png")
        if not r.has(CLASSES["main_menu"]) and not self.press("end.home", T_HOME):
            self.press("end.continue", T_READY)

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
class AttachedGame:
    """``--no-launch``: the running game (pid), quit like ``GameProcess.quit`` (SIGTERM, then SIGKILL)."""

    def __init__(self, pid: int) -> None:
        self.pid = int(pid)
        self.log = None

    def alive(self) -> bool:
        try:
            os.kill(self.pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def quit(self, grace_s: float = 10.0) -> str:
        if not self.alive():
            return "already_exited"
        os.kill(self.pid, signal.SIGTERM)
        t0 = time.monotonic()
        while time.monotonic() - t0 < grace_s:
            if not self.alive():
                return "term"
            time.sleep(0.2)
        os.kill(self.pid, signal.SIGKILL)
        return "kill"


class TraceProbe:
    """Our loadout and tower count from the trace the recorder writes for the Training match (the ``recording``
    line of ``recorder.log`` names the file; ``bloonsim.trace.reader.Trace`` reads a growing file up to its last
    complete chunk)."""

    def __init__(self, recorder_log: Any) -> None:
        self.rlog = recorder_log
        self.path: Path | None = None

    def _trace(self) -> Any:
        if self.path is None and self.rlog is not None:
            self.rlog.poll()
            ev = self.rlog.last("recording")
            if ev is not None:
                self.path = Path(ev["path"])
        if self.path is None or not self.path.exists():
            return None
        from bloonsim.trace.reader import Trace

        try:
            return Trace(self.path)
        except Exception:  # noqa: BLE001 - a header not written yet
            return None

    @staticmethod
    def _slot(tr: Any) -> int:
        m = tr.match or {}
        s = m.get("local_slot", 0)
        return int(s) if s in (0, 1) else 0

    def loadout(self) -> list[str] | None:
        tr = self._trace()
        if tr is None:
            return None
        rec = tr.setup(self._slot(tr))
        return [str(t) for t in rec.get("towers", []) if t] if rec else None

    def towers(self) -> int | None:
        tr = self._trace()
        if tr is None:
            return None
        last = None
        try:
            for fr in tr.frames(self._slot(tr)):
                last = fr
        except Exception:  # noqa: BLE001 - the growing tail
            pass
        return None if last is None else len(last.towers)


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


def real_world(proc: Any, *, stop_file: Path, log: Any, max_clicks: int = 80) -> World:
    """The memscreen reader, Quartz capture of the launched pid's window, the guarded in-process input, the art
    detector, the trace probe."""
    from bloonsim.btv import memscreen as M
    from bloonsim.btv.inproc import InProcBackend
    from bloonsim.btv.session import GuardedBackend, StopSwitch
    from bloonsim.screen import backends as B

    holder: dict[str, Any] = {}

    def read_screen() -> ScreenRead:
        rd = holder.get("reader")
        if rd is None:
            try:
                rd = holder["reader"] = M.ScreenReader.attach(M.DEFAULT_NAME)
            except FileNotFoundError:
                return ScreenRead("UNKNOWN", (), "no screen segment")
        snap = rd.read()
        state, why = M.memory_vote(snap)
        classes = () if snap is None or snap.dormant else tuple(e.class_name for e in snap.top_subtree())
        return ScreenRead(state, classes, why)

    def grab() -> tuple[Any, Any]:
        cap = holder.get("cap")
        if cap is None:
            w = wait_window_onscreen(getattr(proc, "pid", None), B.find_game_window,
                                     find_all=lambda **kw: B.find_game_window(onscreen_only=False, **kw))
            cap = holder["cap"] = B.QuartzCapture(int(w["id"]))
        frame, win = cap.grab()
        for attempt in range(1, BLACK_RETRIES + 1):  # run 15: black frames once the window left the visible Space
            if float(frame.mean()) >= BLACK_MEAN:
                break
            print(f"  the capture is black (the game window is not visible: another Space / hidden); bringing the "
                  f"game to the front, retry {attempt} of {BLACK_RETRIES}", flush=True)
            pid = getattr(proc, "pid", None)
            if pid is not None:
                activate_pid(pid)
            time.sleep(1.5)
            frame, win = cap.grab()
        else:
            raise RuntimeError("the game window stays invisible to the capture (black frames): keep the game's "
                               "window on the visible Space while the tool runs")
        return frame, win

    def detector() -> Any:
        if "det" not in holder:
            from bloonsim.btv import screenstate as ss

            holder["det"] = ss.Detector() if _art_available() else None
        return holder["det"]

    def locate(frame: Any, win: Any, template: str) -> tuple[float, float, float] | None:
        det = detector()
        if det is None:
            return None
        h = det.locate(frame, template)
        if h is None:
            return None
        k = frame.shape[1] / float(win.w_pt) if getattr(win, "w_pt", 0) else float(getattr(win, "backing_scale", 1))
        cx, cy = h.centre
        return cx / k, cy / k, float(h.score)

    def detect(frame: Any) -> str:
        det = detector()
        return "UNKNOWN" if det is None else det.detect(frame).state

    def popup_button(frame: Any, win: Any) -> tuple[str, float, float] | None:
        det = detector()
        if det is None:
            return None
        from bloonsim.btv import screenstate as ss

        disc = ss.discover([(frame, win)], detector=det, scenes={})
        for b in ("close", "no", "ok"):
            e = disc.click_map.get(ss.POPUP, b)
            if e is not None:
                return (b, *e.centre)
        return None

    stop = StopSwitch(stop_file)
    backend = GuardedBackend(InProcBackend(pid=getattr(proc, "pid", None)), stop, phase="phase1", min_gap_s=0.6,
                             jitter_s=0.3, max_clicks=max_clicks, log=log)
    return World(proc=proc, read_screen=read_screen, grab=grab, backend=backend, locate=locate, detect=detect,
                 popup_button=popup_button, trace=TraceProbe(getattr(proc, "log", None)),
                 lobby_points=lobby_points())


def _art_available() -> bool:
    from bloonsim.screen.art import default_art

    return default_art().available


def _point(s: str | None) -> tuple[float, float] | None:
    if not s:
        return None
    try:
        x, y = (float(v) for v in s.split(","))
    except ValueError:
        raise SystemExit(f"expected X,Y (window points), got {s!r}")
    return x, y


def autonomous(a: argparse.Namespace, wanted: list[str]) -> int:
    from bloonsim.btv import process as P
    from bloonsim.btv.session import SessionLog

    out: Path = a.out
    out.mkdir(parents=True, exist_ok=True)
    log = SessionLog(out / "nav.jsonl", echo=None)
    log.row("start", argv=sys.argv[1:], wanted=wanted, arena=a.arena, features=LAUNCH_FEATURES)
    stop_file = Path(a.stop_file)
    if stop_file.exists():
        print(f"stop file {stop_file} exists: delete it first")
        return 3
    if a.no_launch:
        pids = P.GameProcess.game_pids()
        if len(pids) != 1:
            print(f"--no-launch needs exactly one running BTDB-Steam (found {pids})")
            return 3
        proc: Any = AttachedGame(pids[0])
        print(f"attached to BTDB-Steam pid {proc.pid} (it must run with the recorder's screen + input features)")
    else:
        problems = P.preconditions(True, stop_file=str(stop_file), features=LAUNCH_FEATURES)
        if problems:
            print("cannot launch: " + "; ".join(problems))
            log.row("refused_start", problems=problems)
            return 3
        print(f"launching the game with the recorder ({LAUNCH_FEATURES}) ...", flush=True)
        proc = P.launch(recorder=True, features=LAUNCH_FEATURES)
        log.row("launched", pid=proc.pid)
        ready = proc.wait_recorder_ready(30.0)
        log.row("recorder", ok=bool(ready), reason=ready.reason)
        if not ready:
            print(f"recorder not ready: {ready.reason}; quitting the game")
            proc.quit(10.0)
            return 4
        print(f"game pid {proc.pid}, recorder loaded")
    world = real_world(proc, stop_file=stop_file, log=log)
    print("waiting for the in-process input ...", flush=True)
    ok, why = world.backend.wait_ready(60.0, alive=proc.alive) or (True, "")
    log.row("input_ready", ok=ok, reason=why)
    if not ok:
        print(f"in-process input not ready: {why}; quitting the game")
        proc.quit(10.0)
        return 4
    print("input ready; waiting for the main menu (screen changes and waits are printed below) ...", flush=True)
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

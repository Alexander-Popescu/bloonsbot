"""The practice match on the real client: launch the game with the recorder dylib, walk it into a Battle School
practice match, hand it over, leave it, quit.  [IO]

Extracted from ``tools/take_lobby_shots.py`` (17 real runs on 2026-11-02, ``screen_calibration/lobby/nav.jsonl``);
that tool's Training route and ``python -m bloonsim.live.run practice`` both use this module.

* :class:`PracticeGame`: :meth:`~PracticeGame.launch` (``bloonsim.btv.process.launch(recorder=True, features=...)``,
  no online variable; waits for the dylib and the in-process input ring) or :meth:`~PracticeGame.attach` (a running
  game that has the dylib), :meth:`~PracticeGame.enter_practice` (returns once the game screen is up),
  :meth:`~PracticeGame.leave_match`, :meth:`~PracticeGame.quit` (SIGTERM, then SIGKILL).
* :class:`Navigator`: the walk itself. Which screen the game is on comes from the dylib's screen segment
  (``bloonsim.btv.memscreen``: the classes of the top screen's subtree) with fixed waits; buttons are found by the
  game's own art (``screenstate.Detector.locate``) or are fixed points of the 1089 x 770 window (:data:`REF_WINDOW`,
  scaled per axis to the real window). Input goes only through the dylib's in-process ring (``InProcBackend`` behind
  ``live.session.GuardedBackend``: the stop file, pacing, a click cap); never a global OS event.

The route (classes seen on the real client, runs 3-17)::

    CMainMenuScreen (+ CTitleOverlayScreen, CPlayerStatsOverlayScreen; CEventsPanelPopup ~4 s later: its BACK)
      -> Quick Play (art)                     CSelectPlayScreen (child of the menu)
      -> BATTLE SCHOOL (fixed point)          CTrainingScreen
      -> its practice button (art / word)     CLiNKMatchmakingScreen "CONNECTING" (a second; transient here only)
      -> CLobbyScreen "PRACTICE MODE": map picker, CONFIRM (the checkmark: the ready art)
      -> the same class, loadout stage: the tower picker (:data:`PICKER_COLUMNS`), READY!
      -> CGameScreen + CGameHudScreen_Tablet (the match; the recorder's setup records say mode Training)
    out: the HUD's "Quit?" flag -> CConfirmationScreen "SURRENDER?" YES -> CEndGameScreen "DEFEAT" -> its home art

Any timeout or unexpected screen saves ``unknown_<state>_<time>.png`` in the output folder, logs it and raises
:class:`Abort`; the caller quits the game (``PracticeGame.quit``). Every screen change, click, capture and stop is a
row of the ``SessionLog`` (``nav.jsonl``).
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STOP = ROOT / "game_data" / "traces" / "STOP"
#: the recorder features of a practice run: the trace file and the ring (the bot's memory feed), the screen segment
#: (the navigator's screen reads) and the in-process input ring (the menu clicks and the bot's actions)
LAUNCH_FEATURES = "trace,ring,screen,input"

WINDOW_WAIT_S = 20.0
#: a captured frame whose mean brightness (0-255) is below this is black: the window is on another Space or hidden
BLACK_MEAN = 3.0
BLACK_RETRIES = 2


def is_black(frame: Any) -> bool:
    """A capture of a window that is not visible (another Space / hidden) is black."""
    try:
        return float(frame.mean()) < BLACK_MEAN
    except Exception:  # noqa: BLE001 - a fake frame without mean()
        return False


# ======================================================================================================================
# the window
# ======================================================================================================================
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


def shot_row(name: str, frame: Any, win: Any) -> dict:
    return {"file": name, "wall": round(time.time(), 3), "x": win.x_pt, "y": win.y_pt, "w": win.w_pt, "h": win.h_pt,
            "scale": win.backing_scale, "frame_w": int(frame.shape[1]), "frame_h": int(frame.shape[0])}


def load_index(out: Path) -> dict:
    p = Path(out) / "shots.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


# ======================================================================================================================
# fixed points, art, screen classes
# ======================================================================================================================
#: the window the fixed points were measured on (window points incl. the title bar; the shots of 2026-10-26 / 27 and
#: 2026-11-02, 2178 x 1540 px at backing scale 2); other sizes scale them per axis
REF_WINDOW = (1089.0, 770.0)
#: the news / events panel's BACK (session.NEWS_BACK); Quick Play where its art matched on the real main-menu shots
NEWS_BACK = (68.0, 705.0)
#: the cross-promotion ad's BACK (CCrossPromoPopup after a match's HOME, 2026-11-02): tried on the second dismissal
PROMO_BACK = (202.0, 708.0)
#: Battle School's PRACTICE button where its art matched (runs 13-17) and the DEFEAT screen's HOME (run 16)
PRACTICE_FIXED = (319.8, 541.8)
HOME_FIXED = (136.8, 688.9)
QUICK_FIXED = (340.9, 387.7)
#: Quick Play's BATTLE SCHOOL button (CSelectPlayScreen, run 3: the lowest of its five). Runs 3-12 showed no practice
#: entry anywhere else (Quick Play's modes, the BATTLE ARENAS carousel, the private friends lobby)
SCHOOL_FIXED = (537.0, 618.0)
#: the practice lobby (CLobbyScreen, run 14): CONFIRM / READY! bottom-right (their checkmark matches the ready art;
#: these are the fallbacks), QUIT / BACK bottom-left (never clicked)
LOBBY_CONFIRM = (883.0, 718.0)
LOBBY_READY = (894.0, 718.0)
#: the CONNECTING screen (runs 10 and 13: a second or two before CLobbyScreen): transient in those waits only, a stop
#: anywhere else
CONNECTING_CLASS = "CLiNKMatchmakingScreen"
#: the practice match's tablet HUD (CGameHudScreen_Tablet, run 15): no pause button; the "Quit?" flag under the cash /
#: income panel opens the SURRENDER? dialog (CConfirmationScreen, run 16: NO ~(290, 540), YES ~(690, 540))
QUIT_FIXED = (531.0, 749.0)
QUIT_YES = (690.0, 540.0)
#: a point on our (left) field: a click there closes a Mortar's aim screen (CManualTargetScreen) left open (run 17:
#: Escape does not close it; a map click does, and sets the aim point there)
AIM_CLOSE = (300.0, 350.0)

#: the BATTLE ARENAS route (ROADMAP E10, ``live.run arena``). Quick Play's BATTLE ARENAS button (CSelectPlayScreen, run
#: 3 2026-11-01: the top of five); the room carousel (CRoomSelectScreen, runs 4-6 and 2026-11-02 16:17,
#: ``nav_arena*.png``): three cards per view, one card per LEFT chevron click, opened on the room last used; the first
#: view (page dot 1 lit) holds Yellow Stadium (entry 5, the lowest arena) on the LEFT, White Wasteland in the centre
ARENAS_FIXED = (540.0, 364.0)
ARENA_LEFT = (63.0, 401.0)
#: the left card's "Entry Cost" box (the private rooms' "Enter Battle!" sat there: (180, 450), runs 9-12 entered
#: CONNECTING from it); x 200 keeps clear of the left chevron drawn over the card's left edge (x 22-97)
ARENA_LEFT_CARD = (200.0, 455.0)
ARENA_ROOM = "Yellow Stadium"
#: the carousel's five page dots (window points; dot 1 at frame px (933, 1307) of the 2178 x 1540 shots)
ARENA_DOTS_X = (466.6, 505.2, 543.9, 582.5, 621.2)
ARENA_DOTS_Y = 653.5
#: a dot is lit when its brightness (0-255, the brightest channel) is this far above every other dot's
ARENA_DOT_MARGIN = 25.0
#: left clicks at most (2026-11-02 16:17: eight views, seven clicks from the last to the first). Blind (black
#: captures) the carousel is never clicked: whether it stops at the first view or wraps is not known, and a wrong
#: card can cost up to 25,000 medallions
ARENA_MAX_LEFT = 10
#: the reference first view (``screen_calibration/lobby/nav_arena_7.png``, git-ignored): its left card's logo region
#: (window points x0, y0, x1, y1) must match the live frame's to this mean absolute difference (0-255). The region
#: runs down to the card's ribbon (y 280): the Club Arena's Yellow Stadium (E10 match 2 attempt 1, 2026-11-03: a timed
#: "CLUB ARENA" card with a red BANANZA! ribbon, ``unknown_MAIN_MENU_152206.png``) differs there and above (logo
#: difference 57.6 against 11.3 for the plain card; every other arena card >= 51 on the 2026-11-02 shots)
ARENA_REF = "nav_arena_7.png"
ARENA_LOGO = (20.0, 115.0, 330.0, 280.0)
ARENA_LOGO_DIFF = 30.0
#: the three card slots of a carousel view: the x offset (window points) of the left / centre / right card from the
#: left one (2026-11-03: Yellow Stadium in the centre slot at +368, the club card at +736; the views no longer start
#: with Yellow Stadium on the left and the page dots went from five to four, so the card is found by its logo in any
#: slot, never by the dots)
ARENA_SLOTS_DX = (0.0, 368.0, 736.0)
#: the RIGHT chevron (the left one mirrored: x 1089 - 63)
ARENA_RIGHT = (1026.0, 401.0)
#: the carousel's BACK (bottom left, the rematch screen's BACK point)
ARENA_BACK = (71.0, 708.0)
#: the route main menu -> the Yellow Stadium card is tried this many times (backing out to the main menu between
#: tries) before the run stops; a stop screen (DISCONNECT / LOGIN), a matchmaking screen or the game gone stop at once
ARENA_ROUTE_TRIES = 3
#: black captures in a row on the carousel before the scan gives up on this try (each grab already retries twice)
ARENA_BLIND_GRABS = 3


def logo_diff(frame: Any, ref: Any, dx: float = 0.0) -> float | None:
    """Mean absolute difference (0-255) of the reference's left card logo region (:data:`ARENA_LOGO`) and the same
    region ``dx`` window points to the right on ``frame`` (a card slot, :data:`ARENA_SLOTS_DX`); each frame scaled
    from REF_WINDOW points to its own pixels; None when a frame is unusable, the sizes differ or the slot leaves the
    frame."""
    try:
        import numpy as np

        h, w = int(ref.shape[0]), int(ref.shape[1])
        if (int(frame.shape[0]), int(frame.shape[1])) != (h, w):
            return None
        sx, sy = w / REF_WINDOW[0], h / REF_WINDOW[1]
        x0, y0, x1, y1 = int(ARENA_LOGO[0] * sx), int(ARENA_LOGO[1] * sy), int(ARENA_LOGO[2] * sx), \
            int(ARENA_LOGO[3] * sy)
        fx0 = int((ARENA_LOGO[0] + dx) * sx)
        if fx0 < 0 or fx0 + (x1 - x0) > w:
            return None
        a = np.asarray(frame[y0:y1, fx0:fx0 + (x1 - x0), :3], dtype=np.int16)
        b = np.asarray(ref[y0:y1, x0:x1, :3], dtype=np.int16)
        if a.shape != b.shape or a.size == 0:
            return None
        return float(np.mean(np.abs(a - b)))
    except Exception:  # noqa: BLE001 - a fake frame
        return None


def arena_slot(frame: Any, ref: Any) -> tuple[int | None, list[float | None]]:
    """The card slot (index into :data:`ARENA_SLOTS_DX`) whose logo region matches the reference's Yellow Stadium
    card best within :data:`ARENA_LOGO_DIFF` (None: no slot does), and every slot's difference."""
    diffs = [logo_diff(frame, ref, dx) for dx in ARENA_SLOTS_DX]
    ok = [(d, i) for i, d in enumerate(diffs) if d is not None and d <= ARENA_LOGO_DIFF]
    return (min(ok)[1] if ok else None), diffs


#: the arena lobby (E10 match 1, 2026-11-02: ``lobby_loadout.png`` / ``lobby_wait.png``): CLobbyScreen comes up with an
#: intro animation (trophy and coins, no picker) for several seconds; picks clicked then are lost (match 1 got a random
#: loadout). The "Choose Towers" panel (window points x0, y0, x1, y1) is bright blue once the picker is up: its mean
#: blue channel is above PICKER_PANEL_BLUE (the intro's dark background is far below). Blind: a fixed wait
PICKER_PANEL = (120.0, 380.0, 500.0, 620.0)
PICKER_PANEL_BLUE = 120.0
PICKER_WAIT_S = 20.0
PICKER_BLIND_WAIT_S = 10.0
#: the arena match starts under a rules popup (CRuleSetPopup, "FREE POWERUPS / USE WISELY", ``in_match_arena.png``):
#: modal, it swallowed every click of match 1 (the touches reached the game, no tower was placed). Its close X
RULES_POPUP = "CRuleSetPopup"
RULES_CLOSE = (665.0, 177.0)
#: after an arena match the game shows the rematch screen (CLobbyScreen alone, "Opponent declined", BACK bottom-left;
#: ``unknown_CLobbyScreen_232059.png`` of match 1) instead of CEndGameScreen
POSTMATCH_BACK = (71.0, 708.0)


def picker_visible(frame: Any) -> bool | None:
    """Whether the lobby's tower picker panel is up (:data:`PICKER_PANEL`); None when the frame cannot tell (black)."""
    if is_black(frame):
        return None
    try:
        h, w = int(frame.shape[0]), int(frame.shape[1])
        x0, y0, x1, y1 = (int(v * s) for v, s in zip(PICKER_PANEL, (w / REF_WINDOW[0], h / REF_WINDOW[1]) * 2))
        box = frame[y0:y1, x0:x1]
        if box.size == 0 or box.ndim != 3:
            return None
        return float(box[..., 2].mean()) >= PICKER_PANEL_BLUE
    except Exception:  # noqa: BLE001 - a fake frame
        return None


def frame_diff(a: Any, b: Any) -> float | None:
    """Mean absolute difference of two frames (0-255); None when one is missing or the shapes differ."""
    if a is None or b is None or getattr(a, "shape", None) != getattr(b, "shape", None):
        return None
    import numpy as np

    return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))


def arena_dots(frame: Any) -> list[float] | None:
    """The five page dots' brightness on a capture of the room carousel (None: black / no pixels)."""
    if is_black(frame):
        return None
    try:
        h, w = int(frame.shape[0]), int(frame.shape[1])
    except Exception:  # noqa: BLE001 - a fake frame
        return None
    out = []
    for x in ARENA_DOTS_X:
        px, py = x * w / REF_WINDOW[0], ARENA_DOTS_Y * h / REF_WINDOW[1]
        r = max(2, int(round(3.0 * w / REF_WINDOW[0])))
        box = frame[max(0, int(py) - r): int(py) + r + 1, max(0, int(px) - r): int(px) + r + 1]
        if box.size == 0:
            return None
        out.append(float(box[..., :3].max(axis=-1).mean()) if box.ndim == 3 else float(box.mean()))
    return out


def first_page_lit(frame: Any) -> bool | None:
    """Whether the carousel shows its first view (dot 1 lit, every other dot ARENA_DOT_MARGIN darker); None when
    the frame cannot tell (black: blind)."""
    d = arena_dots(frame)
    if d is None:
        return None
    return d[0] - max(d[1:]) >= ARENA_DOT_MARGIN


#: the loadout stage's tower picker (CLobbyScreen, runs 15-17: ``nav_picker_<n>.png``, ``nav_private_loadout.png``):
#: a grid of four visible columns x two rows; the right chevron scrolls it three columns per click until the last
#: column is in view (page 3 moved one column only). Card centres: columns x 193 / 274 / 354 / 431, rows y 455 / 556
PICKER_RIGHT = (490.0, 498.0)
PICKER_X = (193.0, 274.0, 354.0, 431.0)
PICKER_Y = (455.0, 556.0)
PICKER_STEP = 3
#: the picker's columns (top card, bottom card), left to right, as seen on this account (21 towers + one empty
#: cell; Cobra is not offered). Read off the real shots: page 0 Dart / Sniper / Bomb / Wizard over Tack / Ninja /
#: Boomerang / Buccaneer; page 1 Wizard / Spike Factory / Ice / Mortar over Buccaneer / Glue / Ace / Farm; page 2
#: Mortar / Super / Dartling / Engineer over Farm / Village / Heli / Sub; page 3 Super / Dartling / Engineer /
#: Bloonchipper over Village / Heli / Sub / (empty)
PICKER_COLUMNS: tuple[tuple[str, str | None], ...] = (
    ("DartMonkey", "TackTower"), ("SniperMonkey", "NinjaMonkey"), ("BombTower", "BoomerangThrower"),
    ("MonkeyApprentice", "MonkeyBuccaneer"), ("SpikeFactory", "GlueGunner"), ("IceTower", "MonkeyAce"),
    ("MortarTower", "BananaFarm"), ("SuperMonkey", "MonkeyVillage"), ("DartlingGun", "HeliPilot"),
    ("MonkeyEngineer", "MonkeySub"), ("Bloonchipper", None))
#: the towers the live aim work needs (Dart Monkey, Mortar, Dartling Gun): the default practice loadout
DEFAULT_LOADOUT = ("DartMonkey", "MortarTower", "DartlingGun")
#: towers picked in the lobby (LobbyRules.SelectableTowerCount; the fourth slot is the random bonus)
LOADOUT_SIZE = 3


def picker_page_start(page: int) -> int:
    """The first visible column of picker page ``page`` (0 = the page the lobby opens on)."""
    return min(PICKER_STEP * page, len(PICKER_COLUMNS) - len(PICKER_X))


def _picker_table() -> dict[str, tuple[int, tuple[float, float]]]:
    pages = 1 + -(-(len(PICKER_COLUMNS) - len(PICKER_X)) // PICKER_STEP)
    table: dict[str, tuple[int, tuple[float, float]]] = {}
    for page in range(pages):
        s = picker_page_start(page)
        for i, x in enumerate(PICKER_X):
            for row, y in enumerate(PICKER_Y):
                name = PICKER_COLUMNS[s + i][row]
                if name is not None and name not in table:
                    table[name] = (page, (x, y))
    return table


#: tower name -> (right-chevron clicks from the first page, card centre in REF_WINDOW points): the first page that
#: shows the tower
PICKER: dict[str, tuple[int, tuple[float, float]]] = _picker_table()


def loadout_picks(towers: Sequence[str]) -> list[tuple[str, int, tuple[float, float]]]:
    """The picker clicks for ``towers`` as (tower, page, point), in page order (the picker is only ever paged to the
    right). Raises ``ValueError`` for an unknown or repeated tower or more than :data:`LOADOUT_SIZE`."""
    towers = [str(t).strip() for t in towers if str(t).strip()]
    if len(towers) > LOADOUT_SIZE:
        raise ValueError(f"loadout {towers}: at most {LOADOUT_SIZE} towers (the fourth slot is the random bonus)")
    if len(set(towers)) != len(towers):
        raise ValueError(f"loadout {towers}: a tower named twice")
    bad = [t for t in towers if t not in PICKER]
    if bad:
        raise ValueError(f"loadout {towers}: not on the practice lobby's picker: {bad} (known: {sorted(PICKER)})")
    picks = [(t, *PICKER[t]) for t in towers]
    return sorted(picks, key=lambda p: p[1])


def parse_loadout(s: str | Sequence[str] | None) -> tuple[str, ...]:
    """``DartMonkey,MortarTower,DartlingGun`` -> the tuple, checked by :func:`loadout_picks`."""
    if s is None:
        return DEFAULT_LOADOUT
    names = tuple(t.strip() for t in (s.split(",") if isinstance(s, str) else s) if t.strip())
    loadout_picks(names)
    return names


#: the game's own art (``assets_local``) for the buttons a run looks for
T_QUICK = ("lobby_screen/play_icon",)
T_PRACTICE = ("lobby_screen/practice_icon",)
T_BACK = ("lobby_screen/back_icon",)
T_READY = ("lobby_screen/ready_icon", "lobby_screen/ready_icon_green", "in_game_pop_ups/ready_icon")
T_HOME = ("in_game_pop_ups/home_icon", "lobby_screen/home_icon")
#: a template counts as found at this masked NCC (the real main-menu buttons score 0.86-0.96, look-alikes <= 0.64)
FIND_SCORE = 0.8
#: the practice button's label as a word (the game's bitmap fonts). Words are a weaker vote than the art (on the real
#: main menu 'NEWS' scored 0.96 at its label but 0.90 in another font on the title), so a word counts only at
#: WORD_SCORE
PRACTICE_WORDS = tuple(f"word:{f}:{t}" for t in ("PRACTICE", "TRAINING", "PRACTICE MODE", "TRAINING MODE")
                       for f in ("oetztype_30_yellow_grey_stroke", "banner_red_stroke"))
WORD_SCORE = 0.92
#: Quick Play's mode menu (its class, run 3)
SELECT_PLAY = "CSelectPlayScreen"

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
    "end": r"^(CEndGameScreen|CWinScreen|CGameOverScreen)$",  # run 16: CEndGameScreen under CGameScreen
    "target": r"ManualTarget",
}
#: memscreen states that end a run at once
STOP_STATES = ("DISCONNECT", "LOGIN")


class Abort(RuntimeError):
    """The run stops here (unknown screen, timeout, the game gone); ``state`` names the screen. ``hard``: no retry
    helps (the game gone, a DISCONNECT / LOGIN screen, an unexpected matchmaking screen, a missing reference)."""

    def __init__(self, why: str, state: str = "UNKNOWN", *, hard: bool = False) -> None:
        super().__init__(why)
        self.state = state
        self.hard = hard


class InputClosed(RuntimeError):
    """An input after the input was closed (the tool's arena match runs without input)."""


class LaunchRefused(RuntimeError):
    """The game was not launched / attached, or not ready (the reason is printed); the game is quit already."""


class CaptureRefused(RuntimeError):
    """A screen capture asked for while :attr:`Navigator.in_match` is set (the arena match: from the READY press
    until the end screen is left, the run reads the memscreen ring only)."""


@dataclass(frozen=True)
class ScreenRead:
    """One read of the dylib's screen segment: the memscreen state, the classes of the top screen's subtree
    (pre-order, demangled), why the state is UNKNOWN (no segment, dormant, stale)."""

    state: str
    classes: tuple[str, ...] = ()
    why: str = ""

    def has(self, pattern: str | None) -> bool:
        return pattern is None or any(re.search(pattern, c) for c in self.classes)


def screen_once(name: str | None = None, reader: Any = None) -> dict[str, Any]:
    """One read of the dylib's screen segment as a log record (read-only; attaching never unlinks the game's
    segment): ``{"state", "classes", "why", "popups"}`` (``popups`` = the subtree's ``*Popup`` classes, e.g. the
    arena's ``CRuleSetPopup``). ``reader``: a ``memscreen.ScreenReader`` (tests); else the segment ``name`` (default
    ``memscreen.DEFAULT_NAME``) is attached for this read and closed. No segment: state UNKNOWN, why "no screen
    segment". ``LiveLoop`` logs it once at the match's first PlaceTower (``screen_at_first_place``)."""
    from bloonsim.btv import memscreen as M

    rd = reader
    if rd is None:
        try:
            rd = M.ScreenReader.attach(name or M.DEFAULT_NAME)
        except FileNotFoundError:
            return {"state": "UNKNOWN", "classes": [], "why": "no screen segment", "popups": []}
        except OSError as e:
            return {"state": "UNKNOWN", "classes": [], "why": f"screen segment: {e}", "popups": []}
    try:
        snap = rd.read()
        state, why = M.memory_vote(snap)
        classes = [] if snap is None or snap.dormant else [e.class_name for e in snap.top_subtree()]
    finally:
        if reader is None:
            rd.close()
    return {"state": state, "classes": classes, "why": why, "popups": [c for c in classes if c.endswith("Popup")]}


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
    * ``lobby_points``: filled lobby click-map points (``slot[0]``, ``power_slot[0]``, ``ready``; the tool's arena)"""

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
    place_s: float = 150.0  # the tool: waiting for the cash / a legal spot for the Mortar
    queue_s: float = 300.0  # the tool: arena matchmaking
    arena_match_s: float = 45 * 60.0
    poll_s: float = 0.5
    settle_s: float = 3.0  # after a screen appears, before its shot (animations, rows loading)


def _pts(row: Any) -> str:
    return f"({row[0]:.1f}, {row[1]:.1f})"


# ======================================================================================================================
# the navigator
# ======================================================================================================================
class Navigator:
    """The walk into a practice match and out of it (module docstring). ``out``: where the diagnostic shots
    (``nav_*.png``, ``unknown_*.png``, ``shots.json``) go; ``log``: a ``SessionLog`` (``nav.jsonl``); ``wanted``:
    shot names :meth:`shot` takes (``tools/take_lobby_shots.py``; none for a practice run)."""

    def __init__(self, world: World, out: Path, log: Any, *, wanted: Iterable[str] = (),
                 timeouts: Timeouts | None = None, echo: Callable[[str], None] | None = print) -> None:
        self.w = world
        self.out = Path(out)
        self.log = log
        self.wanted = set(wanted)
        self.t = timeouts or Timeouts()
        self.echo = echo or (lambda s: None)
        self.index = load_index(self.out)
        self.taken: list[str] = []
        self.skipped: dict[str, str] = {}
        self.input_closed = False
        self.news_tries = 0
        self.win: Any = None
        self.last_frame: Any = None  # the frame of the last save()
        self._last_classes: tuple[str, ...] | None = None
        #: the arena: where its named shots go, the end screen's shot name, how far the walk got
        self.shots_dir: Path | None = None
        self.end_name: str | None = None
        self.lobby_reached = False
        self.started = False
        #: the arena match (set at the READY press, cleared once the end / rematch screen is left): no capture, no
        #: PNG, no window listing, no activation; :meth:`grab` raises :class:`CaptureRefused`, :meth:`find` returns
        #: None, :meth:`keep` skips (each logged as ``capture_refused``)
        self.in_match = False
        #: the game window of the last capture before READY (the live session's window, no window listing in the
        #: match: :meth:`PracticeGame.match_window`)
        self.match_window: Any = None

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
            raise Abort("the game exited", "EXITED", hard=True)

    def read(self) -> ScreenRead:
        r = self.w.read_screen()
        if r.classes != self._last_classes:
            self.log.row("state", state=r.state, classes=list(r.classes), why=r.why)
            self.say(f"  screen: {r.state} {list(r.classes)}" + (f" ({r.why})" if r.why else ""))
            self._last_classes = r.classes
        return r

    def refuse_capture(self, what: str) -> None:
        self.log.row("capture_refused", what=what, reason="in match: memscreen only")
        self.say(f"  no capture in the match ({what})")

    def grab(self) -> tuple[Any, Any]:
        if self.in_match:
            self.refuse_capture("grab")
            raise CaptureRefused("no screen capture in the arena match (memscreen only)")
        frame, win = self.w.grab()
        self.win = win
        return frame, win

    def enter_match(self) -> None:
        """From here on (the arena's READY press) until :meth:`leave_match` has left the end screen: memscreen only."""
        self.match_window = self.win
        self.in_match = True
        self.log.row("in_match_guard", on=True)

    def exit_match(self, why: str) -> None:
        if self.in_match:
            self.in_match = False
            self.log.row("in_match_guard", on=False, why=why)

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
        row.update(shows=shows, state=r.state, classes=list(r.classes), diagnostic=diagnostic, source="auto",
                   blind=is_black(frame))
        self.index[name] = row
        (self.out / "shots.json").write_text(json.dumps(self.index, indent=1), encoding="utf-8")
        self.log.row("capture", file=name, diagnostic=diagnostic, state=r.state, classes=list(r.classes),
                     frame=[row["frame_w"], row["frame_h"]], window=[row["w"], row["h"]])
        if not diagnostic:
            self.taken.append(name)
        self.say(f"  saved {name}" + (" (diagnostic)" if diagnostic else ""))
        return name

    def shows(self, name: str) -> str:
        """What the shot ``name`` shows (the tool's shot list; empty here)."""
        return ""

    def shot(self, name: str) -> bool:
        """Take the shot ``name`` when it is wanted (``tools/take_lobby_shots.py``); a practice run wants none."""
        if name not in self.wanted:
            return False
        self.save(name, shows=self.shows(name))
        return True

    def skip(self, names: Sequence[str], why: str) -> None:
        for n in names:
            if n in self.wanted and n not in self.taken:
                self.skipped[n] = why
                self.log.row("skipped", file=n, reason=why)
                self.say(f"  skipped {n}: {why}")

    def unknown(self, step: str, r: ScreenRead | None, why: str, *, hard: bool = False) -> Abort:
        """Save ``unknown_<state>_<time>.png``, log, and return the Abort to raise (the caller retries the route
        when it can, :meth:`enter_arena`, else quits the game; ``hard``: no retry)."""
        st = r.state if r is not None else "UNKNOWN"
        tag = st if st != "UNKNOWN" or r is None or not r.classes else r.classes[0]
        tag = re.sub(r"[^A-Za-z0-9]+", "_", tag).strip("_") or "UNKNOWN"
        name = f"unknown_{tag}_{time.strftime('%H%M%S')}.png"
        try:
            self.save(name, shows=f"{step}: {why}", diagnostic=True)
        except Exception as e:  # noqa: BLE001 - the window may be gone; the log row says so
            name = f"(not saved: {type(e).__name__}: {e})"
        self.log.row("unknown", step=step, why=why, state=st, classes=list(r.classes) if r else [], screenshot=name,
                     hard=hard)
        self.say(f"STOP at {step}: {why} (screen {st} {list(r.classes) if r else []}); saved {name}")
        return Abort(f"{step}: {why}", st, hard=hard)

    def wait(self, step: str, pattern: str | None = None, timeout: float | None = None, *,
             change_from: tuple[str, ...] | None = None, popups: bool = False,
             not_top: str | None = None, new_class: tuple[str, ...] | None = None,
             queue_ok: bool = False, transient_classes: tuple[str, ...] = ()) -> ScreenRead:
        """Poll the screen segment until a non-transient screen whose classes match ``pattern`` (and differ from
        ``change_from``; the top is not ``not_top``; with ``new_class``, at least one class is not in that earlier
        list: a screen whose name is not known yet) is on top. DISCONNECT / LOGIN stop at once; with ``popups`` (the
        menu waits) a news panel or popup on top is dismissed (:meth:`dismiss`, at most 4 times); the timeout stops
        (unknown shot). A line is printed on every screen change (:meth:`read`) and every 4 s of waiting."""
        limit = self.t.step_s if timeout is None else timeout
        start = self.w.clock()
        deadline, note = start + limit, start + 4.0
        want = f"/{pattern}/" if pattern else "a new screen"
        dismissed = 0
        while True:
            self.check_alive()
            r = self.read()
            if r.state in STOP_STATES:
                raise self.unknown(step, r, f"{r.state} screen", hard=True)
            if not queue_ok and r.has(CLASSES["matchmaking"]) and r.classes \
                    and not any(c in transient_classes for c in r.classes):
                # matchmaking anywhere but the arena's own queue wait: quit before an opponent is found
                raise self.unknown(step, r, "a matchmaking screen (not expected here: stopped at once)", hard=True)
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

    def poll(self, step: str, pred: Callable[[ScreenRead], bool], timeout: float) -> ScreenRead | None:
        """Read the screen until ``pred`` holds (that read) or ``timeout`` passes (None: no verdict, nothing
        saved). DISCONNECT / LOGIN stop at once."""
        deadline = self.w.clock() + timeout
        while True:
            self.check_alive()
            r = self.read()
            if r.state in STOP_STATES:
                raise self.unknown(step, r, f"{r.state} screen", hard=True)
            if pred(r):
                return r
            if self.w.clock() >= deadline:
                return None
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
            fixed = NEWS_BACK if self.news_tries % 2 == 0 else PROMO_BACK
            self.news_tries += 1
            return self.press("news.back", T_BACK, fixed)
        if self.w.popup_button is None or self.in_match:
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
        if self.in_match:  # memscreen only: the caller falls back to its fixed point
            self.refuse_capture(f"find {step}")
            return None
        frame, win = self.grab()
        if is_black(frame):  # blind: the window is not visible to the capture; the caller falls back to a fixed point
            self.log.row("find", step=step, scores={}, found=None, blind=True)
            return None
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

    # ---- into the practice match ----
    def open_practice(self) -> tuple[ScreenRead, bool]:
        """Main menu -> Quick Play (CSelectPlayScreen) -> BATTLE SCHOOL (:data:`SCHOOL_FIXED`) -> the school screen
        (CTrainingScreen; logged as ``school_screen``, saved as ``nav_battle_school.png``) -> its practice button (art,
        else the words at :data:`WORD_SCORE`). Nothing else there is clicked. Returns (the school screen's read,
        False: the caller waits for the next screen)."""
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
        self.press("battle_school.practice", T_PRACTICE, PRACTICE_FIXED)
        return r, False

    def pick_loadout(self, picks: Sequence[tuple[str, int, tuple[float, float]]], prefix: str = "training") -> None:
        """The loadout stage: page the picker right (:data:`PICKER_RIGHT`) to each pick's page and click its card;
        the picks fill the loadout's slots in click order (runs 15-17: the trace's setup record holds them)."""
        page = 0
        for i, (tower, want, (x, y)) in enumerate(picks):
            while page < want:
                self.click(PICKER_RIGHT[0], PICKER_RIGHT[1], f"{prefix}.picker_right", "fixed", page=page + 1)
                self.sleep(1.0)
                page += 1
            self.click(x, y, f"{prefix}.tower_card[{i}]", "fixed", page=page, tower=tower)
            self.sleep(0.8)

    # ---- the arena (ROADMAP E10) ----
    def keep(self, name: str, shows: str) -> bool:
        """A named shot into the navigation's own folder ``out`` (the session's nav dir; its ``shots.json`` updated)
        when the capture is not black; False (logged ``skipped``) when blind or in the match. ``shots_dir``
        (``screen_calibration/lobby/``) is a read-only reference set: a run never writes there (only
        ``tools/take_lobby_shots.py`` does, on purpose; E10 match 2 overwrote ``lobby_loadout.png`` /
        ``lobby_wait.png`` / ``end_loss.png`` there)."""
        from bloonsim.screen.imaging import save_png

        if self.in_match:
            self.refuse_capture(f"shot {name}")
            self.skipped[name] = "in match: memscreen only"
            return False
        frame, win = self.grab()
        if is_black(frame):
            self.skipped[name] = "black capture (blind)"
            self.log.row("skipped", file=name, reason="black capture (blind)")
            self.say(f"  skipped {name}: black capture (blind)")
            return False
        d = self.out
        d.mkdir(parents=True, exist_ok=True)
        save_png(d / name, frame)
        r = self.read()
        row = shot_row(name, frame, win)
        row.update(shows=shows, state=r.state, classes=list(r.classes), diagnostic=False, source="arena")
        self.index[name] = row
        (d / "shots.json").write_text(json.dumps(self.index, indent=1), encoding="utf-8")
        self.log.row("capture", file=str(d / name), state=r.state, classes=list(r.classes),
                     frame=[row["frame_w"], row["frame_h"]], window=[row["w"], row["h"]])
        self.taken.append(name)
        self.say(f"  saved {d / name}")
        return True

    @staticmethod
    def postmatch(r: ScreenRead) -> bool:
        """The arena's rematch screen after a match: the lobby class on top, no game and no main menu under it
        (the pre-match lobby is a child of CMainMenuScreen)."""
        return (bool(r.classes) and r.has(CLASSES["lobby"]) and not r.has(CLASSES["game"])
                and not r.has(CLASSES["main_menu"]))

    @staticmethod
    def match_left(r: ScreenRead) -> bool:
        """Out of the match and its end / rematch screens: a settled screen with no game, end or lobby class (the
        main menu, or an overlay over it)."""
        return (bool(r.classes) and r.state != "LOADING" and not r.has(CLASSES["game"]) and not r.has(CLASSES["end"])
                and not r.has(CLASSES["lobby"]))

    def end_shot(self) -> None:
        """The end screen's shot: ``end_training.png`` when wanted (the tool), and ``end_name`` into the nav folder
        (:meth:`keep`); none in the arena match (:attr:`in_match`)."""
        if self.in_match:
            return
        self.shot("end_training.png")
        if self.end_name:
            self.keep(self.end_name, "the arena match's end screen")

    def open_arenas(self) -> ScreenRead:
        """Main menu -> Quick Play (CSelectPlayScreen) -> BATTLE ARENAS (:data:`ARENAS_FIXED`) -> the room carousel
        (CRoomSelectScreen under CMainMenuScreen). Nothing on the carousel is clicked here."""
        base = self.main_menu("arena: main menu")
        self.press("main_menu.quick_play", T_QUICK, QUICK_FIXED)
        r = self.wait("arena: quick play menu", CLASSES["select_play"], change_from=base.classes)
        self.sleep(1.5)
        self.click(ARENAS_FIXED[0], ARENAS_FIXED[1], "quick_play.battle_arenas", "fixed")
        r = self.wait("arena: room carousel", CLASSES["rooms"], change_from=r.classes)
        if r.has(CLASSES["matchmaking"]) or r.has(CLASSES["lobby"]) or r.has(CLASSES["game"]):
            raise self.unknown("arena: room carousel", r, "a matchmaking / lobby / game screen right after BATTLE "
                                                           "ARENAS (stopped)", hard=True)
        self.log.row("arena_screen", classes=list(r.classes))
        self.sleep(2.0)
        return r

    def arena_reference(self) -> Any:
        """The reference carousel view (:data:`ARENA_REF` in ``shots_dir``); without it Yellow Stadium's card cannot
        be told from the others: a hard stop (no retry helps)."""
        path = None if self.shots_dir is None else Path(self.shots_dir) / ARENA_REF
        if path is None or not path.is_file():
            raise self.unknown("arena: rooms", self.read(), f"no reference view {ARENA_REF} in the shots dir "
                                                             f"({self.shots_dir}): {ARENA_ROOM}'s card cannot be "
                                                             "verified (stopped before any room click)", hard=True)
        from bloonsim.screen.imaging import load_png

        return load_png(path)

    def steady_grab(self, size: tuple[float, float] | None) -> tuple[Any, Any]:
        """A capture whose window is ``size`` points (the carousel's first capture; None: any). E10 match 2 attempt 1
        (2026-11-03): one capture came back at about 589 x 418 points and the next fixed click was scaled into it, so
        a capture of another size is taken again (up to 3 grabs, 0.5 s apart) before anything is clicked."""
        got = None
        for _ in range(3):
            frame, win = self.grab()
            got = (getattr(win, "w_pt", None), getattr(win, "h_pt", None))
            if size is None or got == size:
                return frame, win
            self.log.row("window_changed", want=list(size), got=list(got))
            self.sleep(0.5)
        raise self.unknown("arena: rooms", self.read(), f"the game window stays {got} points, not {size} "
                                                         "(stopped before any room click)")

    def find_arena_room(self, rooms: ScreenRead) -> float:
        """Find Yellow Stadium's card on the room carousel by its logo in any of the three slots (:func:`arena_slot`
        against :meth:`arena_reference`): page LEFT until the card shows or the view stops moving (the left end, or
        :data:`ARENA_MAX_LEFT` turns), then RIGHT the same way. Returns the card slot's x offset (window points).
        Black captures are taken again (:data:`ARENA_BLIND_GRABS` in a row give up). Stops (unknown shot; the caller
        retries the route) when no view holds the card or a page turn leaves the carousel; nothing but the chevrons is
        clicked here."""
        ref = self.arena_reference()
        size: tuple[float, float] | None = None
        prev = None
        blind = 0
        direction, dir_turns, turns = "left", 0, 0
        for _ in range(2 * ARENA_MAX_LEFT + 2 + 2 * ARENA_BLIND_GRABS):
            frame, win = self.steady_grab(size)
            if is_black(frame):
                blind += 1
                self.log.row("arena_page", page_turns=turns, direction=direction, blind=True)
                if blind >= ARENA_BLIND_GRABS:
                    raise self.unknown("arena: rooms", self.read(), f"blind (black capture) {blind} times in a row at "
                                                                     "the room carousel: the card cannot be verified "
                                                                     "(stopped before any room click)")
                self.sleep(1.0)
                continue
            blind = 0
            if size is None:
                size = (getattr(win, "w_pt", None), getattr(win, "h_pt", None))
            slot, diffs = arena_slot(frame, ref)
            dots = arena_dots(frame)
            self.log.row("arena_page", page_turns=turns, direction=direction,
                         slot_diffs=[None if d is None else round(d, 1) for d in diffs],
                         dots=None if dots is None else [round(v) for v in dots], window=list(size))
            if slot is not None:
                dx = ARENA_SLOTS_DX[slot]
                self.log.row("arena_room", room=ARENA_ROOM, slot=slot, dx=dx, logo_diff=round(diffs[slot], 2),
                             page_turns=turns, reference=ARENA_REF)
                return dx
            moved = prev is None or (d := frame_diff(prev, frame)) is None or d >= 2.0
            prev = frame
            if not moved or dir_turns >= ARENA_MAX_LEFT:
                if direction == "right":
                    break
                direction, dir_turns = "right", 0
                self.log.row("arena_scan", direction="right", page_turns=turns,
                             why="the view stopped moving" if not moved else f"{ARENA_MAX_LEFT} left turns")
            pt, name = (ARENA_LEFT, "arena.page_left") if direction == "left" else (ARENA_RIGHT, "arena.page_right")
            self.click(pt[0], pt[1], name, "fixed", page=turns + 1)
            turns += 1
            dir_turns += 1
            self.sleep(1.5)
            now = self.read()
            if now.classes != rooms.classes:
                raise self.unknown("arena: rooms", now, "the page turn left the room carousel (stopped before any "
                                                        "room click)")
        raise self.unknown("arena: rooms", self.read(), f"no {ARENA_ROOM} card (logo difference <= "
                                                         f"{ARENA_LOGO_DIFF:g}) in any view after {turns} page turns "
                                                         "(stopped before any room click)")

    def back_to_main_menu(self) -> ScreenRead:
        """Back out of Quick Play / the room carousel to the bare main menu (BACK by its art in the bottom left, else
        :data:`ARENA_BACK`; an overlay is dismissed), at most 4 presses. A stop screen, a matchmaking / lobby / game
        screen or no way back is a hard stop."""
        for _ in range(4):
            self.check_alive()
            r = self.read()
            if r.state in STOP_STATES:
                raise self.unknown("arena: back", r, f"{r.state} screen", hard=True)
            if r.has(CLASSES["matchmaking"]) or r.has(CLASSES["lobby"]) or r.has(CLASSES["game"]):
                raise self.unknown("arena: back", r, "a matchmaking / lobby / game screen while backing out to the "
                                                      "main menu (stopped)", hard=True)
            if r.has(CLASSES["main_menu"]) and not r.has(CLASSES["rooms"]) and not r.has(CLASSES["select_play"]) \
                    and not self.overlay(r):
                self.log.row("arena_back", classes=list(r.classes))
                return r
            if not (self.overlay(r) and self.dismiss("arena: back", r)):
                self.press("arena.back", T_BACK, ARENA_BACK, region=(0.0, 560.0, 420.0, 770.0))
            self.sleep(2.0)
        raise self.unknown("arena: back", self.read(), "not back at the main menu after 4 BACK presses", hard=True)

    def enter_arena(self, loadout: Sequence[str] | None = DEFAULT_LOADOUT) -> ScreenRead:
        """The arena match (module docstring of ``live.run`` ``arena``): :meth:`open_arenas` ->
        :meth:`find_arena_room` (the route tried :data:`ARENA_ROUTE_TRIES` times, :meth:`back_to_main_menu` between
        tries; a hard stop is not retried) -> Yellow Stadium's card (its Entry Cost box in the slot it was found in)
        -> matchmaking (CLiNKMatchmakingScreen; up to ``queue_s`` for an opponent) -> the lobby (CLobbyScreen:
        ``lobby_loadout.png``; ``loadout`` picked) -> READY! -> the game screen, its rules popup closed.
        ``lobby_reached`` / ``started`` say how far it got (``started``: the match counts as the one match). From the
        READY press on (:meth:`enter_match`) the walk reads the memscreen ring only: no capture, no shot (E10 match 2,
        2026-11-03: ``lobby_wait.png``, ``in_match_rules_popup.png``, ``in_match_arena.png`` and ``end_loss.png`` were
        taken in the match; the reference set exists)."""
        picks = loadout_picks(loadout) if loadout else []
        self.say("battle arena match ...")
        for attempt in range(1, ARENA_ROUTE_TRIES + 1):
            try:
                rooms = self.open_arenas()
                dx = self.find_arena_room(rooms)
                break
            except Abort as e:
                if e.hard or attempt >= ARENA_ROUTE_TRIES:
                    raise
                self.log.row("arena_retry", attempt=attempt, why=str(e))
                self.say(f"  arena route try {attempt} of {ARENA_ROUTE_TRIES} did not reach the card ({e}): back to "
                         "the main menu, trying again")
                self.back_to_main_menu()
        self.click(ARENA_LEFT_CARD[0] + dx, ARENA_LEFT_CARD[1], "arena.room_enter", "fixed", room=ARENA_ROOM, dx=dx)
        r = self.wait("arena: matchmaking", f"{CLASSES['matchmaking']}|{CLASSES['lobby']}", 20.0,
                      change_from=rooms.classes, queue_ok=True)
        self.log.row("arena_queue", classes=list(r.classes))
        if not r.has(CLASSES["lobby"]):
            self.say(f"  matchmaking (up to {self.t.queue_s:g} s for an opponent) ...")
            r = self.wait("arena: opponent", CLASSES["lobby"], self.t.queue_s, queue_ok=True)
        self.lobby_reached = True
        self.log.row("arena_lobby", classes=list(r.classes))
        self.wait_picker()
        self.keep("lobby_loadout.png", "the arena lobby's loadout stage before the picks (map given, picker up)")
        self.pick_loadout(picks, prefix="arena")
        self.sleep(1.0)
        r = self.read()
        if not r.has(CLASSES["game"]):
            if not r.has(CLASSES["lobby"]):
                raise self.unknown("arena: loadout", r, "the tower picks left the lobby")
            self.press("arena.ready", T_READY, LOBBY_READY)
            self.enter_match()  # memscreen only from here until the end screen is left
            self.sleep(1.5)
            r = self.wait("arena: match start", CLASSES["game"], self.t.match_start_s,
                          transient_classes=(CONNECTING_CLASS,))
        else:
            self.enter_match()
        self.started = True
        self.log.row("in_match", classes=list(r.classes), picks=[p[0] for p in picks], arena=ARENA_ROOM)
        self.sleep(self.t.settle_s)
        return self.close_rules_popup()

    def wait_picker(self) -> None:
        """The arena lobby's intro animation: wait until the tower picker panel is up (:func:`picker_visible`, at
        most :data:`PICKER_WAIT_S`), then a short settle; blind, a fixed :data:`PICKER_BLIND_WAIT_S`."""
        start = self.w.clock()
        while True:
            frame, _win = self.grab()
            vis = picker_visible(frame)
            waited = self.w.clock() - start
            if vis is None:
                self.log.row("arena_picker", visible=None, waited_s=round(waited, 1), blind=True)
                self.sleep(max(0.0, PICKER_BLIND_WAIT_S - waited))
                return
            if vis:
                self.log.row("arena_picker", visible=True, waited_s=round(waited, 1))
                self.sleep(1.0)
                return
            if waited >= PICKER_WAIT_S:
                self.log.row("arena_picker", visible=False, waited_s=round(waited, 1))
                self.say(f"  the tower picker did not show within {PICKER_WAIT_S:g} s: picking anyway")
                return
            self.sleep(self.t.poll_s)

    def close_rules_popup(self) -> ScreenRead:
        """Before the bot gets input: close every popup in the match's screen subtree (a class ending in ``Popup``;
        E10 match 1: :data:`RULES_POPUP`, modal, it swallowed every field click). Memscreen only: the rules popup's
        close X is the fixed point :data:`RULES_CLOSE`, clicked at most twice until the class is gone (a memscreen
        re-check after each click); no capture, no art. A popup that stays, or another popup (no known close point),
        is logged and the match goes on (nothing else to do)."""
        r = self.read()
        for _ in range(3):  # popups may follow each other
            popups = [c for c in r.classes if c.endswith("Popup")]
            if not popups:
                return r
            name = popups[0]
            for attempt in (1, 2):
                if name != RULES_POPUP:
                    self.log.row("rules_popup", popup=name, closed=False, reason="no known close button")
                    self.say(f"  {name} has no known close button: the bot's clicks may be swallowed")
                    return r
                self.click(RULES_CLOSE[0], RULES_CLOSE[1], "match.rules_popup_close", "fixed", popup=name,
                           attempt=attempt)
                gone = self.poll("match popup", lambda x, n=name: n not in x.classes, 5.0)
                if gone is not None:
                    self.log.row("rules_popup", popup=name, closed=True, attempt=attempt)
                    self.sleep(1.0)
                    r = gone
                    break
            else:
                r = self.read()
                self.log.row("rules_popup", popup=name, closed=False, classes=list(r.classes))
                self.say(f"  {name} is still up after two clicks on its close button (the bot's clicks may be "
                         "swallowed)")
                return r
        return r

    def enter_practice(self, loadout: Sequence[str] | None = DEFAULT_LOADOUT) -> ScreenRead:
        """The practice match (runs 13-17): :meth:`open_practice` -> CONNECTING -> the practice lobby (CLobbyScreen,
        "PRACTICE MODE"; ``nav_training_0.png``) -> CONFIRM (the checkmark, found by the ready art) -> the same
        screen's loadout stage: ``loadout`` picked (:func:`loadout_picks`; None or empty: the lobby's own loadout;
        ``nav_training_loadout.png``) -> READY! -> the game screen, settled. Returns its read."""
        picks = loadout_picks(loadout) if loadout else []
        self.say("practice match ...")
        prev_read, _ = self.open_practice()
        r = self.wait("training: practice lobby", CLASSES["lobby"], self.t.match_start_s,
                      change_from=prev_read.classes, transient_classes=(CONNECTING_CLASS,))
        self.log.row("training_screen", step=0, classes=list(r.classes), training=r.has(CLASSES["training"]))
        self.sleep(2.0)
        self.save("nav_training_0.png", shows="the practice lobby: map picker + CONFIRM", diagnostic=True)
        self.press("training.confirm", T_READY, LOBBY_CONFIRM)
        self.sleep(3.0)
        r = self.read()
        if not r.has(CLASSES["game"]):  # the loadout stage: pick the towers, READY!
            if not r.has(CLASSES["lobby"]):
                raise self.unknown("training: loadout", r, "neither the lobby nor the game after CONFIRM")
            self.pick_loadout(picks)
            self.sleep(1.0)
            r = self.read()
            if not r.has(CLASSES["lobby"]) or r.has(CLASSES["game"]):
                raise self.unknown("training: loadout", r, "the tower picks left the lobby")
            self.save("nav_training_loadout.png", shows="the practice lobby's loadout stage with the picks made, "
                                                        "before READY!", diagnostic=True)
            self.press("training.ready", T_READY, LOBBY_READY)
            r = self.wait("training: match start", CLASSES["game"], self.t.match_start_s,
                          transient_classes=(CONNECTING_CLASS,))
        self.log.row("in_match", classes=list(r.classes), picks=[p[0] for p in picks])
        self.sleep(self.t.settle_s + 2.0)
        return r

    # ---- out of it ----
    def leave_match(self, *, to_menu: bool = False, wait_end_s: float = 0.0, over: str | None = None) -> ScreenRead:
        """Leave the match (runs 15-17). ``wait_end_s``: first wait that long for the end screen (the match ended by
        itself: no surrender). ``over``: read by the tree navigator only (``navigator2.LeaveMatch``). On the HUD: an open aim screen is closed by a field click (:data:`AIM_CLOSE`), then
        the "Quit?" flag (:data:`QUIT_FIXED`, clicked a second time when nothing opened: a panel may have taken the
        first click) -> SURRENDER? (``nav_quit_popup.png``) -> YES (:data:`QUIT_YES`). On the end screen
        (``end_training.png`` when wanted): its home art, else its continue. ``to_menu``: then wait for the main
        menu. Returns the last read. In the arena match (:attr:`in_match`): :meth:`leave_in_match`."""
        if self.in_match:
            return self.leave_in_match(to_menu=to_menu, wait_end_s=wait_end_s)
        self.say("leaving the match ...")
        r = self.read()
        if wait_end_s > 0 and not r.has(CLASSES["end"]) and not self.postmatch(r):
            r = self.poll("leave: end screen", lambda x: x.has(CLASSES["end"]) or self.postmatch(x),
                          wait_end_s) or self.read()
        if self.postmatch(r):  # an arena match over: the rematch screen, its BACK
            self.sleep(self.t.settle_s)
            self.end_shot()
            self.click(POSTMATCH_BACK[0], POSTMATCH_BACK[1], "postmatch.back", "fixed")
            if to_menu:
                r = self.main_menu("leave: main menu")
            self.log.row("left_match", classes=list(r.classes), via="postmatch")
            return r
        out = r.has(CLASSES["main_menu"]) and not r.has(CLASSES["game"])
        if not out:
            if not r.has(CLASSES["end"]):
                if not r.has(CLASSES["game"]):
                    raise self.unknown("leave", r, "neither the match nor its end screen")
                if r.has(CLASSES["target"]):
                    self.click(AIM_CLOSE[0], AIM_CLOSE[1], "leave.close_aim", "fixed")
                    self.sleep(1.0)
                    r = self.read()
                here = r
                popup = None
                for attempt in (1, 2):
                    self.click(QUIT_FIXED[0], QUIT_FIXED[1], "hud.quit", "fixed", attempt=attempt)
                    popup = self.poll("quit popup", lambda x: x.classes != here.classes and any(
                        c not in here.classes for c in x.classes), 5.0)
                    if popup is not None:
                        break
                    here = self.read()
                if popup is None:
                    raise self.unknown("quit popup", self.read(), "the Quit? flag opened nothing (2 clicks)")
                self.sleep(1.0)
                self.save("nav_quit_popup.png", shows="what the HUD's Quit? flag opens", diagnostic=True)
                self.press("quit.confirm", T_READY, QUIT_YES)  # SURRENDER? NO / YES: the tick art does not match
                r = self.wait("after the quit confirmation", None, self.t.step_s, change_from=popup.classes)
            self.sleep(self.t.settle_s)
            self.end_shot()
            if not r.has(CLASSES["main_menu"]) and not self.press("end.home", T_HOME, HOME_FIXED):
                self.press("end.continue", T_READY)
        if to_menu:
            r = self.main_menu("leave: main menu")
        self.log.row("left_match", classes=list(r.classes))
        return r

    def leave_in_match(self, *, to_menu: bool = True, wait_end_s: float = 0.0) -> ScreenRead:
        """:meth:`leave_match` in the arena match, memscreen only (no capture, no shot, no art): ``wait_end_s`` for
        the end screen; on the HUD a surrender (aim screen closed, the Quit? flag, YES at :data:`QUIT_YES`); then by
        class, fixed points only: CEndGameScreen -> its home (:data:`HOME_FIXED`, when it is still up after the
        settle), the rematch screen (CLobbyScreen alone; E10 match 2: the end screen moved there by itself) -> its
        BACK (:data:`POSTMATCH_BACK`), until no game / end / lobby class is left (:meth:`match_left`). Then the guard
        is off (:meth:`exit_match`) and ``to_menu`` waits for the main menu as usual. The game exiting raises the
        hard ``EXITED`` :class:`Abort` (``live.run arena``: a normal end after the match)."""
        self.say("leaving the arena match (memscreen only) ...")
        end = CLASSES["end"]
        r = self.read()

        def over(x: ScreenRead) -> bool:
            return self.match_left(x) or self.postmatch(x) or x.has(end)

        if wait_end_s > 0 and not over(r):
            r = self.poll("leave: end screen", over, wait_end_s) or self.read()
        if not over(r):
            if not r.has(CLASSES["game"]):
                raise self.unknown("leave", r, "neither the match nor its end screen")
            if r.has(CLASSES["target"]):
                self.click(AIM_CLOSE[0], AIM_CLOSE[1], "leave.close_aim", "fixed")
                self.sleep(1.0)
                r = self.read()
            here = r
            popup = None
            for attempt in (1, 2):
                self.click(QUIT_FIXED[0], QUIT_FIXED[1], "hud.quit", "fixed", attempt=attempt)
                popup = self.poll("quit popup", lambda x: x.classes != here.classes and any(
                    c not in here.classes for c in x.classes), 5.0)
                if popup is not None:
                    break
                here = self.read()
            if popup is None:
                raise self.unknown("quit popup", self.read(), "the Quit? flag opened nothing (2 clicks)")
            self.sleep(1.0)
            self.click(QUIT_YES[0], QUIT_YES[1], "quit.confirm", "fixed")
            r = self.wait("after the quit confirmation", None, self.t.step_s, change_from=popup.classes)
        via: list[str] = []
        for _ in range(6):
            if self.match_left(r):
                break
            if self.postmatch(r):
                self.sleep(self.t.settle_s)
                self.click(POSTMATCH_BACK[0], POSTMATCH_BACK[1], "postmatch.back", "fixed")
                via.append("postmatch")
            elif r.has(end):
                self.sleep(self.t.settle_s)
                now = self.read()
                if not (now.has(end) and not self.postmatch(now)):  # it moved on by itself (match 2)
                    r = now
                    continue
                self.click(HOME_FIXED[0], HOME_FIXED[1], "end.home", "fixed")
                via.append("end")
            prev = r.classes
            r = self.poll("leave: after the end screen", lambda x, p=prev: self.match_left(x) or (
                x.classes != p and (self.postmatch(x) or x.has(end))), self.t.step_s) or self.read()
        else:
            raise self.unknown("leave: after the end screen", r, "still on the end / rematch screens")
        self.exit_match("left the end screen")
        if to_menu:
            r = self.main_menu("leave: main menu")
        self.log.row("left_match", classes=list(r.classes), via="+".join(via) or "menu", memscreen_only=True)
        return r


# ======================================================================================================================
# the real world
# ======================================================================================================================
class AttachedGame:
    """A running game (pid), quit like ``GameProcess.quit`` (SIGTERM, then SIGKILL)."""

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
    """Our loadout and tower count from the trace the recorder writes for the match (the ``recording`` line of
    ``recorder.log`` names the file; ``bloonsim.trace.reader.Trace`` reads a growing file up to its last complete
    chunk)."""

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


def _art_available() -> bool:
    from bloonsim.screen.art import default_art

    return default_art().available


def real_world(proc: Any, *, stop_file: Path, log: Any, max_clicks: int = 80,
               echo: Callable[[str], None] = print) -> World:
    """The memscreen reader, Quartz capture of the launched pid's window, the guarded in-process input (the
    navigation's only input path: menus, the lobby, the HUD's Quit? flag; the bot's actions go through
    ``live.run._input_backend``), the art detector, the trace probe."""
    from bloonsim.btv import memscreen as M
    from bloonsim.btv.inproc import InProcBackend
    from bloonsim.live.session import GuardedBackend, StopSwitch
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
            echo(f"  the capture is black (the game window is not visible: another Space / hidden); bringing the "
                 f"game to the front, retry {attempt} of {BLACK_RETRIES}")
            pid = getattr(proc, "pid", None)
            if pid is not None:
                activate_pid(pid)
            time.sleep(1.5)
            frame, win = cap.grab()
        else:
            if not holder.get("blind"):
                holder["blind"] = True
                echo("  captures stay black: continuing blind (memory screen states + fixed points; no diagnostic "
                     "shots). Keep the game window visible for shots and the overlay.")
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
                 popup_button=popup_button, trace=TraceProbe(getattr(proc, "log", None)))


# ======================================================================================================================
# the game
# ======================================================================================================================
class PracticeGame:
    """The game process plus the navigator: :meth:`launch` / :meth:`attach`, :meth:`enter_practice`,
    :meth:`leave_match`, :meth:`quit` (idempotent; always call it, also after an :class:`Abort`). Any other error
    inside a navigation step becomes an :class:`Abort` with the unknown shot saved."""

    def __init__(self, world: World, out: Path, log: Any, *, timeouts: Timeouts | None = None,
                 echo: Callable[[str], None] | None = print, quit_grace_s: float = 10.0) -> None:
        self.world = world
        self.log = log
        self.nav = Navigator(world, out, log, timeouts=timeouts, echo=echo)
        self.quit_grace_s = quit_grace_s
        self.quit_how: str | None = None
        self.loadout: list[str] | None = None
        self.loadout_ok: bool | None = None  # check_loadout: the picks all in the match's loadout (None: not read)
        self._fresh = True

    @property
    def proc(self) -> Any:
        return self.world.proc

    @property
    def pid(self) -> int | None:
        return getattr(self.world.proc, "pid", None)

    # ---- launch / attach ----
    @classmethod
    def launch(cls, out: Path, *, stop_file: Path = DEFAULT_STOP, log: Any = None, trace_dir: str | None = None,
               ring: str | None = None, features: str = LAUNCH_FEATURES, echo: Callable[[str], None] = print,
               timeouts: Timeouts | None = None, recorder_wait_s: float = 30.0, input_wait_s: float = 60.0,
               process: Any = None, world_factory: Callable[..., World] | None = None,
               allow_matchmaking: bool = False, online_file: bool = False) -> "PracticeGame":
        """Launch the game with the recorder dylib (``features``; no online variable is set unless
        ``allow_matchmaking``), wait for the dylib and the in-process input ring. Raises :class:`LaunchRefused`
        (preconditions, recorder or input not ready: the game is quit then). ``allow_matchmaking`` / ``online_file``
        (``live.run arena`` only, after its typed-line lock): ``BTDB_TRACE_ALLOW_ONLINE=matchmaking`` +
        ``BTDB_TRACE_ONLINE_FILE=1`` (``launch_traced.launch``, which refuses unless the dylib's mode file says
        ``matchmaking``). ``process`` / ``world_factory``: ``bloonsim.btv.process`` and :func:`real_world` (tests)."""
        if process is None:
            from bloonsim.btv import process
        log = log if log is not None else _session_log(out)
        log.row("practice_start", features=features, stop_file=str(stop_file))
        problems = process.preconditions(True, stop_file=str(stop_file), features=features)
        if problems:
            log.row("refused_start", problems=problems)
            raise LaunchRefused("cannot launch: " + "; ".join(problems))
        echo(f"launching the game with the recorder ({features}) ...")
        kw: dict[str, Any] = {"recorder": True, "features": features}
        if trace_dir is not None:
            kw["dir"] = str(Path(trace_dir).resolve())
        if ring is not None:
            kw["ring"] = ring
        if allow_matchmaking:
            kw["allow_matchmaking"] = True
            kw["online_file"] = bool(online_file)
        try:
            proc = process.launch(**kw)
        except (getattr(process, "LaunchError", RuntimeError), ValueError) as e:
            log.row("refused_start", problems=[str(e)])
            raise LaunchRefused(f"cannot launch: {e}") from e
        log.row("launched", pid=proc.pid, allow_matchmaking=bool(allow_matchmaking), online_file=bool(online_file))
        ready = proc.wait_recorder_ready(recorder_wait_s)
        log.row("recorder", ok=bool(ready), reason=getattr(ready, "reason", ""))
        if not ready:
            proc.quit(10.0)
            raise LaunchRefused(f"recorder not ready: {getattr(ready, 'reason', '')}; the game was quit")
        echo(f"game pid {proc.pid}, recorder loaded")
        return cls._ready(proc, out, stop_file=stop_file, log=log, echo=echo, timeouts=timeouts,
                          input_wait_s=input_wait_s, world_factory=world_factory)

    @classmethod
    def attach(cls, out: Path, *, pid: int | None = None, stop_file: Path = DEFAULT_STOP, log: Any = None,
               echo: Callable[[str], None] = print, timeouts: Timeouts | None = None, input_wait_s: float = 60.0,
               process: Any = None, world_factory: Callable[..., World] | None = None) -> "PracticeGame":
        """The running game (``pid``, default: the one running ``BTDB-Steam``); it must run with the recorder's
        screen + input features. It is quit by :meth:`quit` like a launched one."""
        if process is None:
            from bloonsim.btv import process
        log = log if log is not None else _session_log(out)
        if pid is None:
            pids = process.GameProcess.game_pids()
            if len(pids) != 1:
                raise LaunchRefused(f"attaching needs exactly one running BTDB-Steam (found {pids})")
            pid = pids[0]
        proc = AttachedGame(pid)
        log.row("attached", pid=proc.pid)
        echo(f"attached to BTDB-Steam pid {proc.pid} (it must run with the recorder's screen + input features)")
        return cls._ready(proc, out, stop_file=stop_file, log=log, echo=echo, timeouts=timeouts,
                          input_wait_s=input_wait_s, world_factory=world_factory)

    @classmethod
    def _ready(cls, proc: Any, out: Path, *, stop_file: Path, log: Any, echo: Callable[[str], None],
               timeouts: Timeouts | None, input_wait_s: float,
               world_factory: Callable[..., World] | None) -> "PracticeGame":
        world = (world_factory or real_world)(proc, stop_file=Path(stop_file), log=log, echo=echo)
        echo("waiting for the in-process input ...")
        ok, why = world.backend.wait_ready(input_wait_s, alive=proc.alive) or (True, "")
        log.row("input_ready", ok=ok, reason=why)
        if not ok:
            proc.quit(10.0)
            raise LaunchRefused(f"in-process input not ready: {why}; the game was quit")
        echo("input ready; waiting for the main menu ...")
        return cls(world, out, log, timeouts=timeouts, echo=echo)

    # ---- the match ----
    def _step(self, step: str, fn: Callable[..., Any], *a: Any, **kw: Any) -> Any:
        try:
            return fn(*a, **kw)
        except (Abort, KeyboardInterrupt):
            raise
        except Exception as e:  # noqa: BLE001 - any failure is a stop with the unknown shot
            self.log.row("error", step=step, error=f"{type(e).__name__}: {e}")
            try:
                r = self.world.read_screen()
            except Exception:  # noqa: BLE001
                r = None
            raise self.nav.unknown(step, r, f"{type(e).__name__}: {e}") from e

    def enter_practice(self, loadout: Sequence[str] | None = DEFAULT_LOADOUT) -> ScreenRead:
        """Main menu (right after a launch: an extra settle for the events panel) -> the practice match with
        ``loadout``; returns once the game screen is up. The match's loadout from the trace is logged
        (``loadout_check``; a mismatch is printed, not a stop: the bot plays what memory says)."""
        if loadout:
            loadout_picks(loadout)  # an unknown tower is refused before any click
        if self._fresh:
            self._step("launch: main menu", self.nav.main_menu, "launch: main menu",
                       settle_s=self.nav.t.settle_s + 3.0)
            self._fresh = False
        r = self._step("enter practice", self.nav.enter_practice, loadout)
        self.check_loadout(loadout or ())
        return r

    def enter_arena(self, loadout: Sequence[str] | None = DEFAULT_LOADOUT, *,
                    shots_dir: Path | None = None, room: str | None = None) -> ScreenRead:
        """Main menu -> the Yellow Stadium arena match with ``loadout`` (:meth:`Navigator.enter_arena`); ``room``:
        only :data:`ARENA_ROOM` on this fixed-point path (another room needs ``--ui``: ``run.UIGame.enter_arena``);
        ``shots_dir``: the read-only reference set (the carousel's :data:`ARENA_REF`); the run's own shots go to the
        nav folder. ``nav.lobby_reached`` / ``nav.started`` say how far it got."""
        if room is not None and str(room) != ARENA_ROOM:
            raise ValueError(f"arena room {room!r}: the fixed-point path enters {ARENA_ROOM} only (use --ui)")
        if loadout:
            loadout_picks(loadout)
        self.nav.shots_dir = Path(shots_dir) if shots_dir is not None else None
        if self._fresh:
            self._step("launch: main menu", self.nav.main_menu, "launch: main menu",
                       settle_s=self.nav.t.settle_s + 3.0)
            self._fresh = False
        r = self._step("enter arena", self.nav.enter_arena, loadout)
        self.check_loadout(loadout or ())
        return r

    def check_loadout(self, wanted: Sequence[str], timeout_s: float = 15.0) -> list[str] | None:
        tr = self.world.trace
        got = None
        deadline = self.world.clock() + timeout_s
        while tr is not None and got is None:
            try:
                got = tr.loadout()
            except Exception:  # noqa: BLE001 - a trace being written
                got = None
            if got is not None or self.world.clock() >= deadline:
                break
            self.world.sleep(1.0)
        ok = None if got is None else set(wanted) <= set(got)
        self.loadout, self.loadout_ok = got, ok
        self.log.row("loadout_check", wanted=list(wanted), got=got, ok=ok)
        if ok is False:
            self.nav.say(f"  the match's loadout {got} does not hold the picks {list(wanted)} (playing it anyway)")
        return got

    def leave_match(self, *, to_menu: bool = True, wait_end_s: float = 0.0, over: str | None = None) -> ScreenRead:
        return self._step("leave match", self.nav.leave_match, to_menu=to_menu, wait_end_s=wait_end_s, over=over)

    def find_window(self) -> dict | None:
        """The game window (``backends.find_game_window`` of this pid; also off the visible Space)."""
        from bloonsim.screen import backends as B

        pid = self.pid
        return B.find_game_window(pid=pid) or B.find_game_window(pid=pid, onscreen_only=False)

    def match_window(self) -> dict | None:
        """The game window as the last capture before the arena's READY saw it (:attr:`Navigator.match_window`), in
        ``find_game_window``'s form: the live session's window without a window listing in the match. None when no
        capture was taken (the session then refuses to arm: no window)."""
        w = self.nav.match_window
        if w is None:
            self.log.row("match_window", found=False)
            return None
        return {"id": getattr(w, "window_id", None), "x": float(w.x_pt), "y": float(w.y_pt), "w": float(w.w_pt),
                "h": float(w.h_pt), "owner": str(getattr(w, "owner", "") or ""),
                "title": str(getattr(w, "title", "") or "")}

    def quit(self) -> str | None:
        """Quit the game once (SIGTERM, then SIGKILL after ``quit_grace_s``)."""
        if self.quit_how is not None:
            return self.quit_how
        proc = self.world.proc
        try:
            self.log.row("quit", pid=getattr(proc, "pid", None))
            self.quit_how = proc.quit(self.quit_grace_s) if proc is not None else "none"
            self.log.row("quit_done", how=self.quit_how)
        except Exception as e:  # noqa: BLE001
            self.quit_how = f"failed: {type(e).__name__}: {e}"
            self.log.row("quit_failed", error=self.quit_how)
        return self.quit_how


def _session_log(out: Path) -> Any:
    from bloonsim.live.session import SessionLog

    Path(out).mkdir(parents=True, exist_ok=True)
    return SessionLog(Path(out) / "nav.jsonl", echo=None)

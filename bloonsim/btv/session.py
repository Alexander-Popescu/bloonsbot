"""The Battles TV session loop: launch -> T100 board -> pick -> watch -> accept -> repeat -> quit -> dataset.  [IO]

Design: ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` sections 1a-1f (this module orchestrates all of them), 2
(the dry runs) and 7 (the gates). The five component modules (``process``, ``screenstate``, ``clickmap``,
``navigator``, ``picker``) are imported lazily, only by :func:`real_components`, and only through the small
Protocols defined here, so the loop is tested entirely with fakes (``tests/btv/test_session.py``) and never touches
the client.

Gates enforced here (section 7, 1f):

* ``run`` requires ``--armed``, and ``--armed`` is refused unless ``click_map.json`` carries ``"approved": true`` and a
  non-empty ``"approved_by"`` line (:func:`check_armed_gate`). The one armed input backend of this package is built by
  :func:`armed_backend`, which re-checks the gate it is handed: an :class:`~bloonsim.btv.inproc.InProcBackend`, whose
  commands the recorder dylib delivers inside the game process to the game's own view (design 1g; never a system-wide
  event). Recording happens only in ``run``: ``launcher(recorder=True)`` loads the dylib with
  ``trace,ring,screen,input`` (:data:`ARMED_FEATURES`).
* Dry runs launch with ``launcher(recorder=False)``: the dylib with ``screen,input`` only (:data:`DRY_FEATURES`: no
  trace file, no ring, no FixedProcess hook, nothing recorded). The session waits for the input segment to be active
  (:func:`wait_input_ready`) before the first command; a missing segment is :class:`HumanNeeded`, a dormant one
  :class:`Disarmed`.
* ``dryrun --phase 0`` constructs **no input backend and no navigator** and clicks nothing: it only screenshots,
  detects and discovers.
* ``dryrun --phase 1`` clicks only menu transitions (:data:`PHASE1_BUTTONS`):
  never a replay row, never a spectator control, never a play / matchmaking / purchase button (:class:`ClickPolicy`,
  checked by name before the navigator is called, and by rectangle in :class:`GuardedBackend` against the click map's
  denylist).
* The stop file (``<traces>/STOP``, default ``game_data/traces/STOP``) is checked before every click, key, detection
  and ring poll; when present the session posts nothing more, quits the game (``quit_on_stop``) and ends. A session
  refuses to start while it exists. Ctrl-C does the same.
* Rate cap: clicks at least ``min_click_gap_s`` (+ a random 0-``click_jitter_s``) apart, at most
  ``max_clicks_per_match`` clicks per match outside list scrolling; exceeding it disarms (the session ends).
* Competitive-match guard: a ``match N detected: local_slot != -1`` / ``spectating=0`` log line, a ``DORMANT`` line,
  or a ring header with ``match.spectating`` false stops everything and quits the game. The dylib refuses every
  input command itself once dormant (or while a live online match runs).
* Window binding: capture (and the input segment) only from the launched pid, after every launch
  (:func:`aim_capture`); a window is never matched by its title.

The session log is JSON lines (one row per state, click, recorder event, match event; ``kind`` + fields, ``t`` wall
time, ``el`` seconds since the start). Each match ends with one ``match`` row that holds the picker's row
(``t100_player``, ``rank``, ``board``, ``picked_via``, ...) and the watch result.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import signal
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable

# ------------------------------------------------------------------------------------------------------------------
# names (design 1b)
# ------------------------------------------------------------------------------------------------------------------
MAIN_MENU, LEADERBOARD, PLAYER_STATS, REPLAY_LIST = "MAIN_MENU", "LEADERBOARD", "PLAYER_STATS", "REPLAY_LIST"
SPECTATE_WAIT, SPECTATING, END_GAME, POPUP = "SPECTATE_WAIT", "SPECTATING", "END_GAME", "POPUP"
DISCONNECT, LOADING, LOGIN, UNKNOWN = "DISCONNECT", "LOADING", "LOGIN", "UNKNOWN"
#: the "BATTLES NEWS" panel the client opens by itself ~3 s after the main menu appears (dry run 0, 2026-10-26);
#: dismissed with its back button wherever it shows up
NEWS = "NEWS"
STATES = (MAIN_MENU, LEADERBOARD, PLAYER_STATS, REPLAY_LIST, SPECTATE_WAIT, SPECTATING, END_GAME, POPUP, NEWS,
          DISCONNECT, LOADING, LOGIN, UNKNOWN)
#: the summary's ``end`` when the game window disappeared under the session (closed by a human, or the game quit)
WINDOW_CLOSED = "game window closed"

DEFAULT_TRACES = Path("game_data/traces")
DEFAULT_CALIB_DIR = Path("screen_calibration/btv")
DEFAULT_CLICK_MAP = DEFAULT_CALIB_DIR / "click_map.json"
STOP_NAME = "STOP"
DEFAULT_RING = "btdb_live"
#: the launch postures (``BTDB_TRACE_FEATURES``; ``process.DRY_FEATURES`` / ``ARMED_FEATURES``, design 1g)
DRY_FEATURES = "screen,input"
ARMED_FEATURES = "trace,ring,screen,input"
#: the dataset holds pro games only (user, 2026-10-29): a match whose recorded arena room (recorder v8 ``room``
#: line: name + icon) holds none of these words is not ingested. The arena order from the top (user, 2026-10-29):
#: the boss arenas, ZOMG Superdome, BFB Colosseum, then MOAB Pit ("not that crazy": out), Ceramic Crucible is
#: several arenas down (out). Tournaments count. Room ids seen in the 2026-10-29 harvests: ZOMG, ZOMG_Club, BFB,
#: Boss_Dreadbloon, Current_Tournament, MOAB_Club, Ceramic, Ceramic_Club, Lead_Club, Rainbow, White, Yellow.
#: A match with no room line (older recorder) is left out of the pro tables and counted as ``room unknown``.
PRO_ROOM_WORDS = "boss,zomg,bfb,bloonarius,dreadbloon,lych,phayze,vortex,blastapopoulos,tournament"


def pro_room(run: Mapping[str, Any], words: str = PRO_ROOM_WORDS) -> tuple[bool | None, str]:
    """(pro, room text) of a recorded iteration: None when no room was recorded (unknown: ingested, flagged),
    else whether the room's name or icon holds one of ``words`` (case-insensitive)."""
    rooms = [e for e in run.get("recorder", []) if e.get("kind") == "room"]
    if not rooms and run.get("replay"):  # the replay posture: the room comes with the captured file's metadata
        rooms = [{"name": run["replay"].get("room") or "", "icon": run["replay"].get("icon") or ""}]
    if not rooms:
        return None, ""
    text = " ".join(f"{e.get('name', '')} {e.get('icon', '')}" for e in rooms).strip()
    low = text.lower()
    if not low:
        return None, ""
    ok = any(w.strip() and w.strip().lower() in low for w in words.split(","))
    return ok, text


#: the replay-capture posture (2026-10-29): the dylib copies the replay file the client downloads when a card is
#: opened (branch replay-dump: feature ``replay``, hook at CSpectateClient::DigestReplay, files under
#: ``<traces>/replays/<match id>.replay`` + ``.meta.json``, log line ``replay <id> bytes=N map=.. players=..``);
#: no frame recording (no ``trace``), so a card takes seconds, not the match's length
REPLAY_FEATURES = "replay,screen,input"


def features_for(recorder: bool, replay: bool = False) -> str:
    """The dylib's features of a launch: ``run`` (``recorder=True``) records and navigates, a dry run only
    navigates, the replay posture (``replay``) captures replay files and navigates."""
    if replay:
        return REPLAY_FEATURES
    return ARMED_FEATURES if recorder else DRY_FEATURES

#: menu transitions: the only clicks of ``dryrun --phase 1`` (design 1b.1, 2 D2). ``row[*]`` = any row index.
PHASE1_BUTTONS: dict[str, frozenset[str]] = {
    MAIN_MENU: frozenset({"leaderboards", "battles_tv"}),
    LEADERBOARD: frozenset({"tab[global]", "tab[weekly]", "tab[friends]", "tab[local]", "row[*]", "scroll_down",
                            "back"}),
    PLAYER_STATS: frozenset({"replays", "back"}),
    REPLAY_LIST: frozenset({"back", "category[popular]", "category[recent]", "search_field"}),
    POPUP: frozenset({"ok", "close", "no"}),
    NEWS: frozenset({"back"}),
}
#: what an armed run adds: open a replay, the spectator controls, the post-match and error screens (design 1d, 1f)
ARMED_EXTRA_BUTTONS: dict[str, frozenset[str]] = {
    REPLAY_LIST: frozenset({"row[*]"}),
    SPECTATE_WAIT: frozenset({"back"}),
    SPECTATING: frozenset({"home", "fast_forward", "play"}),
    POPUP: frozenset({"yes"}),
    END_GAME: frozenset({"home", "continue"}),
    DISCONNECT: frozenset({"ok"}),
}
#: a button whose name holds one of these is never clicked, whatever the phase (play / matchmaking / purchase)
DENY_WORDS = ("play_button", "quick_play", "join", "create", "arena", "assault", "matchmak", "battle_button", "buy",
              "purchase", "watch_ad", "ad_", "store", "shop", "medal", "badge", "prestige", "unlock", "spend")
#: keys the session may type (the search field): letters, digits, space, return, backspace, escape
_KEY_OK = re.compile(r"^([a-z0-9]|space|return|backspace|delete|escape|minus|period|underscore)$")
#: how each state is left towards the main menu (design 1b.4 / 1d)
HOME_ROUTE: dict[str, str] = {LEADERBOARD: "back", PLAYER_STATS: "back", REPLAY_LIST: "back", SPECTATE_WAIT: "back",
                              SPECTATING: "home", END_GAME: "home", POPUP: "close", DISCONNECT: "ok", NEWS: "back"}



def home_button(nav: Any, state: str) -> str | None:
    """How ``state`` is left towards the main menu: :data:`HOME_ROUTE`, except a popup takes the navigator's
    ``popup_dismiss_button()`` when it has one (``close``, else the quit prompt's ``no``; dry run 1, 2026-10-27,
    ended on "the click map has no POPUP.close" in front of "Quit Bloons TD Battles? NO / YES")."""
    if state == POPUP:
        inner = getattr(nav, "nav", nav)  # GuardedNavigator wraps the navigator
        fn = getattr(inner, "popup_dismiss_button", None)
        if callable(fn):
            return fn()
    return HOME_ROUTE.get(state)


EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_HUMAN, EXIT_SAFETY = 0, 1, 2, 3, 4, 5


# ------------------------------------------------------------------------------------------------------------------
# errors
# ------------------------------------------------------------------------------------------------------------------
class Refused(RuntimeError):
    """The session must not start (a gate, the stop file, a precondition). Exit 3."""


class StopRequested(Exception):
    """The stop file appeared (or Ctrl-C): no further event is posted."""


class ClickRefused(RuntimeError):
    """A click the policy forbids (by name or by rectangle); the session ends (a wrong click is the risk)."""


class Disarmed(RuntimeError):
    """The rate cap was exceeded: the backend refuses every further event."""


class SafetyAbort(RuntimeError):
    """The competitive-match guard fired (we would be a player): everything stops, the game is quit. Exit 5."""


class HumanNeeded(RuntimeError):
    """A screen only the user can pass (sign-in, already online, an ad / purchase popup). Exit 4."""


class ComponentMissing(RuntimeError):
    """A sibling module (process / screenstate / clickmap / navigator / picker) lacks the API this loop expects."""


class WindowGone(RuntimeError):
    """The game window is not on screen any more (``QuartzCapture.grab``: ``window <id> is not on screen``): a human
    closed it or the game quit. Grabbing stops; the session ends with exit 4 (dry run 0, 2026-10-26, crashed on it)."""


def window_gone(exc: BaseException) -> bool:
    """Is ``exc`` the capture's "window not on screen"? Only a plain ``RuntimeError`` with that message (or a
    :class:`WindowGone`): the session's own ``RuntimeError`` subclasses (refusals, safety aborts) never are."""
    return isinstance(exc, WindowGone) or (type(exc) is RuntimeError and "not on screen" in str(exc))


# ------------------------------------------------------------------------------------------------------------------
# the Protocols the loop needs (the sibling modules' objects are adapted to these by real_components)
# ------------------------------------------------------------------------------------------------------------------
@runtime_checkable
class GameProc(Protocol):
    """``process.GameProcess`` (design 1a): the launched game."""

    pid: int

    def alive(self) -> bool: ...

    def quit(self, grace_s: float = 10.0) -> None: ...


class Launcher(Protocol):
    """``launch(recorder) -> GameProc``: ``recorder=False`` = a dry run (the dylib with :data:`DRY_FEATURES`: it
    navigates and records nothing), ``recorder=True`` = ``run`` (:data:`ARMED_FEATURES`)."""

    def __call__(self, *, recorder: bool) -> GameProc: ...


class NavigatorLike(Protocol):
    """``navigator.Navigator`` (design 1b.4) as the loop uses it. ``click`` makes one click on a click-map button of
    a recognised state (the navigator asserts the state, the target and the denylist, and retries the transition);
    ``back`` presses escape once (``UNKNOWN`` handling); ``screenshot`` saves the current frame and returns its path."""

    def detect(self) -> str: ...

    def click(self, state: str, button: str) -> bool: ...

    def back(self) -> None: ...

    def screenshot(self, tag: str) -> str | None: ...

    def type_text(self, text: str) -> None: ...

    def key(self, name: str) -> None: ...


class PickerLike(Protocol):
    """``picker`` (design 1c). ``refresh_board`` = step A (reads the T100 board through ``nav``, writes the cache,
    returns the entries; empty = unreadable: nothing is recorded); ``pick`` = steps B/C (walks to a T100 player's
    replay through ``nav`` and opens it; None = "no T100 match available", never an arbitrary row). Optional:
    ``write_sidecar(trace, pick, session_id)``, ``accept(trace, min_round=, rules=) -> (bool, reason)``,
    ``match_row(pick) -> dict``, ``mark_recorded(pick, outcome)``."""

    def refresh_board(self, nav: Any, board: str) -> Sequence[Any]: ...

    def pick(self, nav: Any, route: str) -> Any | None: ...


class ScreenLike(Protocol):
    """Window capture for the dry runs (``screen.backends``): ``wait_window(timeout_s) -> bool``, ``grab() -> frame``,
    ``save(frame, path)``."""

    def wait_window(self, timeout_s: float) -> bool: ...

    def grab(self) -> Any: ...

    def save(self, frame: Any, path: Path) -> None: ...


@dataclass
class Components:
    """Everything the loop talks to; :func:`real_components` builds the real ones, tests pass fakes.

    * ``launcher(recorder=bool) -> GameProc``; ``preconditions(recorder) -> [problem, ...]``
    * ``navigator_factory(backend, log) -> NavigatorLike`` (the backend is already guarded)
    * ``picker``; ``feed_opener(trace_path, ff) -> reader`` (opened; raises ``FileNotFoundError`` /
      ``TimeoutError`` while the ring is not recording yet); ``rules_check(setup_records, want) -> (action, mode,
      ruleset, notes)`` (default :func:`default_rules_check` = ``picker.early_rules_check``)
    * dry runs: ``screen``, ``detector(frame) -> state``, ``discoverer(state, shot_path, frame) -> dict`` (click-map
      entries it wrote)
    * ``dataset(argv) -> exit code`` (``tools/build_dataset.py``); ``backend_factory(gate) -> backend``
      (:func:`armed_backend`)."""

    launcher: Callable[..., GameProc]
    preconditions: Callable[[bool], list[str]] = lambda recorder: []
    navigator_factory: Callable[[Any, "SessionLog"], Any] | None = None
    picker: Any = None
    feed_opener: Callable[[Path, bool], Any] | None = None
    rules_check: Callable[[list[dict[str, Any]], str], tuple[str, str | None, str | None, list[str]]] | None = None
    screen: Any = None
    detector: Callable[[Any], str] | None = None
    discoverer: Callable[..., Any] | None = None
    dataset: Callable[[list[str]], int] | None = None
    backend_factory: Callable[["Gate"], Any] | None = None


# ------------------------------------------------------------------------------------------------------------------
# config
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class SessionConfig:
    """``run`` / ``dryrun`` options (design 1e; times in seconds)."""

    traces: Path = DEFAULT_TRACES
    log_path: Path | None = None
    click_map: Path = DEFAULT_CLICK_MAP
    stop_file: Path | None = None  # default <traces>/STOP
    ring_name: str = DEFAULT_RING
    matches: int | None = None
    hours: float | None = None
    max_attempts: int | None = None  # default 3 x matches + 5 when matches is set
    min_round: int = 12
    rules: str = "Default"
    board: str = "global"
    category: str = "popular"  # the Battles TV list the script mode records from (CATEGORY_POINTS)
    every: int = 1  # the recorder's BTDB_TRACE_EVERY: record every N-th tick (script mode --every)
    compact: bool = False  # script mode: extract every recorded match into the dataset, then delete the raw trace
    names: list[str] | None = None  # script mode: the players searched for, ``per_name`` cards each (SEARCH step)
    per_name: int = 4
    pro_rooms: str = PRO_ROOM_WORDS  # script mode: the arena rooms that count as pro play (comma list of words)
    replay: bool = False  # script mode: the replay-capture posture (REPLAY_FEATURES, REPLAY_SCRIPT)
    route: str = "auto"
    ff: bool = False
    ff_trial: bool = False
    discover: bool = False
    armed: bool = False
    quit_on_stop: bool = True
    # timings
    recorder_wait_s: float = 20.0
    input_wait_s: float = 60.0  # the input segment active with a live drain heartbeat (design 1g)
    menu_wait_s: float = 90.0
    ring_wait_s: float = 60.0
    poll_hz: float = 2.0
    stall_s: float = 20.0
    rules_abort_s: float = 5.0
    max_match_s: float = 40 * 60.0
    end_screen_wait_s: float = 60.0
    ended_wait_s: float = 30.0
    complete_quiet_s: float = 3.0
    unloaded_wait_s: float = 15.0
    crash_wait_s: float = 10.0
    max_crashes: int = 3
    quit_grace_s: float = 10.0
    detect_every_s: float = 1.0
    # rate cap (1f)
    min_click_gap_s: float = 1.0
    click_jitter_s: float = 0.6
    max_clicks_per_match: int = 60
    # dry runs
    dry_out: Path = DEFAULT_CALIB_DIR / "dryrun"
    shots_s: float = 30.0
    shot_every_s: float = 2.0
    no_click: bool = False

    def __post_init__(self) -> None:
        # absolute once, here: the recorder's BTDB_TRACE_DIR, the recorder.log tail and the stop file must name the
        # same directory, and the game's cwd is the app bundle's (dry run 1, 2026-10-27: a relative dir split them)
        self.traces = Path(os.path.abspath(self.traces))
        if self.stop_file is not None:
            self.stop_file = Path(os.path.abspath(self.stop_file))

    def stop_path(self) -> Path:
        return Path(self.stop_file) if self.stop_file is not None else Path(self.traces) / STOP_NAME


# ------------------------------------------------------------------------------------------------------------------
# log, stop switch, recorder log tail
# ------------------------------------------------------------------------------------------------------------------
class SessionLog:
    """JSON lines, one row per event, flushed per line. ``rows`` keeps them in memory too (summary, tests)."""

    def __init__(self, path: Path | None, *, echo: Callable[[str], None] | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.echo = echo
        self.rows: list[dict[str, Any]] = []
        self.t0 = time.monotonic()
        self._fh = None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = self.path.open("a", encoding="utf-8")

    def row(self, kind: str, **fields: Any) -> dict[str, Any]:
        r = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "el": round(time.monotonic() - self.t0, 3), "kind": kind}
        for k, v in fields.items():
            r[k + "_" if k in ("t", "el", "kind") else k] = v
        self.rows.append(r)
        line = json.dumps(r, default=str, sort_keys=False)
        if self._fh is not None:
            self._fh.write(line + "\n")
            self._fh.flush()
        if self.echo is not None:
            self.echo(line)
        return r

    def kinds(self, kind: str) -> list[dict[str, Any]]:
        return [r for r in self.rows if r["kind"] == kind]

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


class StopSwitch:
    """The kill switch: ``check()`` raises :class:`StopRequested` when the stop file exists or Ctrl-C was seen."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.interrupted = False

    def requested(self) -> bool:
        return self.interrupted or self.path.exists()

    def check(self) -> None:
        if self.requested():
            raise StopRequested(f"stop file {self.path}" if self.path.exists() else "interrupted")


_LOG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("loaded", re.compile(r"recorder loaded into pid (?P<pid>\d+)")),
    ("armed", re.compile(r"hooks armed")),
    ("ring_armed", re.compile(r"ring (?P<name>\S+) armed")),
    ("match_detected", re.compile(r"match (?P<index>\d+) detected: local_slot=(?P<local_slot>-?\d+) "
                                  r"spectating=(?P<spectating>\d+)(?: online_flag=(?P<online_flag>\d+))?")),
    ("recording", re.compile(r"recording match (?P<index>\d+) to (?P<path>.+?)\s*$")),
    ("setup", re.compile(r"setup slot (?P<slot>\d+): map=(?P<map>\S+).*?mode=(?P<mode>\d+) rules=(?P<rules>\d+)"
                         r"(?: towers=(?P<towers>\d+))?")),
    ("ended", re.compile(r"match (?P<index>\d+) ended(?: \((?P<detail>.*)\))?")),
    ("players", re.compile(r"players slot (?P<slot>\d+): '(?P<p0>.*)' vs '(?P<p1>.*)'$")),
    ("room", re.compile(r"room slot (?P<slot>\d+): '(?P<name>.*)' crc (?P<crc>0x[0-9a-fA-F]+|0) icon '(?P<icon>.*)'$")),
    ("replay", re.compile(r"replay (?P<match_id>\S+) bytes=(?P<bytes>\d+) map=(?P<map>\S*) players='(?P<p0>.*)' vs "
                          r"'(?P<p1>.*?)'(?: room='(?P<room>.*)' icon='(?P<icon>.*)')?$")),
    ("replay_saved", re.compile(r"replay saved (?P<path>\S+) sha256=(?P<sha256>[0-9a-f]+)")),
    ("replay_skip", re.compile(r"replay skipped: (?P<reason>.*)$")),
    ("replay_armed", re.compile(r"replay hook armed")),
    ("replay_off", re.compile(r"replay hook off: (?P<reason>.*)$")),
    ("dormant", re.compile(r"DORMANT")),
    ("open_failed", re.compile(r"cannot open (?P<path>\S+)")),
    ("unloaded", re.compile(r"recorder unloaded")),
)


def parse_recorder_line(line: str) -> dict[str, Any] | None:
    """One ``recorder.log`` line -> ``{"kind", ...fields}`` (the line kinds of design section 0), else None."""
    text = line.strip()
    if text.startswith("["):
        text = text.split("]", 1)[-1].strip()
    for kind, pat in _LOG_PATTERNS:
        m = pat.search(text)
        if m is None:
            continue
        ev: dict[str, Any] = {"kind": kind}
        for k, v in m.groupdict().items():
            if v is None:
                continue
            ev[k] = int(v) if k in ("pid", "index", "local_slot", "spectating", "online_flag", "slot", "mode",
                                    "rules", "towers", "bytes") else v
        return ev
    return None


class RecorderLogTail:
    """Tails ``<traces>/recorder.log`` from the size it had when :meth:`mark` was called (the recorder appends one
    session after another): ``poll()`` returns the new complete lines as typed events."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.offset = 0
        self._part = b""

    def mark(self) -> None:
        self.offset = self.path.stat().st_size if self.path.exists() else 0
        self._part = b""

    def poll(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        size = self.path.stat().st_size
        if size < self.offset:  # truncated / replaced: read from the start
            self.offset, self._part = 0, b""
        if size == self.offset:
            return []
        with self.path.open("rb") as fh:
            fh.seek(self.offset)
            data = fh.read(size - self.offset)
        self.offset += len(data)
        buf = self._part + data
        lines = buf.split(b"\n")
        self._part = lines.pop()
        out = []
        for raw in lines:
            ev = parse_recorder_line(raw.decode("utf-8", "replace"))
            if ev is not None:
                out.append(ev)
        return out


# ------------------------------------------------------------------------------------------------------------------
# gates and the armed backend
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Gate:
    """A passed (or failed) gate: ``kind`` ``armed`` (an approved click map) or ``phase1`` (menu clicks of
    ``dryrun --phase 1``)."""

    kind: str
    ok: bool
    reason: str
    click_map: str = ""
    approved_by: str = ""


def check_armed_gate(click_map: Path) -> Gate:
    """Gate 2 (design 7): ``click_map.json`` exists, parses, and carries ``"approved": true`` and a non-empty
    ``"approved_by"`` line."""
    p = Path(click_map)
    if not p.is_file():
        return Gate("armed", False, f"no click map at {p} (run dryrun --phase 0 and 1, then the user approves it)",
                    str(p))
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return Gate("armed", False, f"click map {p} unreadable: {e}", str(p))
    if not isinstance(d, dict) or d.get("approved") is not True:
        return Gate("armed", False, f"click map {p} is not approved (\"approved\": true missing)", str(p))
    by = d.get("approved_by")
    if not isinstance(by, str) or not by.strip():
        return Gate("armed", False, f"click map {p} has no \"approved_by\" line", str(p))
    return Gate("armed", True, "approved", str(p), by.strip())


def phase1_gate(click_map: Path) -> Gate:
    """``dryrun --phase 1`` may click only when phase 0 wrote the main-menu entries it needs."""
    p = Path(click_map)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Gate("phase1", False, f"no readable click map at {p}: run dryrun --phase 0 first", str(p))
    mm = (d.get("states") or d).get(MAIN_MENU) if isinstance(d, dict) else None
    need = {"leaderboards", "battles_tv"}
    have = set(mm or {})
    if not need <= have:
        return Gate("phase1", False, f"click map {p} lacks {sorted(need - have)} in {MAIN_MENU}: run dryrun --phase 0",
                    str(p))
    return Gate("phase1", True, "main-menu entries present", str(p))


def armed_backend(gate: Gate) -> Any:
    """The only armed input backend of the auto-recorder (design 1b.4: one place, after the gates). Refuses unless
    ``gate`` passed."""
    if not isinstance(gate, Gate) or not gate.ok or gate.kind not in ("armed", "phase1"):
        raise Refused(f"refusing an armed input backend: {getattr(gate, 'reason', 'no gate')}")
    from bloonsim.btv.inproc import InProcBackend

    # in-process input (design 1g, the user's decision of 2026-10-26): the commands reach the game's own view through
    # the recorder dylib, never a system-wide event; bound to the launched pid by aim_capture after every launch
    return InProcBackend()


def aim_capture(obj: Any, proc: Any, log: "SessionLog | None" = None, what: str = "capture") -> bool:
    """Bind a frame source (the navigator's window grab, the dry runs' screen) or the input backend to the launched
    game: anything with an ``aim(pid)`` that returns truthy (``find_game_window(pid=...)`` for capture, the segment's
    pid for input). Without a pid (nothing launched by us) the owner-name match stays; never a title match."""
    pid = getattr(proc, "pid", None)
    fn = getattr(obj, "aim", None)
    if pid is None or not callable(fn) or not fn(int(pid)):
        return False
    if log is not None:
        log.row("aim", what=what, pid=int(pid))
    return True


def wait_input_ready(backend: Any, proc: Any, log: "SessionLog", timeout_s: float) -> None:
    """Before the first command after a launch: the in-process input segment must be this launch's, active, with a
    live drain heartbeat (``InProcBackend.wait_ready``). A backend without the check (dry-run / fake backends) passes.
    Not ready -> :class:`HumanNeeded`; dormant -> :class:`Disarmed` (a live online match was detected). Logged as an
    ``input_ready`` row."""
    fn = getattr(backend, "wait_ready", None)
    if not callable(fn):
        return
    res = fn(timeout_s, alive=getattr(proc, "alive", None))
    if res is None:
        return
    ok, why = res
    log.row("input_ready", ok=bool(ok), reason=why, pid=getattr(proc, "pid", None))
    if ok:
        return
    if "dormant" in why:
        raise Disarmed(f"in-process input refused: {why}")
    raise HumanNeeded(f"in-process input not ready: {why}")


def load_deny_rects(click_map: Path) -> list[tuple[float, float, float, float]]:
    """The denylisted rectangles (window points ``x, y, w, h``) of the click map: a top-level ``denylist`` list of
    ``{x, y, w, h}`` (or ``[x, y, w, h]``) and every entry whose name holds a :data:`DENY_WORDS` word."""
    try:
        d = json.loads(Path(click_map).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[tuple[float, float, float, float]] = []

    def rect(e: Any) -> tuple[float, float, float, float] | None:
        try:
            if isinstance(e, dict):
                return float(e["x"]), float(e["y"]), float(e["w"]), float(e["h"])
            if isinstance(e, (list, tuple)) and len(e) >= 4:
                return float(e[0]), float(e[1]), float(e[2]), float(e[3])
        except (KeyError, TypeError, ValueError):
            return None
        return None

    deny = d.get("denylist") or d.get("deny") or []
    if isinstance(deny, dict):
        deny = [v for vs in deny.values() for v in (vs if isinstance(vs, list) else [vs])]
    for e in deny:
        r = rect(e)
        if r is not None:
            out.append(r)
    states = d.get("states") if isinstance(d.get("states"), dict) else d
    for st, buttons in states.items():
        if st not in STATES or not isinstance(buttons, dict):
            continue
        for name, e in buttons.items():
            if any(w in name.lower() for w in DENY_WORDS):
                r = rect(e)
                if r is not None:
                    out.append(r)
    return out


def _button_matches(button: str, allowed: frozenset[str]) -> bool:
    if button in allowed:
        return True
    m = re.fullmatch(r"(\w+)\[\d+\]", button)
    return bool(m and f"{m.group(1)}[*]" in allowed)


class ClickPolicy:
    """Which ``(state, button)`` clicks a phase may make: ``phase0`` none, ``phase1`` :data:`PHASE1_BUTTONS`,
    ``armed`` those plus :data:`ARMED_EXTRA_BUTTONS`. A :data:`DENY_WORDS` name is refused in every phase."""

    def __init__(self, phase: str) -> None:
        if phase not in ("phase0", "phase1", "armed"):
            raise ValueError(phase)
        self.phase = phase
        allowed: dict[str, set[str]] = {}
        if phase in ("phase1", "armed"):
            for s, b in PHASE1_BUTTONS.items():
                allowed.setdefault(s, set()).update(b)
        if phase == "armed":
            for s, b in ARMED_EXTRA_BUTTONS.items():
                allowed.setdefault(s, set()).update(b)
        self.allowed = {s: frozenset(b) for s, b in allowed.items()}

    def refusal(self, state: str, button: str) -> str | None:
        low = button.lower()
        if any(w in low for w in DENY_WORDS):
            return f"{state}.{button}: a play / matchmaking / purchase button (denylisted)"
        if self.phase == "phase0":
            return f"{state}.{button}: dry run phase 0 makes no click"
        if state not in self.allowed or not _button_matches(button, self.allowed[state]):
            return f"{state}.{button}: not a {self.phase} click"
        return None

    def check(self, state: str, button: str) -> None:
        why = self.refusal(state, button)
        if why is not None:
            raise ClickRefused(why)


class GuardedBackend:
    """Wraps the input backend the navigator is given: the stop file before every event, no event at all in phase 0,
    no click / press inside a denylisted rectangle, clicks at least ``min_gap_s`` (+ jitter) apart, at most
    ``max_clicks`` clicks (then disarmed). ``drag`` (move / down / up) for list scrolling is not counted."""

    def __init__(self, inner: Any, stop: StopSwitch, *, phase: str, deny_rects: Sequence[tuple] = (),
                 min_gap_s: float = 1.0, jitter_s: float = 0.6, max_clicks: int = 60,
                 log: SessionLog | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, rng: random.Random | None = None) -> None:
        self.inner = inner
        self.stop = stop
        self.phase = phase
        self.deny = [tuple(float(v) for v in r[:4]) for r in deny_rects]
        self.min_gap_s = min_gap_s
        self.jitter_s = jitter_s
        self.max_clicks = max_clicks
        self.log = log
        self._sleep = sleep
        self._clock = clock
        self.rng = rng or random.Random()
        self.clicks = 0
        self.disarmed = False
        self._last = -math.inf

    def reset_match(self) -> None:
        self.clicks = 0

    @property
    def coords(self) -> str:
        """The inner backend's coordinate frame: ``window`` (in-process input: the click map's window points) or
        ``screen`` (global points: the navigator adds the window origin)."""
        return getattr(self.inner, "coords", "screen")

    def aim(self, pid: int) -> bool:
        fn = getattr(self.inner, "aim", None)
        return bool(fn(pid)) if callable(fn) else False

    def wait_ready(self, timeout_s: float, *, alive: Callable[[], bool] | None = None) -> tuple[bool, str] | None:
        """The inner backend's readiness check (None: it has none)."""
        fn = getattr(self.inner, "wait_ready", None)
        return fn(timeout_s, alive=alive) if callable(fn) else None

    def _send(self, what: str, fn: Callable[..., Any], *args: Any) -> None:
        """One inner event. An in-process input failure (``inproc.InputError``: refused, timed out, not ready) is a
        logged ``input_refused`` row and ends the session: dormant -> :class:`Disarmed`, else :class:`HumanNeeded`."""
        try:
            fn(*args)
        except RuntimeError as e:
            if not getattr(e, "btv_input", False):
                raise
            if self.log is not None:
                self.log.row("input_refused", what=what, reason=str(e), result=getattr(e, "result", None))
            if getattr(e, "dormant", False):
                self.disarmed = True
                raise Disarmed(f"{what}: {e}") from e
            raise HumanNeeded(f"{what}: in-process input failed: {e}") from e

    def _pre(self, what: str, x: float | None = None, y: float | None = None) -> None:
        self.stop.check()
        if self.disarmed:
            raise Disarmed("input backend disarmed (rate cap)")
        if self.phase == "phase0":
            raise ClickRefused(f"dry run phase 0: no input event ({what})")
        if x is not None and y is not None:
            for rx, ry, rw, rh in self.deny:
                if rx <= x <= rx + rw and ry <= y <= ry + rh:
                    raise ClickRefused(f"{what} at ({x:.1f}, {y:.1f}) inside a denylisted region "
                                       f"({rx:.0f}, {ry:.0f}, {rw:.0f}, {rh:.0f})")

    def _pace(self) -> None:
        gap = self.min_gap_s + (self.rng.uniform(0.0, self.jitter_s) if self.jitter_s > 0 else 0.0)
        wait = self._last + gap - self._clock()
        if wait > 0:
            self._sleep(wait)
        self.stop.check()

    def click(self, x: float, y: float, button: str = "left") -> None:
        self._pre("click", x, y)
        if self.clicks >= self.max_clicks:
            self.disarmed = True
            if self.log is not None:
                self.log.row("disarmed", reason=f"more than {self.max_clicks} clicks in one match")
            raise Disarmed(f"more than {self.max_clicks} clicks in one match: disarmed")
        self._pace()
        self.clicks += 1
        self._last = self._clock()
        self._send("click", self.inner.click, x, y, button)

    def move(self, x: float, y: float) -> None:
        self._pre("move")
        self._send("move", self.inner.move, x, y)

    def down(self, x: float, y: float) -> None:
        self._pre("down", x, y)
        self._send("down", self.inner.down, x, y)

    def up(self, x: float, y: float) -> None:
        self._pre("up")
        self._send("up", self.inner.up, x, y)

    def key(self, name: str) -> None:
        self._pre(f"key {name}")
        if not _KEY_OK.match(str(name).lower()):
            raise ClickRefused(f"key {name!r} is not a search-field key")
        self._send(f"key {name}", self.inner.key, name)

    def sleep(self, seconds: float) -> None:
        self.stop.check()
        self.inner.sleep(seconds)


class GuardedNavigator:
    """What the session and the picker get instead of the navigator: every call checks the stop file, every click the
    :class:`ClickPolicy` by name (refused before the navigator is called), every key the search-field key set; rows go
    to the session log. ``on_state`` sees every detection (discovery of new states, ``--discover``)."""

    def __init__(self, nav: Any, policy: ClickPolicy, stop: StopSwitch, log: SessionLog, *,
                 max_clicks: int = 60, on_state: Callable[[str], None] | None = None) -> None:
        self.nav = nav
        self.policy = policy
        self.stop = stop
        self.log = log
        self.max_clicks = max_clicks
        self.on_state = on_state
        self.clicks = 0
        self.last_state: str | None = None

    def reset_match(self) -> None:
        self.clicks = 0

    def detect(self) -> str:
        self.stop.check()
        try:
            s = str(self.nav.detect())
        except RuntimeError as e:
            if window_gone(e) and not isinstance(e, WindowGone):
                raise WindowGone(str(e)) from e
            raise
        if s != self.last_state:
            self.log.row("state", state=s, previous=self.last_state)
            self.last_state = s
            if self.on_state is not None:
                self.on_state(s)
        return s

    def click(self, state: str, button: str) -> bool:
        self.stop.check()
        why = self.policy.refusal(state, button)
        if why is not None:
            self.log.row("refused", state=state, button=button, reason=why)
            raise ClickRefused(why)
        if button != "scroll_down":
            if self.clicks >= self.max_clicks:
                self.log.row("disarmed", reason=f"more than {self.max_clicks} clicks in one match")
                raise Disarmed(f"more than {self.max_clicks} clicks in one match: disarmed")
            self.clicks += 1
        try:
            ok = bool(self.nav.click(state, button))
        except RuntimeError as e:
            if window_gone(e) and not isinstance(e, WindowGone):
                raise WindowGone(str(e)) from e
            raise
        self.log.row("click", state=state, button=button, ok=ok)
        return ok

    def back(self) -> None:
        self.stop.check()
        if self.policy.phase == "phase0":
            raise ClickRefused("dry run phase 0: no key")
        self.log.row("back")
        self.nav.back()

    def screenshot(self, tag: str) -> str | None:
        self.stop.check()
        p = self.nav.screenshot(tag)
        self.log.row("screenshot", tag=tag, path=p)
        return p

    def can_type(self, text: str) -> bool:
        """True when the search field can take ``text``: the navigator's own ``can_type`` (its key map) when it has
        one, else ASCII letters, digits, space, ``-`` and ``.`` (``_`` needs shift, non-ASCII has no key code)."""
        fn = getattr(self.nav, "can_type", None)
        if callable(fn):
            return bool(fn(text))
        return all((c.isascii() and c.isalnum()) or c in " -." for c in str(text))

    def type_text(self, text: str) -> None:
        self.stop.check()
        if self.policy.phase == "phase0":
            raise ClickRefused("dry run phase 0: no typing")
        bad = [c for c in str(text) if not ((c.isascii() and c.isalnum()) or c in " -.")]
        if bad:
            raise ClickRefused(f"text {text!r}: characters outside the search-field set {bad}")
        self.log.row("type", text=text)
        self.nav.type_text(text)

    def key(self, name: str) -> None:
        self.stop.check()
        if self.policy.phase == "phase0" or not _KEY_OK.match(str(name).lower()):
            raise ClickRefused(f"key {name!r} refused")
        self.log.row("key", name=name)
        self.nav.key(name)

    def aim(self, pid: int) -> bool:
        """Capture only the launched game's windows (the navigator's ``aim``); False when the navigator has none."""
        fn = getattr(self.nav, "aim", None)
        return bool(fn(pid)) if callable(fn) else False

    def __getattr__(self, name: str) -> Any:
        # read-only helpers of the navigator (frames, the click map, window info) pass through; nothing that acts
        if name in ("grab", "frame", "last_frame", "window", "clickmap", "click_map", "read_rows", "frame_size"):
            return getattr(self.nav, name)
        raise AttributeError(name)


# ------------------------------------------------------------------------------------------------------------------
# watch (design 1d)
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class MatchResult:
    """One watched match. ``outcome``: ``finished`` (over flag / lives), ``rules_abort``, ``hard_cap``,
    ``disconnected``, ``unknown`` (a stall the detector could not explain), ``left`` (the client left the game
    screen first), ``crash``, ``no_recording`` (the ring never started)."""

    outcome: str
    trace: str | None = None
    index: int | None = None
    ticks: int = 0
    first_tick: int | None = None
    last_tick: int | None = None
    tick_gaps: int = 0
    final_round: int = 0
    lives: dict[int, int] = field(default_factory=dict)
    ended_by: str | None = None
    winner: int | None = None
    mode: str | None = None
    ruleset: str | None = None
    rules: list[str] = field(default_factory=list)
    stalls: int = 0
    play_clicks: int = 0
    speeds: list[float] = field(default_factory=list)
    ff: bool = False
    channel: str = ""
    ring_ended: bool = False
    log_ended: bool = False
    complete: bool = False
    duration_s: float = 0.0
    deleted: bool = False
    useful: bool = False
    verdict: str = ""
    reason: str = ""
    posthoc: dict[str, Any] | None = None


def _attr(o: Any, *names: str, default: Any = None) -> Any:
    for n in names:
        if isinstance(o, dict) and n in o:
            return o[n]
        if hasattr(o, n):
            return getattr(o, n)
    return default


def pick_row(pick: Any) -> dict[str, Any]:
    """The picker's per-match fields (design 1c sidecar keys; ``picker.Pick.REQUIRED``) from a pick object or dict."""
    keys = ("t100_player", "rank", "board", "board_date", "opponent", "picked_via", "row_text", "replay_kind",
            "session_id")
    alias = {"t100_player": ("t100_player", "player", "name"), "picked_via": ("picked_via", "route", "via")}
    out = {k: _attr(pick, *alias.get(k, (k,))) for k in keys}
    extra = _attr(pick, "as_dict", "to_dict")
    if callable(extra):
        try:
            d = extra()
            if isinstance(d, dict):
                out = {**d, **{k: v for k, v in out.items() if v is not None}}
        except Exception:  # noqa: BLE001 - the row is informative only
            pass
    return out


def _records_of(reader: Any) -> list[tuple[int, dict[str, Any]]]:
    for path in (("records",), ("ring", "stream", "records"), ("stream", "records"), ("file", "stream", "records")):
        o = reader
        for p in path:
            o = getattr(o, p, None)
            if o is None:
                break
        if o:
            return list(o)
    return []


def default_rules_check(setup_records: list[dict[str, Any]], want: str) -> tuple[str, str | None, str | None,
                                                                                 list[str]]:
    """``(action, mode, ruleset, notes)`` from the ring's ``setup`` records through ``picker.early_rules_check``
    (group ``Arena/<want>``): ``accept``, ``abort`` (another ruleset, or the slots disagree) or ``wait`` (no setup
    record yet)."""
    from bloonsim.btv.picker import early_rules_check

    rc = early_rules_check(list(setup_records), groups=(("Arena", want),))
    return str(rc.action), rc.mode, rc.ruleset, list(rc.notes)


class FileWithFlags:
    """``--ff``: the trace file read as it grows (the ring overruns at k >= 2, design 1d step 7) with the ring kept
    for its control block (``ended``, a new match)."""

    def __init__(self, path: Path, ring: Any) -> None:
        from bloonsim.live.feed import GrowingTraceReader

        self.file = GrowingTraceReader(path)
        self.ring = ring
        self.channel = "file"

    @property
    def header(self) -> Any:
        return self.ring.header

    @property
    def ended(self) -> bool:
        return bool(self.ring.ended)

    @property
    def records(self) -> list:
        return self.file.records

    def poll(self) -> list:
        self.ring.check_match()
        return self.file.poll()

    def close(self) -> None:
        self.ring.close()


def default_feed_opener(ring_name: str) -> Callable[[Path, bool], Any]:
    """The live reader of one match: the ring (``FallbackReader``: the file on an overrun) or, under ``--ff``, the
    file with the ring's flags. Raises ``FileNotFoundError`` / ``TimeoutError`` while the ring is not recording."""

    def open_(trace_path: Path, ff: bool) -> Any:
        from bloonsim.live.feed import FallbackReader
        from bloonsim.live.ring import RingReader

        rr = RingReader(ring_name).open(0.0)
        return FileWithFlags(trace_path, rr) if ff else FallbackReader(rr, trace_path)

    return open_


# ------------------------------------------------------------------------------------------------------------------
# the session
# ------------------------------------------------------------------------------------------------------------------
class Session:
    """``run`` (design 1e). Construct with a config and components; :meth:`run` returns the summary dict (its
    ``exit`` is the CLI's exit code)."""

    def __init__(self, cfg: SessionConfig, comps: Components, *, log: SessionLog | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.cfg = cfg
        self.c = comps
        self.log = log or SessionLog(cfg.log_path)
        self.stop = StopSwitch(cfg.stop_path())
        self._sleep_fn = sleep
        self.clock = clock
        self.session_id = time.strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        self.tail = RecorderLogTail(Path(cfg.traces) / "recorder.log")
        self.proc: GameProc | None = None
        self.nav: GuardedNavigator | None = None
        self.backend: GuardedBackend | None = None
        self.created: set[str] = set()
        self.results: list[MatchResult] = []
        self.counts = {"matches": 0, "useful": 0, "rejected": {}, "crashes": 0, "stalls": 0, "relaunches": 0}
        self.events: list[dict[str, Any]] = []
        self.seen_states: set[str] = set()
        self.end_reason = ""
        self.exit = EXIT_OK
        self._unloaded = False
        self.window_closed = False
        if isinstance(comps.picker, PickerAdapter):
            comps.picker.session_id = self.session_id

    # ---- small helpers ----
    def sleep(self, s: float) -> None:
        self.stop.check()
        if s > 0:
            self._sleep_fn(s)
        self.stop.check()

    def _events(self) -> list[dict[str, Any]]:
        new = self.tail.poll()
        for ev in new:
            self.log.row("recorder", event=ev["kind"], **{k: v for k, v in ev.items() if k != "kind"})
            if ev["kind"] == "unloaded":
                self._unloaded = True
        self.events.extend(new)
        return new

    def _guard_event(self, ev: dict[str, Any]) -> None:
        """The competitive-match guard on the recorder's own lines (design 1d step 1)."""
        if ev["kind"] == "match_detected" and (ev.get("local_slot", -1) != -1 or not ev.get("spectating", 0)):
            raise SafetyAbort(f"match {ev.get('index')} detected with local_slot={ev.get('local_slot')} "
                              f"spectating={ev.get('spectating')}: we would be a player")
        if ev["kind"] == "dormant":
            raise SafetyAbort("recorder went DORMANT (a live online match in which we are a player)")

    # ---- launch / relaunch ----
    def _launch(self) -> None:
        self.tail.mark()
        self._unloaded = False
        self.log.row("launch", recorder=True, features=features_for(True))
        self.proc = self.c.launcher(recorder=True)
        self.log.row("launched", pid=getattr(self.proc, "pid", None))
        self._aim_game()
        deadline = self.clock() + self.cfg.recorder_wait_s
        seen: set[str] = set()
        while self.clock() < deadline:
            for ev in self._events():
                seen.add(ev["kind"])
            if {"loaded", "armed"} <= seen:
                break
            if not self.proc.alive():
                break
            self.sleep(0.2)
        if not {"loaded", "armed"} <= seen:
            self._quit_game()
            raise Refused("recorder missing (Steam relaunch?): no 'recorder loaded' + 'hooks armed' within "
                          f"{self.cfg.recorder_wait_s:.0f} s of launch")
        if self.backend is not None:  # before the first command of this launch (design 1g)
            wait_input_ready(self.backend, self.proc, self.log, self.cfg.input_wait_s)

    def _aim_game(self) -> None:
        """Capture and input only from / into the launched game (its pid), after every launch."""
        if self.proc is None:
            return
        if self.backend is not None:
            aim_capture(self.backend, self.proc, self.log, what="input")
        if self.nav is not None:
            aim_capture(self.nav, self.proc, self.log)

    def _quit_game(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.alive():
                self.log.row("quit", pid=getattr(self.proc, "pid", None))
                self.proc.quit(grace_s=self.cfg.quit_grace_s)
        finally:
            deadline = time.monotonic() + self.cfg.unloaded_wait_s
            while not self._unloaded and time.monotonic() < deadline:
                self._events()
                if self._unloaded:
                    break
                self._sleep_fn(0.1)
            self.log.row("game_closed", unloaded=self._unloaded)

    # ---- navigation ----
    def _on_state(self, state: str) -> None:
        if state in self.seen_states:
            return
        self.seen_states.add(state)
        if self.cfg.discover and self.nav is not None:
            shot = self.nav.screenshot(f"discover_{state}")
            learned = None
            if self.c.discoverer is not None and state not in (UNKNOWN, LOADING):
                try:
                    learned = self.c.discoverer(state, shot, None)
                except Exception as e:  # noqa: BLE001 - discovery is best effort, logged
                    learned = f"error: {e}"
            self.log.row("discover", state=state, screenshot=shot, learned=learned)

    def go_home(self, *, max_steps: int = 8) -> bool:
        """Walk back to ``MAIN_MENU`` (``HOME_ROUTE``); ``UNKNOWN``: screenshot, escape once, re-detect; still
        unknown -> False (the caller quits the game). ``LOGIN`` -> :class:`HumanNeeded`."""
        assert self.nav is not None
        prev = None
        unknown_tries = 0
        for _ in range(max_steps):
            s = self.nav.detect()
            if s == MAIN_MENU:
                return True
            if s == LOGIN:
                self.nav.screenshot("login")
                raise HumanNeeded("sign-in screen: only the user can enter credentials")
            if s == LOADING:
                self.sleep(self.cfg.detect_every_s)
                continue
            if s == UNKNOWN:
                shot = self.nav.screenshot("unknown")
                self.log.row("unknown", screenshot=shot, where="go_home")
                if unknown_tries >= 1:
                    return False
                unknown_tries += 1
                self.nav.back()
                self.sleep(self.cfg.detect_every_s)
                continue
            button = "yes" if (s == POPUP and prev == SPECTATING) else home_button(self.nav, s)
            if button is None:
                return False
            self.nav.click(s, button)
            prev = s
            self.sleep(0.3)
        return self.nav.detect() == MAIN_MENU

    def _wait_menu(self) -> None:
        """After a launch: wait for the main menu (title screen, login, popups and the news panel settle). The
        window may not exist yet right after the launch: "not on screen" is waited through until ``menu_wait_s``."""
        assert self.nav is not None
        deadline = self.clock() + self.cfg.menu_wait_s
        while True:
            try:
                s = self.nav.detect()
            except WindowGone as e:
                if self.clock() > deadline:
                    raise HumanNeeded(f"no game window within {self.cfg.menu_wait_s:.0f} s of the launch ({e})")
                self.sleep(self.cfg.detect_every_s)
                continue
            if s == MAIN_MENU:
                return
            if s == LOGIN:
                self.nav.screenshot("login")
                raise HumanNeeded("sign-in screen: only the user can enter credentials")
            if s in (POPUP, NEWS):
                self.go_home()
                continue
            if self.clock() > deadline:
                shot = self.nav.screenshot("no_menu")
                self.log.row("unknown", screenshot=shot, where="wait_menu", state=s)
                raise HumanNeeded(f"no main menu after {self.cfg.menu_wait_s:.0f} s (state {s})")
            self.sleep(self.cfg.detect_every_s)

    def _leave_spectating(self) -> None:
        """``SPECTATING.home`` -> confirm (``POPUP.yes``) -> the main menu."""
        assert self.nav is not None
        s = self.nav.detect()
        if s == SPECTATING:
            self.nav.click(SPECTATING, "home")
            self.sleep(0.3)
            if self.nav.detect() == POPUP:
                self.nav.click(POPUP, "yes")
        elif s == END_GAME:
            self.nav.click(END_GAME, "home")
        elif s != MAIN_MENU:
            self.go_home()

    # ---- the watch loop ----
    def watch(self, pick: Any, *, ff: bool) -> MatchResult:
        cfg = self.cfg
        assert self.nav is not None and self.proc is not None and self.c.feed_opener is not None
        t0 = self.clock()
        period = 1.0 / max(0.1, cfg.poll_hz)
        res = MatchResult("no_recording", ff=ff)
        # 1. the recording line, the ring header, spectating only
        reader = None
        deadline = t0 + cfg.ring_wait_s
        while reader is None:
            self.stop.check()
            if not self.proc.alive():
                res.outcome, res.reason = "crash", "game process died before the recording started"
                return res
            for ev in self._events():
                self._guard_event(ev)
                if ev["kind"] == "recording":
                    res.trace, res.index = ev["path"], ev.get("index")
                    self.created.add(str(ev["path"]))
                    self._write_sidecar(Path(ev["path"]), pick)
            if res.trace is not None:
                try:
                    reader = self.c.feed_opener(Path(res.trace), ff)
                except (FileNotFoundError, TimeoutError):
                    reader = None
                idx = ((getattr(reader, "header", None) or {}).get("match") or {}).get("index") if reader else None
                if reader is not None and res.index is not None and idx is not None and int(idx) != int(res.index):
                    close = getattr(reader, "close", None)  # the ring still holds another match: not ours yet
                    if callable(close):
                        close()
                    reader = None
            if reader is None:
                if self.clock() > deadline:
                    shot = self.nav.screenshot("no_recording")
                    res.reason = f"no recording within {cfg.ring_wait_s:.0f} s of the pick"
                    self.log.row("no_recording", screenshot=shot, trace=res.trace)
                    return res
                self.sleep(period)
        header = getattr(reader, "header", None) or {}
        m = header.get("match") or {}
        if not m.get("spectating", False) or int(m.get("local_slot", -1)) != -1:
            raise SafetyAbort(f"ring header says spectating={m.get('spectating')} local_slot={m.get('local_slot')}")
        res.channel = str(getattr(reader, "channel", ""))
        self.log.row("recording", trace=res.trace, index=res.index, channel=res.channel, ff=ff)
        if ff:
            self._fast_forward(pick)
        # 2. poll
        t_open = self.clock()
        last_new = t_open
        lives: dict[int, int] = {}
        rounds: dict[int, int] = {}
        over_seen = False
        rules_done = False
        played_for_stall = False
        speeds: set[float] = set()
        try:
            while True:
                self.stop.check()
                now = self.clock()
                if not self.proc.alive():
                    res.outcome, res.reason = "crash", "game process died while watching"
                    break
                for ev in self._events():
                    self._guard_event(ev)
                    if ev["kind"] == "ended":
                        res.log_ended = True
                try:
                    snaps = reader.poll()
                except Exception as e:  # noqa: BLE001 - a new match on the ring, a torn header: the match is over
                    from bloonsim.live.ring import RingGap

                    if isinstance(e, RingGap) and e.kind == "match":
                        res.outcome, res.reason = "left", "the ring started another match"
                        break
                    raise
                if snaps:
                    last_new = now
                    played_for_stall = False
                for s in snaps:
                    if res.last_tick is not None and s.tick > res.last_tick + 1:
                        res.tick_gaps += s.tick - res.last_tick - 1
                    if res.first_tick is None:
                        res.first_tick = s.tick
                    res.last_tick = s.tick
                    res.ticks += 1
                    for slot, fr in s.frames.items():
                        f = fr.frame or {}
                        p = fr.player or {}
                        r = fr.round or {}
                        if "lives" in p:
                            lives[slot] = int(p["lives"])
                        if "round" in r:
                            rounds[slot] = max(rounds.get(slot, 0), int(r["round"]))
                        if f.get("speed"):
                            speeds.add(round(float(f["speed"]), 3))
                        if f.get("over1") or f.get("over2"):
                            over_seen = True
                            res.ended_by = res.ended_by or "over"
                        if "lives" in p and int(p["lives"]) <= 0:
                            over_seen = True
                            res.ended_by = "lives"
                # rules (within the first rules_abort_s of SPECTATING)
                if not rules_done:
                    setups = [d for t, d in _records_of(reader) if t == _R_SETUP]
                    action, mode, ruleset, notes = (self.c.rules_check or default_rules_check)(setups, cfg.rules)
                    if action != "wait" or now - t_open > cfg.rules_abort_s:
                        rules_done = True
                        res.mode, res.ruleset = mode, ruleset
                        res.rules = list((setups[0] if setups else {}).get("rules") or [])
                        self.log.row("setup", trace=res.trace, action=action, mode=mode, ruleset=ruleset,
                                     rules=res.rules, notes=notes)
                        if action == "abort":
                            res.outcome = "rules_abort"
                            res.reason = f"{mode}/{ruleset} is not Arena/{cfg.rules}"
                            self._leave_spectating()
                            break
                if over_seen:
                    res.outcome, res.reason = "finished", f"match over ({res.ended_by})"
                    self._end_screen(reader)
                    break
                if getattr(reader, "ended", False):
                    res.outcome, res.reason = "left", "the client left the game screen before the game-over flags"
                    break
                if now - t0 > cfg.max_match_s:
                    res.outcome, res.reason = "hard_cap", f"longer than {cfg.max_match_s:.0f} s: trace kept"
                    self.log.row("hard_cap", trace=res.trace)
                    self._leave_spectating()
                    break
                if now - last_new > cfg.stall_s:
                    res.stalls += 1
                    self.counts["stalls"] += 1
                    state = self.nav.detect()
                    self.log.row("stall", trace=res.trace, state=state, quiet_s=round(now - last_new, 2))
                    if state == SPECTATING and not played_for_stall:
                        self.nav.click(SPECTATING, "play")  # paused replay: play once
                        res.play_clicks += 1
                        played_for_stall = True
                        last_new = now
                    elif state == DISCONNECT:
                        self.nav.click(DISCONNECT, "ok")
                        res.outcome, res.reason = "disconnected", "disconnect screen during the match"
                        self.go_home()
                        break
                    else:
                        shot = self.nav.screenshot("stall_unknown")
                        self.log.row("unknown", screenshot=shot, where="stall", state=state)
                        res.outcome, res.reason = "unknown", f"stalled {cfg.stall_s:.0f} s in state {state}"
                        break
                self.sleep(period)
            # 3. completion: the ring's ended flag / the log line, then the file quiet for complete_quiet_s
            if res.outcome != "crash":
                self._await_complete(reader, res)
        finally:
            close = getattr(reader, "close", None)
            if callable(close):
                close()
        res.lives = dict(sorted(lives.items()))
        res.final_round = max(rounds.values()) if rounds else 0
        if res.ended_by == "lives" and lives:
            alive = [s for s, v in lives.items() if v > 0]
            res.winner = alive[0] if len(alive) == 1 else None
        elif res.ended_by == "over" and len(lives) == 2:
            a, b = lives.get(0, 0), lives.get(1, 0)
            res.winner = 0 if a > b else 1 if b > a else None
        res.speeds = sorted(speeds)
        res.duration_s = round(self.clock() - t0, 3)
        if res.outcome == "rules_abort":
            self._delete_partial(res)
        res.useful, res.verdict = self._verdict(res)
        res.posthoc = self._posthoc(res)
        if res.useful and res.posthoc and "useful" in res.posthoc and not res.posthoc["useful"]:
            res.useful = False  # the post-hoc trace check (the dataset's own rule) has the last word
            res.verdict = "post-hoc: " + "; ".join(map(str, res.posthoc.get("reasons") or ["rejected"]))
        return res

    def _fast_forward(self, pick: Any) -> None:
        assert self.nav is not None
        if str(_attr(pick, "replay_kind", default="") or "") == "live":
            self.log.row("ff_skipped", reason="a live spectate runs in real time")
            return
        deadline = self.clock() + self.cfg.ring_wait_s
        while self.nav.detect() != SPECTATING:
            if self.clock() > deadline:
                self.log.row("ff_skipped", reason="no SPECTATING screen")
                return
            self.sleep(self.cfg.detect_every_s)
        self.nav.click(SPECTATING, "fast_forward")

    def _end_screen(self, reader: Any) -> None:
        """Match over: wait for ``END_GAME`` (or ``end_screen_wait_s``), then home."""
        assert self.nav is not None
        deadline = self.clock() + self.cfg.end_screen_wait_s
        while True:
            try:
                reader.poll()  # keep draining (the ring is finite)
            except Exception:  # noqa: BLE001
                pass
            s = self.nav.detect()
            if s == END_GAME:
                self.nav.click(END_GAME, "home")
                return
            if s == MAIN_MENU:
                return
            if s == NEWS:  # the client went home by itself and opened the news panel
                self.nav.click(NEWS, "back")
                return
            if self.clock() > deadline:
                self.log.row("no_end_screen", state=s)
                self._leave_spectating()
                return
            self.sleep(self.cfg.detect_every_s)

    def _await_complete(self, reader: Any, res: MatchResult) -> None:
        deadline = self.clock() + self.cfg.ended_wait_s
        while self.clock() < deadline:
            for ev in self._events():
                if ev["kind"] == "ended":
                    res.log_ended = True
            try:
                reader.poll()
            except Exception:  # noqa: BLE001 - a new match header after the end is fine here
                pass
            res.ring_ended = res.ring_ended or bool(getattr(reader, "ended", False))
            if res.ring_ended or res.log_ended or not self.proc.alive():
                break
            self._sleep_fn(0.1)
        if res.trace is None:
            return
        p = Path(res.trace)
        size, quiet_since = -1, self.clock()
        deadline = self.clock() + max(self.cfg.ended_wait_s, 3 * self.cfg.complete_quiet_s)
        while self.clock() < deadline:
            cur = p.stat().st_size if p.exists() else -1
            if cur != size:
                size, quiet_since = cur, self.clock()
            elif self.clock() - quiet_since >= self.cfg.complete_quiet_s:
                res.complete = cur >= 0
                break
            self._sleep_fn(min(0.2, self.cfg.complete_quiet_s / 3 or 0.05))
        self.log.row("trace_complete", trace=res.trace, complete=res.complete, bytes=size,
                     ring_ended=res.ring_ended, log_ended=res.log_ended)

    def _delete_partial(self, res: MatchResult) -> None:
        """An aborted match's partial trace and sidecar: only files this session created (by the recording line)."""
        if res.trace is None or res.trace not in self.created:
            return
        for q in (Path(res.trace), _sidecar_path(Path(res.trace))):
            if q.exists():
                q.unlink()
                res.deleted = True
        self.log.row("deleted", trace=res.trace)

    def _verdict(self, res: MatchResult) -> tuple[bool, str]:
        """The session's own acceptance from what it watched (design 1c "Acceptance"); the post-hoc check of the
        picker / the dataset is recorded next to it."""
        if res.outcome != "finished":
            return False, res.outcome
        if res.ended_by not in ("lives", "over"):
            return False, "no game-over seen"
        if res.ruleset is not None and res.ruleset != self.cfg.rules:
            return False, f"ruleset {res.ruleset}"
        if res.final_round < self.cfg.min_round:
            return False, f"final round {res.final_round} < {self.cfg.min_round}"
        return True, "useful"

    def _posthoc(self, res: MatchResult) -> dict[str, Any] | None:
        """``picker.accept_trace`` on the finished trace (Arena/<rules>, ended by lives with a winner, round >=
        ``min_round``): ``{"useful", "reasons", "group", "ended", "final_round", "winner"}``; an error is recorded,
        not raised. Components may override it with ``picker.accept(trace, min_round=, rules=)``."""
        if res.trace is None or res.deleted or res.outcome != "finished" or not Path(res.trace).exists():
            return None
        try:
            acc = getattr(self.c.picker, "accept", None)
            if callable(acc):
                got = acc(Path(res.trace), min_round=self.cfg.min_round, rules=self.cfg.rules)
            else:
                from bloonsim.btv.picker import accept_trace

                got = accept_trace(Path(res.trace), min_round=self.cfg.min_round, groups=(("Arena", self.cfg.rules),))
        except Exception as e:  # noqa: BLE001 - informative only
            return {"error": f"{type(e).__name__}: {e}"}
        v = got[0] if isinstance(got, tuple) else got
        if isinstance(v, bool):
            return {"useful": v, "reasons": list(got[1:2]) if isinstance(got, tuple) else []}
        return {"useful": bool(_attr(v, "useful", default=False)), "reasons": list(_attr(v, "reasons", default=[])),
                "group": _attr(v, "group"), "ended": _attr(v, "ended"), "final_round": _attr(v, "final_round"),
                "winner": _attr(v, "winner")}

    def _write_sidecar(self, trace: Path, pick: Any) -> None:
        """At the ``recording`` line: ``picker.write_sidecar`` for a ``picker.Pick`` (``<trace stem>.meta.json``),
        else the session's own writer (same path and fields)."""
        w = getattr(self.c.picker, "write_sidecar", None)
        if callable(w):
            out = w(trace, pick, self.session_id)
        elif hasattr(pick, "to_dict") and hasattr(pick, "REQUIRED"):
            from bloonsim.btv import picker as PK

            if not getattr(pick, "session_id", ""):
                pick.session_id = self.session_id
            out = PK.write_sidecar(trace, pick, {"session_id": self.session_id})
        else:
            out = write_sidecar(trace, pick, self.session_id)
        self.log.row("sidecar", trace=str(trace), path=str(out) if out else None)

    # ---- the loop ----
    def _done(self, t_start: float, attempts: int) -> str | None:
        cfg = self.cfg
        if cfg.matches is not None and self.counts["useful"] >= cfg.matches:
            return f"{cfg.matches} useful matches"
        if cfg.hours is not None and self.clock() - t_start >= cfg.hours * 3600.0:
            return f"{cfg.hours:g} h elapsed"
        cap = cfg.max_attempts if cfg.max_attempts is not None else (
            3 * cfg.matches + 5 if cfg.matches is not None else None)
        if cap is not None and attempts >= cap:
            return f"{attempts} attempts (cap {cap})"
        return None

    def _refuse_start(self) -> None:
        cfg = self.cfg
        if self.stop.path.exists():
            raise Refused(f"stop file {self.stop.path} exists: remove it to start")
        if cfg.matches is None and cfg.hours is None:
            raise Refused("run needs --matches N and/or --hours H")
        if not cfg.armed:
            raise Refused("run records matches: --armed is required (the dry runs are `dryrun --phase 0|1`)")
        gate = check_armed_gate(cfg.click_map)
        self.log.row("gate", gate=gate.kind, ok=gate.ok, reason=gate.reason, approved_by=gate.approved_by)
        if not gate.ok:
            raise Refused(f"refusing --armed: {gate.reason}")
        problems = self.c.preconditions(True)
        for p in problems:
            self.log.row("precondition", problem=p)
        if problems:
            raise Refused("preconditions: " + "; ".join(problems))
        if self.c.navigator_factory is None or self.c.picker is None or self.c.feed_opener is None:
            raise Refused("components missing (navigator / picker / feed)")
        self._gate = gate

    def _make_nav(self) -> None:
        cfg = self.cfg
        factory = self.c.backend_factory or armed_backend
        inner = factory(self._gate)
        self.backend = GuardedBackend(inner, self.stop, phase="armed", deny_rects=load_deny_rects(cfg.click_map),
                                      min_gap_s=cfg.min_click_gap_s, jitter_s=cfg.click_jitter_s,
                                      max_clicks=cfg.max_clicks_per_match, log=self.log, sleep=self._sleep_fn)
        assert self.c.navigator_factory is not None
        raw = self.c.navigator_factory(self.backend, self.log)
        self.nav = GuardedNavigator(raw, ClickPolicy("armed"), self.stop, self.log,
                                    max_clicks=cfg.max_clicks_per_match, on_state=self._on_state)
        self._aim_game()  # a launch before the navigator existed (``run`` builds it first; then _launch aims)

    def run(self) -> dict[str, Any]:
        cfg = self.cfg
        t_start = self.clock()
        self.log.row("session_start", session_id=self.session_id, config={k: str(v) for k, v in asdict(cfg).items()})
        old_int = _install_sigint(self.stop)
        try:
            self._refuse_start()
            self._make_nav()
            self._launch()
            self._wait_menu()
            entries = list(self.c.picker.refresh_board(self.nav, cfg.board) or [])
            self.log.row("board", board=cfg.board, entries=len(entries))
            if not entries:
                self.end_reason = "leaderboard unreadable: nothing recorded (no fallback to popularity / badges)"
                return self._finish()
            attempts = 0
            consecutive_crashes = 0
            while True:
                why = self._done(t_start, attempts)
                if why is not None:
                    self.end_reason = why
                    break
                self.stop.check()
                if self.nav.detect() != MAIN_MENU and not self.go_home():
                    self._relaunch("unknown screen: quit and relaunch")
                    consecutive_crashes += 1
                    if consecutive_crashes >= cfg.max_crashes:
                        self.end_reason = f"{consecutive_crashes} relaunches in a row"
                        break
                    continue
                self.nav.reset_match()
                if self.backend is not None:
                    self.backend.reset_match()
                pick = self.c.picker.pick(self.nav, cfg.route)
                attempts += 1
                if pick is None:
                    self.end_reason = "no T100 match available"
                    break
                self.log.row("pick", **pick_row(pick))
                ff = cfg.ff or (cfg.ff_trial and self.counts["matches"] >= 1)
                try:
                    res = self.watch(pick, ff=ff)
                except RuntimeError as e:
                    if not window_gone(e):
                        raise
                    # like the game dying while watching: the match is a crash; the session then ends (below)
                    self._record(pick, MatchResult("crash", reason=WINDOW_CLOSED))
                    self.counts["crashes"] += 1
                    raise WindowGone(str(e)) from e
                self._record(pick, res)
                if res.outcome == "crash":
                    self.counts["crashes"] += 1
                    consecutive_crashes += 1
                    if consecutive_crashes >= cfg.max_crashes:
                        self.end_reason = f"{consecutive_crashes} crashes in a row"
                        break
                    self._relaunch("crash")
                    continue
                consecutive_crashes = 0
                if res.outcome in ("finished", "hard_cap", "left", "disconnected", "rules_abort", "no_recording"):
                    if self.nav.detect() != MAIN_MENU and not self.go_home():
                        self._relaunch("unknown screen after the match")
                elif res.outcome == "unknown":
                    if not self.go_home():
                        self._relaunch("unknown screen after a stall")
        except StopRequested as e:
            self.end_reason = f"stopped: {e}"
            self.log.row("stop", reason=str(e))
        except Refused as e:
            self.end_reason = f"refused: {e}"
            self.exit = EXIT_REFUSED
            self.log.row("refused_start", reason=str(e))
        except SafetyAbort as e:
            self.end_reason = f"safety abort: {e}"
            self.exit = EXIT_SAFETY
            self.log.row("safety_abort", reason=str(e))
        except (ClickRefused, Disarmed) as e:
            self.end_reason = f"disarmed: {e}"
            self.exit = EXIT_SAFETY
            self.log.row("disarmed_end", reason=str(e))
        except HumanNeeded as e:
            self.end_reason = f"human needed: {e}"
            self.exit = EXIT_HUMAN
            self.log.row("human_needed", reason=str(e))
        except RuntimeError as e:  # last: every handled RuntimeError subclass above matched first
            if not window_gone(e):
                raise
            self._window_gone(e)
        finally:
            _restore_sigint(old_int)
        return self._finish()

    def _window_gone(self, e: BaseException) -> None:
        """The game window disappeared (``QuartzCapture``: not on screen): no further grab, click or go-home; the
        game is quit if it still runs (:meth:`_finish`) and the session ends for the user (exit 4)."""
        self.window_closed = True
        self.end_reason = WINDOW_CLOSED
        self.exit = EXIT_HUMAN
        self.log.row("window_gone", reason=str(e))

    def _relaunch(self, why: str) -> None:
        self.log.row("crash" if why == "crash" else "relaunch_needed", reason=why)
        self._quit_game()
        self.sleep(self.cfg.crash_wait_s)
        self.counts["relaunches"] += 1
        self._launch()
        self.log.row("relaunch", pid=getattr(self.proc, "pid", None))
        self._wait_menu()

    def _record(self, pick: Any, res: MatchResult) -> None:
        self.results.append(res)
        self.counts["matches"] += 1
        if res.useful:
            self.counts["useful"] += 1
        else:
            rej = self.counts["rejected"]
            key = res.outcome if res.outcome != "finished" else (res.verdict or "rejected")
            rej[key] = rej.get(key, 0) + 1
        row = {**pick_row(pick), "session_id": self.session_id}
        self.log.row("match", **row, trace=res.trace, result=asdict(res))
        if res.outcome == "no_recording":  # the row opened but never recorded: the picker may retry it later
            failed = getattr(self.c.picker, "spectate_failed", None)
            if callable(failed):
                failed(pick, res.reason or "no recording")
        mark = getattr(self.c.picker, "mark_recorded", None)
        if callable(mark):
            mark(pick, res.outcome)

    def _finish(self) -> dict[str, Any]:
        stopping = self.stop.requested()
        if self.proc is not None and self.proc.alive():
            if not stopping and self.nav is not None and self.exit not in (EXIT_SAFETY,) and not self.window_closed:
                try:
                    self.go_home()
                except Exception as e:  # noqa: BLE001 - quitting anyway
                    self.log.row("go_home_failed", reason=str(e))
            if not stopping or self.cfg.quit_on_stop:
                self._quit_game()
        ds = {}
        if self.exit != EXIT_REFUSED:
            ds = self._dataset()
        traces = [r.trace for r in self.results if r.trace and not r.deleted]
        size = sum(Path(t).stat().st_size for t in traces if Path(t).exists())
        summary = {"session_id": self.session_id, "end": self.end_reason, "exit": self.exit, **self.counts,
                   "traces": traces, "bytes": size, "dataset": ds,
                   # SIGTERM may skip the dylib destructor: a missing `recorder unloaded` line is a finding, not a failure
                   "recorder_unloaded": self._unloaded if self.proc is not None else None,
                   "unknown_screenshots": [r.get("screenshot") for r in self.log.kinds("unknown")]}
        self.log.row("summary", **summary)
        if self.log.path is not None:
            p = self.log.path.with_suffix(".summary.json")
            p.write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
        return summary

    def _dataset(self) -> dict[str, Any]:
        run = self.c.dataset or run_build_dataset
        out: dict[str, Any] = {}
        for name, argv in (("build", []), ("check", ["--check"])):
            try:
                rc = run(argv)
            except Exception as e:  # noqa: BLE001 - reported, the session is over anyway
                rc = f"error: {e}"
            out[name] = rc
            self.log.row("dataset", step=name, argv=argv, rc=rc)
        return out


_R_SETUP = 4  # bloonsim.trace.format.R_SETUP (checked in the tests)


def _sidecar_path(trace: Path) -> Path:
    """``<dir>/<trace stem>.meta.json`` (the same rule as ``picker.sidecar_path``)."""
    p = Path(trace)
    return p.with_name(p.stem + ".meta.json")


def write_sidecar(trace: Path, pick: Any, session_id: str) -> Path:
    """Fallback ``<trace>.meta.json`` (design 1c attribution) when the picker has no ``write_sidecar``."""
    p = _sidecar_path(Path(trace))
    d = {**pick_row(pick), "session_id": session_id, "trace": str(trace)}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1, default=str), encoding="utf-8")
    return p


def _install_sigint(stop: StopSwitch) -> Any:
    try:
        def handler(_sig: int, _frm: Any) -> None:
            stop.interrupted = True

        return signal.signal(signal.SIGINT, handler)
    except ValueError:  # not the main thread
        return None


def _restore_sigint(old: Any) -> None:
    if old is not None:
        try:
            signal.signal(signal.SIGINT, old)
        except ValueError:
            pass


def run_build_dataset(argv: list[str]) -> int:
    """``tools/build_dataset.py <argv>`` in this process (its ``main``)."""
    import importlib.util

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("_btv_build_dataset", root / "tools" / "build_dataset.py")
    if spec is None or spec.loader is None:
        raise ComponentMissing("tools/build_dataset.py not found")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return int(mod.main(list(argv)))


# ------------------------------------------------------------------------------------------------------------------
# dry runs (design 2: D1 / D2)
# ------------------------------------------------------------------------------------------------------------------
def _dry_dir(cfg: SessionConfig) -> Path:
    d = Path(cfg.dry_out) / time.strftime("%Y%m%d_%H%M%S")
    d.mkdir(parents=True, exist_ok=True)
    return d


def dryrun_phase0(cfg: SessionConfig, comps: Components, *, log: SessionLog | None = None,
                  sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic
                  ) -> dict[str, Any]:
    """D1: launch **without the recorder**, wait for the window, screenshot every ``shot_every_s`` for ``shots_s``,
    detect each frame, run the main-menu discovery (and the news panel's, ``NEWS.back``), quit. No input backend and
    no navigator are constructed: zero clicks by construction. A window closed under the run (the capture's "not on
    screen") stops the shots: a ``window_gone`` row, the discovery on the frames already captured, exit 4 with
    ``end = "game window closed"`` and the summary row."""
    out = _dry_dir(cfg)
    log = log or SessionLog(cfg.log_path or out / "dryrun0.jsonl")
    stop = StopSwitch(cfg.stop_path())
    summary: dict[str, Any] = {"phase": 0, "out": str(out), "states": [], "exit": EXIT_OK}
    if stop.path.exists():
        summary.update(exit=EXIT_REFUSED, end=f"stop file {stop.path} exists")
        log.row("refused_start", reason=summary["end"])
        return summary
    problems = comps.preconditions(False)
    if problems:
        summary.update(exit=EXIT_REFUSED, end="preconditions: " + "; ".join(problems))
        log.row("refused_start", reason=summary["end"])
        return summary
    if comps.screen is None or comps.detector is None:
        summary.update(exit=EXIT_REFUSED, end="components missing (screen / detector)")
        return summary
    proc = None
    try:
        log.row("launch", recorder=False, phase=0, features=features_for(False))
        proc = comps.launcher(recorder=False)
        aim_capture(comps.screen, proc, log)  # capture only the launched game's window (no input in phase 0)
        if not comps.screen.wait_window(cfg.menu_wait_s):
            summary.update(exit=EXIT_HUMAN, end=f"no game window within {cfg.menu_wait_s:.0f} s")
            return summary
        t_end = clock() + cfg.shots_s
        k = 0
        frames: list[tuple[str, Any, Path]] = []
        gone: str | None = None
        while True:
            stop.check()
            try:
                frame = comps.screen.grab()
            except RuntimeError as e:
                if not window_gone(e):
                    raise
                gone = str(e)  # closed under the run (dry run 0, 2026-10-26): keep what was captured
                log.row("window_gone", k=k, reason=gone)
                break
            state = str(comps.detector(frame))
            shot = out / f"shot_{k:02d}_{state}.png"
            comps.screen.save(frame, shot)
            frames.append((state, frame, shot))
            log.row("shot", k=k, state=state, path=str(shot))
            summary["states"].append(state)
            k += 1
            if clock() >= t_end:
                break
            sleep(cfg.shot_every_s)
        # the first *settled* screen: the splash and the loading frames before the menu are UNKNOWN / LOADING on
        # every start (dry run 0 of 2026-10-26: shots 0-2), so they are skipped; a run that never settles is a
        # human item too (the window stayed on the splash, or a screen the detector does not know)
        settled = [(k, s) for k, s in enumerate(summary["states"]) if s not in (UNKNOWN, LOADING)]
        if settled:
            k0, first = settled[0]
        else:
            k0, first = (0, summary["states"][0]) if summary["states"] else (0, None)
        if first in (LOGIN, POPUP, UNKNOWN) and frames:
            summary.update(exit=EXIT_HUMAN, end=f"first screen is {first}: a human item (design 6)")
            log.row("human_needed", reason=summary["end"], screenshot=str(frames[k0][2]))
        menu = [(s, f, p) for s, f, p in frames if s == MAIN_MENU]
        if comps.discoverer is not None and menu:
            learned = comps.discoverer(MAIN_MENU, str(menu[-1][2]), menu[-1][1])
            summary["discovered"] = learned
            log.row("discover", state=MAIN_MENU, screenshot=str(menu[-1][2]), learned=learned)
        elif not menu:
            summary.setdefault("end", "no MAIN_MENU frame: nothing discovered")
        # the news panel the client opens over the menu: its back button is learned here, so phase 1 and the
        # session can dismiss it (no click in phase 0)
        news = [(s, f, p) for s, f, p in frames if s == NEWS]
        if menu:  # the click map holds one frame size (dry run 0 had one news frame at another size)
            news = [x for x in news if getattr(x[1], "shape", None) == getattr(menu[-1][1], "shape", None)]
        if comps.discoverer is not None and news:
            try:
                learned = comps.discoverer(NEWS, str(news[-1][2]), news[-1][1])
            except Exception as e:  # noqa: BLE001 - best effort, the main-menu entries are what phase 1 needs
                learned = f"error: {type(e).__name__}: {e}"
            summary["discovered_news"] = learned
            log.row("discover", state=NEWS, screenshot=str(news[-1][2]), learned=learned)
        if gone is not None:
            summary.update(exit=EXIT_HUMAN, end=WINDOW_CLOSED, window_gone=gone)
    except StopRequested as e:
        summary.update(end=f"stopped: {e}")
        log.row("stop", reason=str(e))
    finally:
        if proc is not None and proc.alive():
            log.row("quit", pid=getattr(proc, "pid", None))
            proc.quit(grace_s=cfg.quit_grace_s)
    summary.setdefault("end", "done")
    log.row("summary", **summary)
    return summary


#: the D2 walk (design 2): (state the click is made in, button, the state expected after, screenshot tag). The news
#: panel the client opens over the main menu may cover any step (the first one in particular): it is dismissed with
#: ``NEWS.back`` before the step (:func:`_dismiss_news`)
PHASE1_WALK: tuple[tuple[str, str, str, str], ...] = (
    (MAIN_MENU, "leaderboards", LEADERBOARD, "leaderboard"),
    (LEADERBOARD, "tab[global]", LEADERBOARD, "tab_global"),
    (LEADERBOARD, "tab[weekly]", LEADERBOARD, "tab_weekly"),
    (LEADERBOARD, "tab[friends]", LEADERBOARD, "tab_friends"),
    (LEADERBOARD, "tab[local]", LEADERBOARD, "tab_local"),
    (LEADERBOARD, "tab[global]", LEADERBOARD, "tab_global_again"),
    (LEADERBOARD, "scroll_down", LEADERBOARD, "scrolled"),
    (LEADERBOARD, "row[0]", PLAYER_STATS, "player_stats"),
    (PLAYER_STATS, "back", LEADERBOARD, "back_to_board"),
    (LEADERBOARD, "back", MAIN_MENU, "main_menu"),
    (MAIN_MENU, "battles_tv", REPLAY_LIST, "replay_list"),
    (REPLAY_LIST, "category[popular]", REPLAY_LIST, "popular"),
    (REPLAY_LIST, "category[recent]", REPLAY_LIST, "recent"),
)


def dryrun_phase1(cfg: SessionConfig, comps: Components, *, log: SessionLog | None = None,
                  sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """D2: launch **without the recorder**; print the planned main-menu points on a ``DryRunBackend``; then (unless
    ``no_click``) the armed backend clicks the menu walk :data:`PHASE1_WALK` (leaderboard tabs, one stats screen, the
    replay list and its categories), reads the T100 board once (``picker.refresh_board``), searches the rank-1 name
    once (the next typeable name when it holds a character the search field cannot type: ``untypeable_name`` in the
    log) and clears the field, goes back and quits. Each new state is screenshot and discovered before it is
    clicked in. Never a replay row, a spectator control or a play / purchase button (:class:`ClickPolicy`)."""
    from bloonsim.screen.actuator import DryRunBackend

    out = _dry_dir(cfg)
    log = log or SessionLog(cfg.log_path or out / "dryrun1.jsonl")
    stop = StopSwitch(cfg.stop_path())
    summary: dict[str, Any] = {"phase": 1, "out": str(out), "walk": [], "exit": EXIT_OK}

    def refuse(why: str, code: int = EXIT_REFUSED) -> dict[str, Any]:
        summary.update(exit=code, end=why)
        log.row("refused_start", reason=why)
        return summary

    if stop.path.exists():
        return refuse(f"stop file {stop.path} exists")
    gate = phase1_gate(cfg.click_map)
    log.row("gate", gate=gate.kind, ok=gate.ok, reason=gate.reason)
    if not gate.ok:
        return refuse(gate.reason)
    problems = comps.preconditions(False)
    if problems:
        return refuse("preconditions: " + "; ".join(problems))
    if comps.navigator_factory is None:
        return refuse("components missing (navigator)")
    # dry first: every planned point is printed, nothing reaches the game
    dry = DryRunBackend(echo=False)
    plan = _planned_points(cfg.click_map)
    for st, b, x, y in plan:
        dry.click(x, y)
        log.row("planned", state=st, button=b, x=x, y=y)
    summary["planned"] = dry.log
    if cfg.no_click:
        summary["end"] = "no-click: planned points only"
        log.row("summary", **summary)
        return summary
    proc = None
    seen: set[str] = set()
    nav: GuardedNavigator | None = None

    def on_state(state: str) -> None:
        if state in seen or nav is None:
            return
        seen.add(state)
        shot = nav.screenshot(f"state_{state}")
        if comps.discoverer is not None and state not in (UNKNOWN, LOADING):
            learned = comps.discoverer(state, shot, None)
            log.row("discover", state=state, screenshot=shot, learned=learned)

    try:
        log.row("launch", recorder=False, phase=1, features=features_for(False))
        proc = comps.launcher(recorder=False)
        factory = comps.backend_factory or armed_backend
        backend = GuardedBackend(factory(gate), stop, phase="phase1", deny_rects=load_deny_rects(cfg.click_map),
                                 min_gap_s=cfg.min_click_gap_s, jitter_s=cfg.click_jitter_s,
                                 max_clicks=cfg.max_clicks_per_match, log=log, sleep=sleep)
        aim_capture(backend, proc, log, what="input")  # input only into the launched game's segment
        nav = GuardedNavigator(comps.navigator_factory(backend, log), ClickPolicy("phase1"), stop, log,
                               max_clicks=cfg.max_clicks_per_match, on_state=on_state)
        aim_capture(nav, proc, log)  # frames only from the launched game's windows
        wait_input_ready(backend, proc, log, cfg.input_wait_s)  # before the first command (design 1g)
        deadline = time.monotonic() + cfg.menu_wait_s
        while True:
            try:
                s = nav.detect()
            except WindowGone:  # right after the launch the window may not exist yet
                if time.monotonic() > deadline:
                    raise
                sleep(cfg.detect_every_s)
                continue
            if s == MAIN_MENU:
                break
            if s == NEWS and time.monotonic() <= deadline:  # the news panel over the menu: dismissed, re-detected
                nav.click(NEWS, "back")
                sleep(0.3)
                continue
            # UNKNOWN right after the launch is the splash / loading screen: waited out until the deadline
            if s == LOGIN or time.monotonic() > deadline:
                nav.screenshot(f"first_{s}")
                return refuse(f"first screen is {s}: a human item (design 6)", EXIT_HUMAN)
            sleep(cfg.detect_every_s)
        if comps.picker is not None:  # step A once, from the main menu (the same contract as in `run`)
            try:
                entries = list(comps.picker.refresh_board(nav, cfg.board) or [])
            except (ClickRefused, Disarmed, StopRequested):
                raise
            except Exception as e:  # noqa: BLE001 - reported for review
                entries = []
                log.row("board_error", reason=str(e))
            summary["t100_entries"] = len(entries)
            summary["rank1"] = _attr(entries[0], "name", "t100_player") if entries else None
            log.row("board", board=cfg.board, entries=len(entries), rank1=summary["rank1"])
            # the search below types the first name the search field can take (rank 1 unless it holds `_`, a
            # shifted or a non-ASCII character)
            for e in entries:
                name = _attr(e, "name", "t100_player")
                if name is None:
                    continue
                if nav.can_type(str(name)):
                    summary["search_name"] = str(name)
                    break
                log.row("untypeable_name", name=str(name), rank=_attr(e, "rank"), where="dryrun phase 1")
            _home_menu_only(nav, sleep)
        for state, button, expect, tag in PHASE1_WALK:
            cur = _dismiss_news(nav, sleep) if state != NEWS else nav.detect()
            if cur != state:
                summary["walk"].append({"button": f"{state}.{button}", "skipped": f"in {cur}"})
                continue
            ok = nav.click(state, button)
            sleep(0.3)
            after = nav.detect()
            shot = nav.screenshot(tag)
            summary["walk"].append({"button": f"{state}.{button}", "ok": ok, "after": after, "expected": expect,
                                    "screenshot": shot})
        if nav.detect() == REPLAY_LIST and summary.get("search_name"):
            name = str(summary["search_name"])
            nav.click(REPLAY_LIST, "search_field")
            nav.type_text(name)
            nav.key("return")
            sleep(1.0)
            summary["search_screenshot"] = nav.screenshot("search_rank1")
            for _ in name:
                nav.key("backspace")
        _home_menu_only(nav, sleep)
    except StopRequested as e:
        summary["end"] = f"stopped: {e}"
        log.row("stop", reason=str(e))
    except (ClickRefused, Disarmed) as e:
        summary.update(exit=EXIT_SAFETY, end=f"refused click: {e}")
        log.row("disarmed_end", reason=str(e))
    except HumanNeeded as e:
        summary.update(exit=EXIT_HUMAN, end=str(e))
    except RuntimeError as e:  # last: the handled RuntimeError subclasses above matched first
        if not window_gone(e):
            raise
        summary.update(exit=EXIT_HUMAN, end=WINDOW_CLOSED, window_gone=str(e))
        log.row("window_gone", reason=str(e))
    finally:
        if proc is not None and proc.alive():
            log.row("quit", pid=getattr(proc, "pid", None))
            proc.quit(grace_s=cfg.quit_grace_s)
    summary.setdefault("end", "done")
    log.row("summary", **{k: v for k, v in summary.items() if k != "planned"})
    return summary


#: the fixed script of 2026-10-27 (window points of the 1089x770 window, measured on the dry-run shots): the Battles
#: TV list in its three public categories, then the Weekly Boards' world board; a screenshot of each
DEFAULT_SCRIPT: list[dict[str, Any]] = [
    {"expect": "MAIN_MENU"},
    {"click": [743.8, 592.5], "name": "battles_tv"}, {"wait": 8}, {"shot": "btv_live"},
    {"click": [416.5, 186.0], "name": "category_popular"}, {"wait": 6}, {"shot": "btv_popular"},
    {"click": [226.0, 186.0], "name": "category_trending"}, {"wait": 6}, {"shot": "btv_trending"},
    {"click": [68.0, 719.0], "name": "back"}, {"wait": 3}, {"expect": "MAIN_MENU"},
    {"click": [1011.8, 646.2], "name": "weekly_boards"}, {"wait": 8}, {"shot": "board_world"},
    {"click": [68.0, 719.0], "name": "back"}, {"wait": 3}, {"expect": "MAIN_MENU"},
]


#: the Battles TV list's four visible cards (window points, 2 x 2 grid; the list scrolls for more)
LIST_CARDS: tuple[tuple[float, float], ...] = ((314.0, 329.0), (776.0, 329.0), (314.0, 548.0), (776.0, 548.0))
#: the Battles TV category radios (window points) and the spectator controls' fast-forward button (the middle
#: column; "x1" under it; screenshot of 2026-10-27 15:28)
CATEGORY_POINTS: dict[str, tuple[float, float]] = {"live": (111.0, 186.0), "trending": (226.0, 186.0),
                                                   "popular": (416.0, 186.0), "followed": (600.0, 186.0)}
FAST_FORWARD = (544.0, 629.0)
#: the list scrolls by dragging: one card row is ~200 pt (2026-10-27 15:28 screenshot: row tops at 238 / 438 / 635),
#: one page = the four visible cards = two rows; the drag runs up the gap between the two columns (x ~500) from
#: below the second row to the first row's top, in ``LIST_DRAG_STEPS`` moves with a still hold before the release
#: (no fling). ``{"page": "cycle"}`` scrolls ``iteration // 4`` pages down from the top of a freshly opened list.
#: 2026-10-27 23:17 run: a 400 pt drag scrolled the list ~500 pt (the row above the first full row cut off at the top
#: despite the hold), so the drag is 320 pt; the Popular list held 8 cards that night (two pages), the two clicks on
#: the empty third row timed out harmlessly.
LIST_PAGE_DRAG: tuple[tuple[float, float], tuple[float, float]] = ((500.0, 640.0), (500.0, 320.0))
#: the news panel's BACK button (window point; dryrun0 shot 04 of 2026-10-26: the arrow at the bottom left, the same
#: spot as the Battles TV list's back button). The script clicks it as a fixed point: the click map never had a
#: NEWS.back entry, which ended the 2026-10-27 22:31 run on the first news panel.
NEWS_BACK = (68.0, 705.0)
#: the Battles TV list's search field and SEARCH button (window points, 2026-10-27 15:28 screenshot: the field spans
#: x 332-710, the button 720-905, both at y ~125). ``{"search": "cfg"}`` types the iteration's name (``cfg.names``,
#: ``cfg.per_name`` cards per name) into the field and presses the button; a no-op without names.
SEARCH_FIELD = (521.0, 125.0)
#: clicking the field opens a text-entry panel along the bottom of the window (2026-10-29 18:30 screenshot:
#: "Search..." box, Cancel at the left, Search at the right); the panel's Search button takes the query
SEARCH_BUTTON = (917.0, 672.0)
SEARCH_CANCEL = (80.0, 672.0)
#: the FILTER button ("FILTER: Any") at the top left of the Battles TV screen
FILTER_BUTTON = (187.0, 125.0)
_NAME_KEYS = {" ": "space", ".": "period", "-": "minus"}


def name_keys(name: str) -> tuple[list[str], list[str]]:
    """The key names that type ``name`` through the ring (letters lowercase: the key event carries the key's
    character, the search is case-insensitive) and the characters that have no key (skipped)."""
    keys, skipped = [], []
    for ch in name:
        low = ch.lower()
        if low in _NAME_KEYS:
            keys.append(_NAME_KEYS[low])
        elif len(low) == 1 and _KEY_OK.match(low):
            keys.append(low)
        else:
            skipped.append(ch)
    return keys, skipped
#: cards swept per list when no names are searched: the Popular list held 8 (two pages) on 2026-10-27; the loop
#: then moves to the next ``--category`` (comma list) and starts over, the dataset's dedupe catching repeats
LIST_SWEEP_CARDS = 8
LIST_DRAG_STEPS = 10
LIST_DRAG_HOLD_S = 0.4
LIST_DRAG_SETTLE_S = 1.5
#: the recording script (D3 / S4, 2026-10-27), one iteration = one replay: the dylib records whatever is spectated;
#: the match is over when the trace file stops growing (``wait_quiet``); the game is quit after every iteration and
#: relaunched for the next card, so no end-screen click is needed. ``{"page": "cycle"}`` + ``{"card": "cycle"}`` =
#: card ``iteration`` of the list (page ``iteration // 4``, card ``iteration mod 4``).
RECORD_SCRIPT: list[dict[str, Any]] = [
    {"expect": "MAIN_MENU"},
    {"click": [743.8, 592.5], "name": "battles_tv"}, {"wait": 8},
    {"category": "cfg"}, {"wait": 6},
    {"search": "cfg"},
    {"page": "cycle"}, {"shot": "list"},
    {"card": "cycle"},
    {"wait_log": "match_detected", "timeout": 60}, {"wait": 4},
    {"click": list(FAST_FORWARD), "name": "fast_forward"}, {"wait": 1.5},
    {"click": list(FAST_FORWARD), "name": "fast_forward"}, {"wait": 1.5},
    {"click": list(FAST_FORWARD), "name": "fast_forward"}, {"wait": 2}, {"shot": "spectating"},
    {"wait_quiet": 15, "timeout": 2400}, {"shot": "ended"},
]
#: the replay-capture script (2026-10-29, :data:`REPLAY_FEATURES`): open the card, wait for the dylib's ``replay``
#: line (the file is written when the client decodes the download, before the match plays), quit. Seconds per card.
REPLAY_SCRIPT: list[dict[str, Any]] = [
    {"expect": "MAIN_MENU"},
    {"click": [743.8, 592.5], "name": "battles_tv"}, {"wait": 8},
    {"category": "cfg"}, {"wait": 6},
    {"search": "cfg"},
    {"page": "cycle"}, {"shot": "list"},
    {"card": "cycle"},
    {"wait_log": "replay", "timeout": 90}, {"wait": 2},
]


def attribute_search(run: dict[str, Any], names: Sequence[str], log: SessionLog, *,
                     board: str = "weekly", session_id: str = "") -> Path | None:
    """The attribution sidecar (``<trace stem>.meta.json``, the picker's format, read by ``build_dataset``) of a
    match recorded through the search step: the searched name must be one of the two recorded players (the search
    can return another player's replay); its rank is its 1-based line in the names file (the board's order). None
    (a logged ``attribution_skipped`` row) when there is no trace, no players event, or no name match."""
    name, trace = run.get("name"), run.get("trace")
    players = [e for e in run.get("recorder", []) if e.get("kind") == "players"]
    if not name or not trace or not players:
        log.row("attribution_skipped", name=name, trace=trace, reason="no name / trace / players event")
        return None
    p0, p1 = str(players[0].get("p0") or ""), str(players[0].get("p1") or "")
    low = name.lower()
    if low == p0.lower():
        opponent = p1
    elif low == p1.lower():
        opponent = p0
    else:
        log.row("attribution_skipped", name=name, trace=trace, players=[p0, p1], reason="searched name not a player")
        return None
    from bloonsim.btv import picker as PK

    rank = next((i + 1 for i, n in enumerate(names) if n.lower() == low), 0)
    pick = PK.Pick(t100_player=name, rank=rank, board=board, board_date=time.strftime("%Y-%m-%d"),
                   picked_via="search", row_text=name, opponent=opponent, replay_kind="recorded",
                   session_id=session_id, matched_by="exact", category="search")
    try:
        out = PK.write_sidecar(trace, pick)
    except OSError as e:
        log.row("attribution_skipped", name=name, trace=trace, reason=f"sidecar not written: {e}")
        return None
    run["attribution"] = {"player": name, "rank": rank, "opponent": opponent, "sidecar": str(out)}
    log.row("attribution", trace=trace, **run["attribution"])
    return out


def compact_trace(trace: Path, dataset: Callable[[list[str]], int] | None, log: SessionLog,
                  run: dict[str, Any]) -> bool:
    """The compact posture (``--compact``, 2026-10-28: only the players' placements, upgrades, ability uses and
    sends are studied, the simulator is verified): after the game has quit, ``tools/build_dataset.py --ingest
    <trace>`` extracts the match record and its inputs into the dataset, then the raw trace is deleted. Any failure
    (no dataset component, a non-zero exit, an exception) keeps the raw trace and is logged, never raised."""
    t0 = time.monotonic()
    size = trace.stat().st_size if trace.exists() else None
    why = None
    if dataset is None:
        why = "no dataset component"
    elif size is None:
        why = "trace file missing"
    else:
        try:
            code = int(dataset(["--ingest", str(trace)]))
            if code != 0:
                why = f"build_dataset exit {code}"
        except Exception as e:  # noqa: BLE001  (the loop must go on; the raw trace stays)
            why = f"build_dataset raised {type(e).__name__}: {e}"
    if why is None:
        try:
            trace.unlink()
        except OSError as e:
            why = f"delete failed: {e}"
    run["compact"] = {"ok": why is None, "raw_bytes": size, "seconds": round(time.monotonic() - t0, 1),
                      "reason": why}
    log.row("compact", trace=str(trace), **run["compact"])
    return why is None


def drag_list(backend: Any, sleep: Callable[[float], None] = time.sleep,
              path: tuple[tuple[float, float], tuple[float, float]] = LIST_PAGE_DRAG, *,
              steps: int = LIST_DRAG_STEPS, hold_s: float = LIST_DRAG_HOLD_S,
              settle_s: float = LIST_DRAG_SETTLE_S) -> None:
    """One list drag through the guarded backend (down / ``steps`` moves / a still hold / up at the end point),
    then ``settle_s`` for the list to come to rest. Not a click: the denylist still applies to the press point."""
    (x0, y0), (x1, y1) = path
    backend.down(x0, y0)
    for i in range(1, steps + 1):
        f = i / steps
        backend.move(x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
        sleep(0.03)
    sleep(hold_s)
    backend.up(x1, y1)
    sleep(settle_s)


def run_script(cfg: SessionConfig, comps: Components, steps: Sequence[Mapping[str, Any]] | None = None, *,
               log: SessionLog | None = None, sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """The fixed-script run (2026-10-27): the posture of :func:`dryrun_phase1` (dylib with ``screen,input``,
    nothing recorded; with ``cfg.armed`` the recorder's full posture behind the approved-click-map gate, the dylib
    records whatever is spectated), in-process input, pid-bound capture, denylist + stop file, then ``steps`` in
    order, ``cfg.matches`` times (default once; the game is launched and quit per iteration):
    ``{"click": [x, y], "name"}`` (window points, through the guarded backend), ``{"key": name}``, ``{"wait": s}``,
    ``{"shot": tag}``, ``{"expect": state}`` (the detector; NEWS is dismissed with its back button, a POPUP with
    no / close; anything else ends the iteration: ``expect_failed``), ``{"category": name}`` (a Battles TV radio,
    :data:`CATEGORY_POINTS`; ``cfg.category`` when ``"cfg"``), ``{"page": n | "cycle"}`` (``n`` list drags of one
    page, :func:`drag_list`; ``iteration // 4`` when ``"cycle"``), ``{"drag": [x0, y0, x1, y1]}``,
    ``{"card": k | "cycle"}`` (:data:`LIST_CARDS`; ``iteration mod 4``),
    ``{"wait_log": kind, "timeout": s}`` (a recorder.log event, e.g. ``match_detected``), ``{"wait_quiet": s,
    "timeout": s}`` (this iteration's trace file unchanged for ``s`` seconds = the match is over). A timeout ends the
    iteration; a ``match_detected`` with ``spectating`` false (the user's own match) stops everything. No
    detector-driven navigation: the detector is only consulted by ``expect``."""
    replay = bool(cfg.replay)
    armed = bool(cfg.armed or replay)  # the replay posture clicks cards too: the approved-click-map gate applies
    steps = list((REPLAY_SCRIPT if replay else RECORD_SCRIPT if armed else DEFAULT_SCRIPT) if steps is None
                 else steps)
    names = [n.strip() for n in (cfg.names or []) if n and n.strip()]
    per = max(1, int(cfg.per_name or 1))
    categories = [c.strip().lower() for c in str(cfg.category or "popular").split(",") if c.strip()] or ["popular"]
    for c in categories:
        if c not in CATEGORY_POINTS:
            raise ValueError(f"unknown Battles TV category {c!r}")
    repeat = int(cfg.matches) if cfg.matches else (len(names) * per if names else 1)
    repeat = max(1, min(repeat, len(names) * per) if names else repeat)
    out = _dry_dir(cfg)
    log = log or SessionLog(cfg.log_path or out / "script.jsonl")
    stop = StopSwitch(cfg.stop_path())
    summary: dict[str, Any] = {"phase": "script", "armed": armed, "out": str(out), "steps": len(steps),
                               "repeat": repeat, "names": len(names), "runs": [], "done": 0, "shots": [],
                               "recorder": [], "exit": EXIT_OK}
    tail = RecorderLogTail(Path(cfg.traces) / "recorder.log")

    def refuse(why: str, code: int = EXIT_REFUSED) -> dict[str, Any]:
        summary.update(exit=code, end=why)
        log.row("refused_start", reason=why)
        return summary

    if stop.path.exists():
        return refuse(f"stop file {stop.path} exists")
    gate = check_armed_gate(cfg.click_map) if armed else phase1_gate(cfg.click_map)
    log.row("gate", gate=gate.kind, ok=gate.ok, reason=gate.reason)
    if not gate.ok:
        return refuse(gate.reason)
    problems = comps.preconditions(armed)
    if problems:
        return refuse("preconditions: " + "; ".join(problems))
    if comps.navigator_factory is None:
        return refuse("components missing (navigator)")

    for it in range(repeat):
        # the card taken this iteration: within the searched name's list, or, sweeping the lists (no names), card
        # ``it mod LIST_SWEEP_CARDS`` of category ``categories[(it // LIST_SWEEP_CARDS) mod len]``, round after round
        card_index = it % per if names else it % LIST_SWEEP_CARDS
        name = names[it // per] if names else None
        category = categories[(it // LIST_SWEEP_CARDS) % len(categories)] if not names else categories[0]
        run: dict[str, Any] = {"iteration": it, "done": 0, "recorder": [], "trace": None, "name": name,
                               "card": card_index}
        summary["runs"].append(run)

        def poll_log() -> list[dict[str, Any]]:
            new = tail.poll()
            for ev in new:
                log.row("recorder", event=ev["kind"], **{k: v for k, v in ev.items() if k != "kind"})
                if ev["kind"] in ("match_detected", "recording", "setup", "players", "room", "ended", "replay"):
                    run["recorder"].append(ev)
                    summary["recorder"].append(ev)
                if ev["kind"] == "replay":
                    run["replay"] = {k: v for k, v in ev.items() if k != "kind"}
                    if not any(e.get("kind") == "players" for e in run["recorder"] if e is not ev):
                        # the replay posture has no players record: the file's metadata names the players
                        run["recorder"].append({"kind": "players", "slot": 0, "p0": ev.get("p0", ""),
                                                "p1": ev.get("p1", "")})
                if ev["kind"] == "recording":
                    run["trace"] = ev.get("path")
                if ev["kind"] == "match_detected" and not ev.get("spectating"):
                    raise Disarmed("a match that is not spectated was detected: stopped")
            return new

        def fail(why: str, code: int = EXIT_FAILED) -> None:
            run["end"] = why
            if code != EXIT_FAILED:
                summary["exit"] = code

        proc = None
        try:
            if it and stop.path.exists():
                raise StopRequested(f"stop file {stop.path}")
            tail.mark()
            log.row("launch", recorder=armed, phase="script", iteration=it, features=features_for(armed, replay))
            proc = comps.launcher(recorder=armed)
            factory = comps.backend_factory or armed_backend
            backend = GuardedBackend(factory(gate), stop, phase="phase1", deny_rects=load_deny_rects(cfg.click_map),
                                     min_gap_s=cfg.min_click_gap_s, jitter_s=cfg.click_jitter_s,
                                     max_clicks=cfg.max_clicks_per_match, log=log, sleep=sleep)
            aim_capture(backend, proc, log, what="input")
            nav = GuardedNavigator(comps.navigator_factory(backend, log), ClickPolicy("phase1"), stop, log,
                                   max_clicks=cfg.max_clicks_per_match)
            aim_capture(nav, proc, log)
            wait_input_ready(backend, proc, log, cfg.input_wait_s)

            def expect(state: str) -> bool:
                deadline = time.monotonic() + cfg.menu_wait_s
                while True:
                    try:
                        s = nav.detect()
                    except WindowGone:
                        if time.monotonic() > deadline:
                            raise
                        sleep(cfg.detect_every_s)
                        continue
                    if s == state:
                        return True
                    if s == NEWS:
                        click(NEWS_BACK[0], NEWS_BACK[1], "news_back")
                    elif s == POPUP:
                        nav.click(POPUP, "no" if nav.nav.entry(POPUP, "no") is not None else "close")
                    elif s == LOGIN or time.monotonic() > deadline:
                        shot = nav.screenshot(f"expect_{state}_got_{s}")
                        log.row("expect_failed", want=state, got=s, screenshot=shot)
                        fail(f"expected {state}, the screen is {s}", EXIT_HUMAN if s == LOGIN else EXIT_FAILED)
                        return False
                    sleep(cfg.detect_every_s)

            def click(x: float, y: float, name: str) -> None:
                log.row("script_click", name=name, x=x, y=y, iteration=it)
                backend.click(x, y)

            for i, st in enumerate(steps):
                stop.check()
                if "expect" in st:
                    if not expect(str(st["expect"])):
                        break
                elif "click" in st:
                    x, y = (float(v) for v in st["click"])
                    click(x, y, str(st.get("name", "")))
                elif "category" in st:
                    cat = category if st["category"] == "cfg" else str(st["category"]).lower()
                    x, y = CATEGORY_POINTS[cat]
                    click(x, y, f"category_{cat}")
                elif "card" in st:
                    k = card_index % len(LIST_CARDS) if st["card"] == "cycle" else int(st["card"])
                    x, y = LIST_CARDS[k % len(LIST_CARDS)]
                    click(x, y, f"card[{k % len(LIST_CARDS)}]")
                elif "search" in st:
                    want = name if st["search"] == "cfg" else str(st["search"])
                    if not want:
                        log.row("script_search", name=None, iteration=it, skipped="no names")
                    else:
                        keys, skipped = name_keys(want)
                        log.row("script_search", name=want, keys=keys, skipped=skipped, iteration=it)
                        click(SEARCH_FIELD[0], SEARCH_FIELD[1], "search_field")
                        sleep(0.5)
                        for key in keys:
                            backend.key(key)
                            sleep(0.08)
                        sleep(0.5)
                        click(SEARCH_BUTTON[0], SEARCH_BUTTON[1], "search_button")
                        sleep(6.0)
                elif "page" in st:
                    pages = card_index // len(LIST_CARDS) if st["page"] == "cycle" else int(st["page"])
                    log.row("script_page", page=pages, iteration=it)
                    for _ in range(pages):
                        drag_list(backend, sleep)
                elif "drag" in st:
                    x0, y0, x1, y1 = (float(v) for v in st["drag"])
                    log.row("script_drag", x0=x0, y0=y0, x1=x1, y1=y1, iteration=it)
                    drag_list(backend, sleep, ((x0, y0), (x1, y1)))
                elif "key" in st:
                    log.row("script_key", key=st["key"])
                    backend.key(str(st["key"]))
                elif "wait" in st:
                    sleep(float(st["wait"]))
                    poll_log()
                elif "shot" in st:
                    summary["shots"].append(nav.screenshot(str(st["shot"])))
                elif "wait_log" in st:
                    want, deadline = str(st["wait_log"]), time.monotonic() + float(st.get("timeout", 60))
                    log.row("wait_log", event=want, timeout=float(st.get("timeout", 60)))
                    # an event that already arrived during an earlier wait of this iteration counts
                    while not any(ev["kind"] == want for ev in run["recorder"]) and not any(
                            ev["kind"] == want for ev in poll_log()):
                        stop.check()
                        if time.monotonic() > deadline:
                            shot = nav.screenshot(f"wait_log_{want}_timeout")
                            log.row("wait_log_timeout", event=want, screenshot=shot)
                            fail(f"no recorder event {want} within the timeout")
                            break
                        sleep(1.0)
                    if run.get("end"):
                        break
                elif "wait_quiet" in st:
                    need, deadline = float(st["wait_quiet"]), time.monotonic() + float(st.get("timeout", 1800))
                    p = Path(run["trace"]) if run.get("trace") else None
                    log.row("wait_quiet", trace=str(p), quiet_s=need)
                    if p is None:
                        fail("wait_quiet without a recording event in this iteration")
                        break
                    size, since = -1, time.monotonic()
                    while True:
                        stop.check()
                        poll_log()
                        cur = p.stat().st_size if p.exists() else -1
                        if cur != size:
                            size, since = cur, time.monotonic()
                        elif time.monotonic() - since >= need:
                            log.row("trace_quiet", trace=str(p), bytes=size)
                            run["bytes"] = size
                            break
                        if time.monotonic() > deadline:
                            shot = nav.screenshot("wait_quiet_timeout")
                            log.row("wait_quiet_timeout", trace=str(p), bytes=size, screenshot=shot)
                            fail("the trace kept growing until the timeout")
                            break
                        sleep(1.0)
                    if run.get("end"):
                        break
                else:
                    raise ValueError(f"step {i}: unknown step {st!r}")
                run["done"] = i + 1
            poll_log()
        except StopRequested as e:
            run["end"] = f"stopped: {e}"
            summary["end"] = run["end"]
            log.row("stop", reason=str(e))
        except (ClickRefused, Disarmed) as e:
            run["end"] = f"refused click: {e}"
            summary.update(exit=EXIT_SAFETY, end=run["end"])
            log.row("disarmed_end", reason=str(e))
        except HumanNeeded as e:
            run["end"] = str(e)
            summary.update(exit=EXIT_HUMAN, end=run["end"])
        except RuntimeError as e:
            if not window_gone(e):
                raise
            run["end"] = WINDOW_CLOSED
            summary.update(exit=EXIT_HUMAN, end=WINDOW_CLOSED, window_gone=str(e))
            log.row("window_gone", reason=str(e))
        finally:
            if proc is not None and proc.alive():
                log.row("quit", pid=getattr(proc, "pid", None), iteration=it)
                proc.quit(grace_s=cfg.quit_grace_s)
        run.setdefault("end", "done")
        summary["done"] = run["done"]
        if names and run.get("trace"):
            attribute_search(run, names, log, session_id=Path(log.path).stem if getattr(log, "path", None) else "")
            if run["end"] == "done" and "attribution" not in run and any(
                    e.get("kind") == "players" for e in run["recorder"]):
                # the search returned someone else's replay: the typed name did not reach the field. Stop here
                # rather than record the default list all night.
                summary.update(exit=EXIT_FAILED, end=f"search for {name!r} recorded other players: stopped")
                log.row("search_failed", name=name, iteration=it)
        pro, room_text = pro_room(run, cfg.pro_rooms)
        run["room"], run["pro"] = room_text or None, pro
        if pro is False and (run.get("trace") or run.get("replay")):
            # not pro play: never in the dataset; the raw trace goes when compacting (nothing to keep). A captured
            # replay file is small and stays (its meta.json carries the room; the replay dataset filters on it)
            log.row("not_pro", trace=run.get("trace"), replay=(run.get("replay") or {}).get("match_id"),
                    room=room_text, iteration=it)
            if cfg.compact and run.get("trace"):
                try:
                    Path(run["trace"]).unlink()
                    run["compact"] = {"ok": False, "reason": "not pro: raw trace deleted, not ingested"}
                except OSError as e:
                    run["compact"] = {"ok": False, "reason": f"not pro: delete failed: {e}"}
        elif cfg.compact and run.get("trace") and run["end"] == "done":
            if pro is None:
                log.row("room_unknown", trace=run["trace"], iteration=it)
            compact_trace(Path(run["trace"]), comps.dataset, log, run)
        log.row("run_end", iteration=it, end=run["end"], trace=run.get("trace"), bytes=run.get("bytes"),
                name=name, card=card_index, room=run["room"], pro=pro, compact=run.get("compact"),
                replay=run.get("replay"),
                players=[(e.get("p0"), e.get("p1")) for e in run["recorder"] if e["kind"] == "players"][:1])
        if summary.get("end"):  # stop / safety / human: no further iteration
            break
    failed = [r for r in summary["runs"] if r.get("end") != "done"]
    if summary["exit"] == EXIT_OK and failed:
        summary.update(exit=EXIT_FAILED, end=f"{len(failed)} of {len(summary['runs'])} iterations failed: "
                                             f"{failed[-1]['end']}")
    summary.setdefault("end", "done")
    log.row("summary", **summary)
    return summary


def _dismiss_news(nav: GuardedNavigator, sleep: Callable[[float], None], tries: int = 2) -> str:
    """The current state with the news panel dismissed (``NEWS.back``, at most ``tries`` times: the client may
    reopen it once the menu is back)."""
    s = nav.detect()
    for _ in range(tries):
        if s != NEWS:
            break
        nav.click(NEWS, "back")
        sleep(0.3)
        s = nav.detect()
    return s


def _home_menu_only(nav: GuardedNavigator, sleep: Callable[[float], None]) -> None:
    for _ in range(6):
        s = nav.detect()
        if s == MAIN_MENU:
            return
        b = home_button(nav, s)
        if s not in PHASE1_BUTTONS or b is None:
            raise HumanNeeded(f"phase 1 cannot leave {s} with a menu click")
        nav.click(s, b)
        sleep(0.3)


def _planned_points(click_map: Path) -> list[tuple[str, str, float, float]]:
    """The centres (window points) of the click map's phase-1 buttons."""
    try:
        d = json.loads(Path(click_map).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    states = d.get("states") if isinstance(d.get("states"), dict) else d
    out = []
    for st, buttons in states.items():
        if st not in PHASE1_BUTTONS or not isinstance(buttons, dict):
            continue
        for b, e in buttons.items():
            if not isinstance(e, dict) or not _button_matches(b, PHASE1_BUTTONS[st]):
                continue
            try:
                out.append((st, b, float(e["x"]) + float(e.get("w", 0)) / 2, float(e["y"]) + float(e.get("h", 0)) / 2))
            except (KeyError, TypeError, ValueError):
                continue
    return out


# ------------------------------------------------------------------------------------------------------------------
# replay-nav (offline post-mortem)
# ------------------------------------------------------------------------------------------------------------------
def replay_nav(shots_dir: Path, detector: Callable[[Any], str], load: Callable[[Path], Any], *,
               log_path: Path | None = None) -> dict[str, Any]:
    """Every screenshot of a session folder (``*.png``, name order) through the detector; with the session's JSONL
    log, each ``screenshot`` row's state (the state row before it) is compared with the detector's vote."""
    shots = sorted(Path(shots_dir).glob("*.png"))
    votes = {p.name: str(detector(load(p))) for p in shots}
    mism = []
    if log_path is not None and Path(log_path).is_file():
        state = None
        for line in Path(log_path).read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("kind") == "state":
                state = r.get("state")
            elif r.get("kind") in ("screenshot", "shot") and r.get("path"):
                name = Path(str(r["path"])).name
                if name in votes and state is not None and votes[name] != state:
                    mism.append({"shot": name, "logged": state, "detected": votes[name]})
    return {"shots": len(shots), "states": votes, "mismatches": mism}


# ------------------------------------------------------------------------------------------------------------------
# the real components (lazy imports of the sibling modules; design section 4 names)
# ------------------------------------------------------------------------------------------------------------------
def _need(mod: Any, *names: str) -> Any:
    for n in names:
        o = getattr(mod, n, None)
        if o is not None:
            return o
    who = getattr(mod, "__name__", type(mod).__name__)
    raise ComponentMissing(f"{who} has none of {names} (design docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md)")


def _action_row(action: Any) -> dict[str, Any]:
    """The plain fields of a picker action (name, rank, index, category) for a log row."""
    out = {}
    for k in ("name", "rank", "index", "category"):
        v = getattr(action, k, None)
        if isinstance(v, (str, int)):
            out[k] = v
    return out


class PickerAdapter:
    """``picker.Picker`` (the route strategy) as :class:`PickerLike`. The picker decides, the **navigator executes**
    its actions (``SearchName`` / ``OpenStats`` / ``ScanList`` / ``OpenRow`` / ``Scroll`` / ``NextPlayer``):
    ``navigator.read_leaderboard(board) -> picker.T100Board`` (step A) and ``navigator.execute(action, picker=) ->
    rows`` (the ``ReplayRow`` list the action opened; None for ``OpenRow``; a failed ``OpenRow`` releases its pick
    through ``picker``). Those two navigator names are the seam this adapter assumes (see :func:`selfcheck`). A
    failed action (the navigator's ``last_failure``) is never shown to ``Picker.choose`` as an empty list (that
    would count as an empty B1 search): the adapter moves to the next player instead, and a name the search field
    cannot type is logged as ``untypeable_name`` and skipped for the session (``Picker.skip``). Calls go to the navigator behind the :class:`GuardedNavigator` (its
    clicks still pass the :class:`GuardedBackend`: stop file, phase, denylisted rectangles, rate cap); the stop file
    is checked before every action."""

    def __init__(self, cfg: SessionConfig, max_actions: int = 60) -> None:
        self.cfg = cfg
        self.max_actions = max_actions
        self.picker: Any = None
        self.session_id = ""

    @staticmethod
    def _raw(nav: Any) -> Any:
        return nav.nav if isinstance(nav, GuardedNavigator) else nav

    def refresh_board(self, nav: Any, board: str) -> Sequence[Any]:
        from bloonsim.btv import picker as PK

        raw = self._raw(nav)
        tb = _need(raw, "read_leaderboard", "scan_leaderboard")(board)
        if tb is None:
            return []
        self.picker = PK.Picker(tb, route=self.cfg.route, session_id=self.session_id)
        return list(tb.sorted_entries())

    def pick(self, nav: Any, route: str) -> Any | None:
        from bloonsim.btv import picker as PK

        if self.picker is None:
            return None
        raw = self._raw(nav)
        execute = _need(raw, "execute", "perform")
        stop = nav.stop if isinstance(nav, GuardedNavigator) else None
        log = nav.log if isinstance(nav, GuardedNavigator) else None
        action = self.picker.plan()
        list_action = None
        for _ in range(self.max_actions):
            if stop is not None:
                stop.check()
            if isinstance(action, PK.NoneAvailable):
                if log is not None:
                    log.row("none_available", reason=action.reason)
                return None
            # the picker goes with the action: a failed OpenRow releases its pick (picker.release)
            rows = execute(action, picker=self.picker)
            failure = getattr(raw, "last_failure", None)
            if failure:
                # a failed navigation (or a name the search field cannot type) is not an empty search: the picker's
                # choose() never sees it (B1 counts empty searches), the target is left for the next player
                kind = str(failure.get("kind", "navigation")) if isinstance(failure, dict) else "navigation"
                why = failure.get("why") if isinstance(failure, dict) else str(failure)
                if log is not None:
                    log.row(kind if kind == "untypeable_name" else "action_failed", action=type(action).__name__,
                            **_action_row(action), reason=why)
                if kind == "untypeable_name" and isinstance(action, PK.SearchName):
                    skip = getattr(self.picker, "skip", None)
                    if callable(skip):
                        skip(action.rank, f"untypeable name {action.name!r}")
                list_action = None
                action = (self.picker.plan() if isinstance(action, PK.NextPlayer)
                          else PK.NextPlayer(f"{type(action).__name__} failed ({kind}): {why}"))
                continue
            if isinstance(action, PK.OpenRow):
                return action.pick
            if isinstance(action, (PK.SearchName, PK.OpenStats, PK.ScanList)):
                list_action = action
                action = self.picker.choose(list(rows or []), action)
            elif isinstance(action, PK.Scroll) and list_action is not None:
                action = self.picker.choose(list(rows or []), list_action)
            else:  # NextPlayer, or a scroll with no list open
                action = self.picker.plan()
        return None

    def spectate_failed(self, pick: Any, reason: str) -> None:
        """The opened row never started recording (the watch loop's ``no_recording``): the picker forgets it
        (``picker.release``) so a later visit may retry it."""
        release = getattr(self.picker, "release", None)
        if callable(release) and pick is not None and hasattr(pick, "row_text"):
            release(pick, reason)

    def write_sidecar(self, trace: Path, pick: Any, session_id: str) -> Path:
        from bloonsim.btv import picker as PK

        if hasattr(pick, "to_dict") and not getattr(pick, "session_id", ""):
            pick.session_id = session_id
        if isinstance(pick, PK.Pick):
            return PK.write_sidecar(trace, pick, {"session_id": session_id})
        return write_sidecar(trace, pick, session_id)


def _real_launcher(cfg: SessionConfig) -> Callable[..., GameProc]:
    """``process.launch(dir, every, ring, recorder=True, features=...) -> GameProcess``: every posture loads the dylib,
    ``recorder=True`` with :data:`ARMED_FEATURES`, ``recorder=False`` (dry runs) with :data:`DRY_FEATURES` (no
    ``trace``: nothing recorded; ``input``: the menus are navigated in-process). ``LaunchError`` / ``ValueError``
    become :class:`Refused`. The loop tails ``recorder.log`` itself (:class:`RecorderLogTail`, marked before the
    launch) and owns the crash wait and the 3-crash limit (``GameProcess.relaunch`` has neither)."""

    def launch(*, recorder: bool) -> GameProc:
        from bloonsim.btv import process as P

        try:
            return _need(P, "launch")(dir=str(cfg.traces), every=max(1, int(cfg.every or 1)), ring=cfg.ring_name,
                                      recorder=True, features=features_for(recorder, bool(cfg.replay)))
        except ValueError as e:
            raise Refused(f"launch: {e}") from e
        except Exception as e:  # process.LaunchError (binary / dylib missing)
            if type(e).__name__ == "LaunchError":
                raise Refused(f"launch: {e}") from e
            raise

    return launch


def _real_preconditions(cfg: SessionConfig) -> Callable[[bool], list[str]]:
    """Design 1a: ``process.preconditions`` (binary, the dylib: every posture loads it, Steam, no other
    ``BTDB-Steam``, the stop file) plus Screen Recording for the window capture (``screen.backends``). Accessibility is
    not needed any more: input is delivered inside the game process (design 1g). All read-only."""

    def check(recorder: bool) -> list[str]:
        from bloonsim.btv import process as P
        from bloonsim.screen import backends as B

        out = list(_need(P, "preconditions")(True, stop_file=str(cfg.stop_path()), features=features_for(recorder)))
        if B.screen_capture_allowed() is False:
            out.append("Screen Recording permission not granted (design 6 item 1)")
        return out

    return check


class _QuartzScreen:
    """The game window through ``screen.backends`` (dry runs). After :meth:`aim` only the launched pid's windows are
    captured; before it (nothing launched by us) the owner-name match applies (never the title)."""

    def __init__(self) -> None:
        self.cap = None
        #: the ``WindowInfo`` of the last grab (points + backing scale): the discovery stores window points with it
        self.window: Any = None
        self.pid: int | None = None

    def aim(self, pid: int) -> bool:
        if pid != self.pid:
            self.pid, self.cap = int(pid), None
        return True

    def wait_window(self, timeout_s: float) -> bool:
        from bloonsim.screen import backends as B

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            w = B.find_game_window(pid=self.pid) if self.pid is not None else B.find_game_window()
            if w is not None:
                self.cap = B.QuartzCapture(w["id"])
                return True
            time.sleep(1.0)
        return False

    def grab(self) -> Any:
        assert self.cap is not None
        frame, self.window = self.cap.grab()
        return frame

    def save(self, frame: Any, path: Path) -> None:
        from bloonsim.screen.imaging import save_png

        save_png(str(path), frame)


def _real_detector() -> Callable[[Any], str]:
    from bloonsim.btv import screenstate as S

    cls = getattr(S, "ScreenDetector", None) or getattr(S, "Detector", None) or getattr(S, "StateDetector", None)
    fn = cls().detect if cls is not None else _need(S, "detect", "detect_state", "classify")

    def detect(frame: Any) -> str:
        d = fn(frame)  # once per frame (a detection costs ~0.6 s)
        return str(_attr(d, "state", "name", default=d))

    return detect


def _real_discoverer(cfg: SessionConfig, screen: Any = None) -> Callable[..., Any]:
    """``screenstate.discover(frame, state=, click_map=, window=)``; ``window`` is the ``WindowInfo`` of the
    ``screen``'s grab (dry run phase 0), so the first click map is stored in window points and not in frame pixels on
    a Retina display. Without a grab (shots loaded from disk) the existing map's window applies."""

    def discover(state: str, shot: str | None, frame: Any) -> Any:
        from bloonsim.btv import screenstate as S

        fn = _need(S, "discover", "discover_state", "discover_click_map")
        if frame is None and shot:
            from bloonsim.screen.imaging import load_png

            frame = load_png(shot)
        window = getattr(screen, "window", None)
        kw = {"window": window} if window is not None else {}
        return fn(frame, state=state, click_map=cfg.click_map, **kw)

    return discover


def real_components(cfg: SessionConfig, *, phase: int | None = None) -> Components:
    """The real launcher, preconditions, navigator, picker and feeds (sibling modules imported lazily here only)."""

    def nav_factory(backend: Any, log: SessionLog) -> Any:
        from bloonsim.btv import clickmap as CM
        from bloonsim.btv import navigator as N

        load = _need(CM, "load", "load_click_map")
        cm = load(cfg.click_map)
        return _need(N, "Navigator")(_real_detector_obj(), cm, backend, log)

    screen = _QuartzScreen()
    return Components(launcher=_real_launcher(cfg), preconditions=_real_preconditions(cfg),
                      navigator_factory=nav_factory, picker=PickerAdapter(cfg),
                      feed_opener=default_feed_opener(cfg.ring_name), rules_check=None,
                      screen=screen, detector=_LazyFn(_real_detector), discoverer=_real_discoverer(cfg, screen),
                      dataset=run_build_dataset, backend_factory=armed_backend)


def _real_detector_obj() -> Any:
    from bloonsim.btv import screenstate as S

    cls = getattr(S, "ScreenDetector", None) or getattr(S, "Detector", None) or getattr(S, "StateDetector", None)
    return cls() if cls is not None else _need(S, "detect", "detect_state")


class _LazyFn:
    def __init__(self, make: Callable[[], Callable[[Any], str]]) -> None:
        self._make = make
        self._fn: Callable[[Any], str] | None = None

    def __call__(self, frame: Any) -> str:
        if self._fn is None:
            self._fn = self._make()
        return self._fn(frame)


def selfcheck() -> dict[str, Any]:
    """Import every sibling module and report the symbols this loop expects (no game, no click, no capture)."""
    want = {
        "bloonsim.btv.process": ("launch", "GameProcess", "preconditions"),
        "bloonsim.btv.screenstate": ("ScreenDetector|Detector|StateDetector|detect|detect_state|classify",
                                     "discover|discover_state|discover_click_map"),
        "bloonsim.btv.clickmap": ("load|load_click_map",),
        "bloonsim.btv.navigator": ("Navigator",),
        "bloonsim.btv.inproc": ("InProcBackend", "InputSeg"),
        "bloonsim.btv.picker": ("Picker", "Pick", "early_rules_check", "write_sidecar", "accept_trace",
                                "NoneAvailable", "OpenRow", "SearchName", "OpenStats", "ScanList", "Scroll"),
    }
    import importlib

    out: dict[str, Any] = {}
    for mod, groups in want.items():
        try:
            m = importlib.import_module(mod)
        except Exception as e:  # noqa: BLE001
            out[mod] = f"import failed: {e}"
            continue
        rep = {}
        for g in groups:
            names = [n for n in g.split("|") if n]
            found = [n for n in names if hasattr(m, n)]
            rep[g] = found[0] if found else "MISSING"
        out[mod] = rep
    for mod, meths in (("bloonsim.btv.navigator.Navigator", ("detect", "click", "back", "screenshot", "type_text",
                                                             "key", "read_leaderboard", "execute", "can_type")),
                       ("bloonsim.btv.picker.Picker", ("plan", "choose", "release", "skip"))):
        modname, cls = mod.rsplit(".", 1)
        try:
            c = getattr(importlib.import_module(modname), cls)
            out[mod] = {n: hasattr(c, n) for n in meths}
        except Exception as e:  # noqa: BLE001
            out[mod] = f"unavailable: {e}"
    return out

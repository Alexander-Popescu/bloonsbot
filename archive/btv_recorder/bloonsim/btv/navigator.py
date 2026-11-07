"""Battles TV navigator: a table-driven state machine that walks the menus with guarded clicks.  [IO]

Design: ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` sections 1b.4 (this module), 1c (the routes it drives),
1f (safety). The navigator never decides *what* to watch (``bloonsim.btv.picker``) and never owns the game process
or the input backend (``bloonsim.btv.session`` builds both: the only armed backend is ``session.armed_backend``, an
``inproc.InProcBackend`` whose commands the recorder dylib delivers inside the game process (design 1g), wrapped in
``session.GuardedBackend``); it turns "go to the replay list", "search this name", "open row i", "quit spectating"
into clicks and verifies every transition by re-detecting the screen. A backend with ``coords == "window"`` gets the
click map's window points as they are (no window origin added); any other gets screen points.

**The session's seam** (``session.NavigatorLike`` / ``PickerAdapter`` / ``selfcheck``):
``Navigator(detector, clickmap, backend, log)``; ``detect() -> state name``; ``click(state, button) -> bool`` (one
guarded transition with retries; ``False`` when it did not happen, safety refusals raise); ``back()`` (escape
once); ``screenshot(tag) -> path``; ``type_text(text)``; ``key(name)``; ``reset_match()``; for the picker
``read_leaderboard(board) -> picker.T100Board`` (step A) and ``execute(action, picker=) -> rows`` (the ``ReplayRow``
list read after a ``SearchName`` / ``OpenStats`` / ``ScanList`` / ``Scroll``; ``None`` after ``OpenRow`` /
``NextPlayer`` / ``NoneAvailable``; a failure sets ``last_failure``); ``can_type(text)``. The errors subclass the session's handled types (``Stopped`` = ``StopRequested``, ``Refused`` =
``ClickRefused``, ``Disarmed``, ``NeedsHuman`` = ``HumanNeeded``), so the session's ``except`` clauses catch them.

Every input event passes one gate (:meth:`Navigator._gate`), in this order, and a refusal raises before the backend
is called:

1. the STOP file (``game_data/traces/STOP`` by default, the live bot's file): present -> :class:`Stopped`;
2. the state is recognised: ``UNKNOWN`` never clicks (only the ``escape`` key of the UNKNOWN handling is sent);
3. ``(state, button)`` is a row of :data:`TRANSITIONS` (the allowlist: in ``SPECTATING`` only play / home / fast
   forward exist) and the click map has an entry for it whose template is not a denylisted one;
4. the click point is not inside any denylisted region (the play / matchmaking / purchase buttons of
   :data:`DENY_TEMPLATES`, from the click map and from the current detection) -> :class:`Refused`;
5. a popup is clicked only when the detector read its words and none is in :data:`FORBIDDEN_POPUP_WORDS`
   (except ``POPUP.no``, the declining answer);
6. pacing: at least ``min_click_gap_s`` (1 s) between clicks, randomised on top; more than ``max_clicks_per_match``
   (60) clicks outside list scrolling disarms (:class:`Disarmed`).

Interfaces from the sibling branch ``btv-screenstate`` are duck-typed so the merge needs no edit:

* the detector is an object with ``detect()`` / ``detect(frame)`` or a plain callable; with a ``frame`` parameter
  the navigator grabs the game window first (``grab`` argument, default ``screen.backends.QuartzCapture`` of
  ``find_game_window``). It returns a state name (``str``, or an enum whose ``.name`` is the state) or a detection
  object with ``state`` and optionally ``window`` (``WindowInfo``: ``x, y, w, h`` in points), ``denylist`` (rects in
  window points), ``words`` (the words read on the screen, a set or a ``{word: found}`` dict; ``None`` = not read)
  and ``screenshot`` (a saved path);
* the click map is the JSON schema of section 1b.1 (``{state: {button: {"x", "y", "w", "h", "template", ...}}}``
  in window points, ``x, y`` the top-left corner; the states may sit under a ``"states"`` key), as a mapping or as
  an object with ``to_dict()`` / ``as_dict()`` / ``data`` / ``states``; denylisted rects under a top-level or
  per-state ``denylist`` key in any nesting of lists / dicts. Indexed buttons (``row[2]``, ``tab[global]``) are
  looked up as that key directly, else as ``row`` -> list index / ``tab`` -> dict key.
"""

from __future__ import annotations

import inspect
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

from types import SimpleNamespace

from bloonsim.screen.backends import KEYCODES

try:  # the session's handled exception types (stdlib-only module; it imports this one lazily, so no cycle)
    from bloonsim.live import session as _S  # [archive 2026-11-07] was bloonsim.btv.session (bbeff39a)

    _StopBase, _RefuseBase, _DisarmBase, _HumanBase = (_S.StopRequested, _S.ClickRefused, _S.Disarmed,
                                                       _S.HumanNeeded)
except Exception:  # pragma: no cover - session absent
    _StopBase = _RefuseBase = _DisarmBase = _HumanBase = RuntimeError  # type: ignore[assignment,misc]

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STOP_FILE = ROOT / "game_data" / "traces" / "STOP"
DEFAULT_CALIB_DIR = ROOT / "screen_calibration" / "btv"
DEFAULT_LAYOUTS = DEFAULT_CALIB_DIR / "picker_layout.json"

UNKNOWN = "UNKNOWN"
STATES = ("MAIN_MENU", "LEADERBOARD", "PLAYER_STATS", "REPLAY_LIST", "SPECTATE_WAIT", "SPECTATING", "END_GAME",
          "POPUP", "NEWS", "DISCONNECT", "LOADING", "LOGIN")
#: the "BATTLES NEWS" panel the client opens by itself over the main menu (dry run 0, 2026-10-26): dismissed with
#: its plain back button wherever it appears (no popup-word gate: the button is the back icon, not an ok / buy)
NEWS = "NEWS"
#: states the navigator waits through after a click instead of judging the transition
TRANSIENT = frozenset({"LOADING"})
#: states only a human can resolve (credentials, the account open elsewhere): never clicked
HUMAN_STATES = frozenset({"LOGIN"})

_AFTER_POPUP = frozenset({"MAIN_MENU", "LEADERBOARD", "PLAYER_STATS", "REPLAY_LIST", "SPECTATING", "END_GAME",
                          "SPECTATE_WAIT"})
_LIST_OPENED = frozenset({"SPECTATE_WAIT", "SPECTATING", "LOADING"})
_LEFT_GAME = frozenset({"MAIN_MENU", "REPLAY_LIST"})

#: the allowlist of clicks: (state, button) -> the states the click may lead to. A button written ``row[]`` /
#: ``tab[]`` covers every index of that button. Nothing outside this table is ever clicked.
TRANSITIONS: dict[tuple[str, str], frozenset[str]] = {
    ("MAIN_MENU", "battles_tv"): frozenset({"REPLAY_LIST"}),
    ("MAIN_MENU", "leaderboards"): frozenset({"LEADERBOARD"}),
    ("LEADERBOARD", "tab[]"): frozenset({"LEADERBOARD"}),
    ("LEADERBOARD", "row[]"): frozenset({"PLAYER_STATS"}),
    ("LEADERBOARD", "back"): frozenset({"MAIN_MENU"}),
    ("PLAYER_STATS", "replays"): frozenset({"REPLAY_LIST"}),
    ("PLAYER_STATS", "back"): frozenset({"LEADERBOARD"}),
    ("REPLAY_LIST", "row[]"): _LIST_OPENED,
    ("REPLAY_LIST", "back"): frozenset({"MAIN_MENU", "PLAYER_STATS"}),
    ("REPLAY_LIST", "category[]"): frozenset({"REPLAY_LIST"}),
    ("REPLAY_LIST", "search_field"): frozenset({"REPLAY_LIST"}),
    ("SPECTATE_WAIT", "back"): frozenset({"REPLAY_LIST"}),
    ("SPECTATING", "home"): frozenset({"POPUP", "END_GAME"}) | _LEFT_GAME,
    ("SPECTATING", "play"): frozenset({"SPECTATING"}),
    ("SPECTATING", "fast_forward"): frozenset({"SPECTATING"}),
    ("END_GAME", "home"): _LEFT_GAME,
    ("END_GAME", "continue"): _LEFT_GAME,
    ("POPUP", "yes"): _AFTER_POPUP,
    ("POPUP", "ok"): _AFTER_POPUP,
    ("POPUP", "close"): _AFTER_POPUP,
    # the quit prompt's NO (dry run 1, 2026-10-27: escape on the main menu opens "Quit Bloons TD Battles? NO/YES")
    ("POPUP", "no"): _AFTER_POPUP,
    ("DISCONNECT", "ok"): frozenset({"MAIN_MENU", "REPLAY_LIST", "POPUP"}),
    ("NEWS", "back"): frozenset({"MAIN_MENU"}),
}
#: drags (list scrolling): exempt from the per-match click cap, still paced and gated
DRAGS: frozenset[tuple[str, str]] = frozenset({("LEADERBOARD", "scroll_down"), ("REPLAY_LIST", "scroll_down")})

#: templates whose every match is a denylisted region (play / matchmaking / purchase; ``UILayout/Main Menu/``);
#: a name ending in ``*`` is a prefix
DENY_TEMPLATES: tuple[str, ...] = ("play_button", "quick_play_button", "join_battle_button", "create_battle_button",
                                   "arena_button*", "assault_mode_button*", "buy_button*", "purchase_button*",
                                   "watch_ad_button*", "shop_button*", "store_button*")
#: a popup holding any of these words is never clicked (treated as UNKNOWN; design 1b.4, section 6 item 3)
FORBIDDEN_POPUP_WORDS: frozenset[str] = frozenset({"buy", "purchase", "ad", "ads", "advert", "advertisement",
                                                   "pay", "unlock", "shop", "store", "spend"})
#: margin (window points) around a denylisted rect that is refused too
DENY_MARGIN = 4.0
#: after a recovery escape, how long an UNKNOWN screen is re-detected (every ``poll_s``) before another escape may
#: be sent: the main menu animates in for ~2 s after leaving a screen, and an escape on it opens the game's quit
#: prompt (dry run 1, 2026-10-27)
RECOVER_SETTLE_S = 3.0
#: escapes per UNKNOWN recovery, the back of a failed transition included
MAX_RECOVERY_ESCAPES = 2
#: characters of a name -> key names (letters are typed unshifted: ``QuartzBackend.key`` lower-cases)
_CHAR_KEYS = {" ": "space", "-": "minus", ".": "period"}


# ------------------------------------------------------------------------------------------------------------------
# errors
# ------------------------------------------------------------------------------------------------------------------
class NavError(RuntimeError):
    """Base of every navigator stop; ``state`` is the last detected state when known."""

    def __init__(self, msg: str, state: str | None = None) -> None:
        super().__init__(msg)
        self.state = state


class Refused(NavError, _RefuseBase):
    """A safety rule refused an input event; nothing reached the backend (``session.ClickRefused``)."""


class Stopped(NavError, _StopBase):
    """The STOP file exists: no further event (``session.StopRequested``)."""


class Disarmed(NavError, _DisarmBase):
    """The rate cap was exceeded; the navigator posts nothing until a new one is built (``session.Disarmed``)."""


class NeedsHuman(NavError, _HumanBase):
    """A state only the user can resolve (``LOGIN``; section 6 item 2) (``session.HumanNeeded``)."""


class WrongState(NavError):
    """The screen is a recognised state other than the one the step needs; nothing was clicked."""


class TransitionFailed(NavError):
    """A transition did not happen after the retries and one back; ``state`` is where the screen is now."""


class QuitGame(NavError):
    """UNKNOWN persisted after one back: the session must quit the game (design 1b.4 / 1d)."""


#: failures :meth:`Navigator.click` / :meth:`Navigator.execute` report as ``False`` / ``[]`` (the session
#: re-detects and handles the screen); safety refusals are never swallowed
_SOFT = (WrongState, TransitionFailed, QuitGame)


# ------------------------------------------------------------------------------------------------------------------
# the duck-typed interfaces
# ------------------------------------------------------------------------------------------------------------------
class Backend(Protocol):
    def move(self, x: float, y: float) -> None: ...
    def click(self, x: float, y: float, button: str = "left") -> None: ...
    def down(self, x: float, y: float) -> None: ...
    def up(self, x: float, y: float) -> None: ...
    def key(self, name: str) -> None: ...


@dataclass(frozen=True, slots=True)
class Seen:
    """One detection, normalised."""

    state: str
    window: Any = None  # WindowInfo-like: x, y, w, h (points)
    denylist: tuple[tuple[float, float, float, float], ...] = ()
    words: frozenset[str] | None = None
    screenshot: str | None = None
    raw: Any = None


def state_name(s: Any) -> str:
    if s is None:
        return UNKNOWN
    if isinstance(s, str):
        return s.upper() if s else UNKNOWN
    name = getattr(s, "name", None)
    if isinstance(name, str):
        return name.upper()
    return str(s).upper()


def _words(w: Any) -> frozenset[str] | None:
    if w is None:
        return None
    if isinstance(w, Mapping):
        return frozenset(str(k).casefold() for k, v in w.items() if v)
    if isinstance(w, str):
        return frozenset(t.casefold() for t in w.split())
    return frozenset(str(t).casefold() for t in w)


def _win_view(w: Any) -> Any:
    """A window record with ``x / y / w / h`` (points). ``screen.geometry.WindowInfo`` (the live capture) spells
    them ``x_pt / y_pt / w_pt / h_pt``: dry run 1 on 2026-10-26 refused every click with "no window origin" until
    this view existed. Mappings and objects that already have ``x`` are returned as they are."""
    if w is None or isinstance(w, Mapping) or hasattr(w, "x"):
        return w
    if hasattr(w, "x_pt") and hasattr(w, "w_pt"):
        return SimpleNamespace(x=float(w.x_pt), y=float(w.y_pt), w=float(w.w_pt), h=float(w.h_pt),
                               backing_scale=float(getattr(w, "backing_scale", 1.0) or 1.0),
                               id=getattr(w, "window_id", None), raw=w)
    return w


def _as_seen(d: Any, window: Any = None) -> Seen:
    window = _win_view(window)
    if d is None or isinstance(d, str) or not hasattr(d, "state"):
        return Seen(state_name(d), window, raw=d)
    shot = getattr(d, "screenshot", None)
    win = _win_view(getattr(d, "window", None))
    return Seen(state_name(d.state), win if win is not None else window,
                tuple(_rects(getattr(d, "denylist", None))), _words(getattr(d, "words", None)),
                str(shot) if shot is not None else None, d)


def _rect(e: Any) -> tuple[float, float, float, float] | None:
    if isinstance(e, Mapping) and all(k in e for k in ("x", "y", "w", "h")):
        return float(e["x"]), float(e["y"]), float(e["w"]), float(e["h"])
    if isinstance(e, (tuple, list)) and len(e) == 4 and all(isinstance(v, (int, float)) for v in e):
        return float(e[0]), float(e[1]), float(e[2]), float(e[3])
    if all(hasattr(e, k) for k in ("x", "y", "w", "h")) and not isinstance(e, (str, bytes)):
        return float(e.x), float(e.y), float(e.w), float(e.h)
    return None


def _rects(obj: Any) -> Iterable[tuple[float, float, float, float]]:
    """Every rect inside ``obj`` (a rect, or lists / dicts of them at any depth)."""
    if obj is None:
        return
    r = _rect(obj)
    if r is not None:
        yield r
        return
    if isinstance(obj, Mapping):
        for v in obj.values():
            yield from _rects(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _rects(v)


def clickmap_dict(cm: Any) -> dict[str, Any]:
    """The click map as the JSON dict of design 1b.1 (states at the top level)."""
    if cm is None:
        return {}
    if isinstance(cm, Mapping):
        d = dict(cm)
    else:
        d = None
        for attr in ("to_dict", "as_dict", "to_json"):  # to_json: bloonsim.btv.clickmap.ClickMap (dry run 1, 2026-10-26)
            f = getattr(cm, attr, None)
            if callable(f):
                d = dict(f())
                break
        if d is None:
            data = getattr(cm, "data", None)
            states = getattr(cm, "states", None)
            if isinstance(data, Mapping):
                d = dict(data)
            elif isinstance(states, Mapping):
                d = {"states": dict(states)}
                for k in ("denylist", "window", "frame_size"):
                    if hasattr(cm, k):
                        d[k] = getattr(cm, k)
            else:
                raise TypeError(f"cannot read a click map from {type(cm).__name__}")
    st = d.get("states")
    if isinstance(st, Mapping):
        for k, v in st.items():
            d.setdefault(k, v)
    return _norm_windows(d)


def _norm_window(w: Any) -> Any:
    """``clickmap.WindowSize.to_json`` writes ``w_pt / h_pt`` (+ ``backing_scale``, ``x_pt``, ``y_pt``); the window
    check reads ``w / h``: both spellings are kept so neither reader misses the size."""
    if isinstance(w, Mapping) and "w" not in w and "w_pt" in w:
        out = dict(w)
        out["w"], out["h"] = w.get("w_pt"), w.get("h_pt")
        return out
    return w


def _norm_windows(d: dict[str, Any]) -> dict[str, Any]:
    if "window" in d:
        d["window"] = _norm_window(d["window"])
    for k, st in list(d.items()):
        if isinstance(st, Mapping) and k.isupper():
            d[k] = {b: ({**e, "window": _norm_window(e["window"])} if isinstance(e, Mapping) and "window" in e else e)
                    for b, e in st.items()}
    return d


def denied_template(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    n = name.casefold()
    for t in DENY_TEMPLATES:
        if t.endswith("*") and n.startswith(t[:-1]):
            return True
        if n == t or n.startswith(t + "."):
            return True
    return False


_INDEXED = re.compile(r"^([a-z_]+)\[([^\]]*)\]$")


def _table_key(state: str, button: str) -> tuple[str, str]:
    m = _INDEXED.match(button)
    return (state, f"{m.group(1)}[]") if m else (state, button)


def text_keys(text: str) -> list[str]:
    """The key names that type ``text``: letters (lower-cased: typed unshifted), digits, space, ``-``, ``.``.
    Raises ``ValueError`` for any other character (``_`` needs shift: not typeable) before anything is sent."""
    out = []
    for ch in str(text):
        k = _CHAR_KEYS.get(ch, ch.lower())
        if (len(k) == 1 and not (k.isascii() and k.isalnum())) or k not in KEYCODES:
            raise ValueError(f"cannot type {ch!r} in {text!r}: no key code (letters, digits, space, - and . only)")
        out.append(k)
    return out


def _needs_arg(fn: Callable[..., Any]) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    return any(p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
               for p in sig.parameters.values())


class _WindowGrab:
    """Default frame source: the game window (``find_game_window``, then ``QuartzCapture.grab``). When the captured
    window is gone (a relaunch opens a new window with a new id) the window is looked up once more; no game window
    at all raises ``RuntimeError("... not on screen")``, which the session reads as the window being closed. After
    :meth:`aim` (the session, after every launch) only the launched pid's windows are looked up; without a pid the
    owner-name match applies (never the title)."""

    def __init__(self, pid: int | None = None) -> None:
        self.cap: Any = None
        self.pid = pid

    def aim(self, pid: int | None) -> bool:
        if pid != self.pid:
            self.pid, self.cap = pid, None  # a relaunch: the old window id belongs to the old process
        return True

    def __call__(self) -> Any:
        from bloonsim.screen import backends as B

        if self.cap is not None:
            try:
                return self.cap.grab()
            except RuntimeError as exc:
                if "not on screen" not in str(exc):
                    raise
                self.cap = None
        w = B.find_game_window(pid=self.pid) if self.pid is not None else B.find_game_window()
        if w is None:
            raise RuntimeError("the game window is not on screen")
        self.cap = B.QuartzCapture(w["id"])
        return self.cap.grab()


@dataclass(frozen=True, slots=True)
class Performed:
    """What :meth:`Navigator.perform` did: the state the screen is on, the action, the row clicked (if any) and
    ``done`` (``NoneAvailable``: the session ends)."""

    state: str
    action: Any
    row: int | None = None
    done: bool = False


class ListScroller:
    """``picker.ListScroller`` over the navigator: ``grab()`` asserts the list's state and returns a fresh frame;
    ``scroll()`` is one guarded drag of ``<state>.scroll_down``."""

    def __init__(self, nav: "Navigator", state: str = "LEADERBOARD") -> None:
        self.nav, self.state = nav, state

    def grab(self) -> Any:
        s = self.nav.observe()
        if s.state != self.state:
            raise WrongState(f"reading {self.state}, the screen is {s.state}", s.state)
        return self.nav.frame(fresh=False)

    def scroll(self) -> None:
        self.nav.scroll(self.state)


def _action_fields(a: Any) -> dict[str, Any]:
    out = {}
    for k in ("name", "rank", "screen", "row", "category", "index", "reason"):
        v = getattr(a, k, None)
        if isinstance(v, (str, int, float)):
            out[k] = v
    return out


# ------------------------------------------------------------------------------------------------------------------
# the navigator
# ------------------------------------------------------------------------------------------------------------------
class Navigator:
    #: the states, the click allowlist and the drags the gate checks (class attributes so a navigator over other
    #: screens, ``bloonsim.live.lobby.LobbyNavigator``, brings its own tables; the Battles TV ones by default)
    states: tuple[str, ...] = STATES
    transitions: Mapping[tuple[str, str], frozenset[str]] = TRANSITIONS
    drags: frozenset[tuple[str, str]] = DRAGS

    def __init__(self, detector: Any, clickmap: Any, backend: Backend, log: Any = None, *,
                 stop_file: Path | str = DEFAULT_STOP_FILE, grab: Callable[[], Any] | None = None,
                 layouts: Mapping[str, Any] | str | Path | None = DEFAULT_LAYOUTS,
                 calib_dir: Path | str | None = DEFAULT_CALIB_DIR, reader: Any = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 rng: random.Random | None = None, tries: int = 3, settle_s: float = 0.3, loading_s: float = 20.0,
                 poll_s: float = 0.5, min_click_gap_s: float = 1.0, click_jitter_s: float = 0.6,
                 key_gap_s: float = 0.12, max_clicks_per_match: int = 60, origin: tuple[float, float] | None = None,
                 window_tol: float = 1.0, board: str = "global",
                 recover_settle_s: float = RECOVER_SETTLE_S) -> None:
        self.detector = detector
        self.cm = clickmap_dict(clickmap)
        self.backend = backend
        self._log = log
        self.stop_file = Path(stop_file)
        self._grab = grab
        self._layouts_src = layouts
        self._layouts: dict[str, Any] | None = None
        self.calib_dir = Path(calib_dir) if calib_dir is not None else None
        self.reader = reader
        self.clock, self.sleep = clock, sleep
        self.rng = rng if rng is not None else random.Random()
        self.tries, self.settle_s, self.loading_s, self.poll_s = tries, settle_s, loading_s, poll_s
        self.recover_settle_s = recover_settle_s
        self.min_click_gap_s, self.click_jitter_s, self.key_gap_s = min_click_gap_s, click_jitter_s, key_gap_s
        self.max_clicks_per_match = max_clicks_per_match
        self.origin = origin
        self.window_tol = window_tol
        self.board = board
        self.events: list[dict] = []
        self.clicks_this_match = 0
        self.disarmed: str | None = None
        self._last_click = -1e18
        self._last_action: Any = None
        self._frame: Any = None
        self._window: Any = None
        self._shots = 0
        #: why the last :meth:`execute` failed (``{"kind": "untypeable_name" | "navigation", "why", "state"}``),
        #: None when it succeeded: ``[]`` alone cannot tell a failed navigation from a search that found nothing
        self.last_failure: dict[str, Any] | None = None
        #: the launched game's pid (:meth:`aim`): frames only from its windows
        self.pid: int | None = None

    # ---- log ----
    def _ev(self, ev: str, **kw: Any) -> None:
        row = {"ev": ev, "t": round(self.clock(), 3), **kw}
        self.events.append(row)
        if self._log is None:
            return
        if hasattr(self._log, "row"):  # session.SessionLog
            self._log.row(f"nav_{ev}", **kw)
        elif callable(self._log):
            self._log(row)

    # ---- frames and detection ----
    def aim(self, pid: int | None) -> bool:
        """Frames only from the launched game's windows (``pid``; the session calls this after every launch). The
        default grab takes it; a grab given by the caller takes it when it has an ``aim`` (else False)."""
        self.pid = pid
        if self._grab is None:
            self._grab = _WindowGrab(pid)
            return True
        fn = getattr(self._grab, "aim", None)
        return bool(fn(pid)) if callable(fn) else False

    def frame(self, *, fresh: bool = True) -> Any:
        """The current game-window frame (``fresh=False``: the one the last detection used, if any)."""
        if fresh or self._frame is None:
            if self._grab is None:
                self._grab = _WindowGrab(self.pid)
            g = self._grab()
            if isinstance(g, tuple) and len(g) == 2:
                self._frame, self._window = g
            else:
                self._frame = g
        return self._frame

    def observe(self) -> Seen:
        """One detection (stop file first), normalised."""
        self.check_stop()
        det = self.detector
        fn = det.detect if hasattr(det, "detect") else det
        if _needs_arg(fn):
            d = fn(self.frame())
        else:
            self._frame = None
            d = fn()
        s = _as_seen(d, self._window)
        self._ev("detect", state=s.state, **({"screenshot": s.screenshot} if s.screenshot else {}))
        return s

    def detect(self) -> str:
        """The current state name (``session.NavigatorLike``)."""
        return self.observe().state

    def check_stop(self) -> None:
        if self.stop_file.exists():
            self._ev("stop", file=str(self.stop_file))
            raise Stopped(f"stop file {self.stop_file} present")

    def begin_match(self) -> None:
        """Resets the per-match click count (once per picked match)."""
        self.clicks_this_match = 0

    reset_match = begin_match

    def screenshot(self, tag: str) -> str | None:
        """Saves the current frame under ``<calib_dir>/shots/<n>_<tag>.png`` (the detector's own ``screenshot``
        when it has one); None when no frame can be had."""
        self.check_stop()
        if hasattr(self.detector, "screenshot"):
            try:
                return str(self.detector.screenshot(tag))
            except TypeError:
                return str(self.detector.screenshot())
        try:
            fr = self.frame()
        except Exception as exc:  # no window: the screenshot is informative only
            self._ev("screenshot_failed", tag=tag, why=repr(exc))
            return None
        if self.calib_dir is None:
            return None
        from bloonsim.screen.imaging import save_png

        self._shots += 1
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(tag))[:60]
        p = self.calib_dir / "shots" / f"{time.strftime('%Y%m%d_%H%M%S')}_{self._shots:04d}_{safe}.png"
        p.parent.mkdir(parents=True, exist_ok=True)
        save_png(str(p), fr)
        return str(p)

    # ---- click map ----
    def entry(self, state: str, button: str) -> Mapping[str, Any] | None:
        st = self.cm.get(state)
        if not isinstance(st, Mapping):
            return None
        e = st.get(button)
        if e is None:
            m = _INDEXED.match(button)
            if m:
                base = st.get(m.group(1))
                idx = m.group(2)
                if isinstance(base, list) and idx.isdigit() and int(idx) < len(base):
                    e = base[int(idx)]
                elif isinstance(base, Mapping):
                    e = base.get(idx)
        return e if isinstance(e, Mapping) and _rect(e) is not None else None

    def deny_rects(self, state: str, seen: Seen | None = None) -> list[tuple[float, float, float, float]]:
        out = list(_rects(self.cm.get("denylist")))
        st = self.cm.get(state)
        if isinstance(st, Mapping):
            out += list(_rects(st.get("denylist")))
            for name, e in st.items():  # an entry discovered on a denylisted template is a denylisted region
                if name != "denylist" and isinstance(e, Mapping) and denied_template(e.get("template")):
                    r = _rect(e)
                    if r is not None:
                        out.append(r)
        if seen is not None:
            out += list(seen.denylist)
        return out

    def _origin(self, seen: Seen) -> tuple[float, float]:
        w = seen.window
        if w is not None and hasattr(w, "x") and hasattr(w, "y"):
            return float(w.x), float(w.y)
        if self.origin is not None:
            return float(self.origin[0]), float(self.origin[1])
        raise self._refuse("no window origin (the detection has no window and no origin was given)", seen.state,
                           "?")

    def _check_window(self, seen: Seen, e: Mapping[str, Any]) -> None:
        w = seen.window
        want = e.get("window", self.cm.get("window"))
        if w is None or want is None or not hasattr(w, "w"):
            return
        if isinstance(want, Mapping):
            ww, wh = want.get("w"), want.get("h")
        elif isinstance(want, (list, tuple)) and len(want) >= 2:
            ww, wh = want[-2], want[-1]  # [w, h] or [x, y, w, h]
        else:
            return
        if ww is None or wh is None:
            return
        if abs(float(w.w) - float(ww)) > self.window_tol or abs(float(w.h) - float(wh)) > self.window_tol:
            raise self._refuse(f"window is {w.w}x{w.h} points, the click map was discovered at {ww}x{wh}",
                               seen.state, "?")

    # ---- the gate ----
    def _gate(self, seen: Seen, button: str, *, drag: bool = False) -> tuple[float, float, tuple]:
        """Every check before a click / drag on ``button`` of ``seen.state``; returns the backend's point of the
        centre and its window-point rect. Raises before the backend is touched. The backend's point is the window
        point itself when the backend takes window points (``coords == "window"``: the in-process input, design
        1g; no window origin is needed), else the screen point (window origin + window point)."""
        self.check_stop()
        if self.disarmed:
            raise Disarmed(f"disarmed: {self.disarmed}", seen.state)
        st = seen.state
        if st == UNKNOWN or st not in self.states:
            raise self._refuse(f"state {st} is not recognised: no click", st, button)
        if st in HUMAN_STATES:
            raise self._refuse(f"state {st} needs the user: no click", st, button)
        if drag:
            if (st, button) not in self.drags:
                raise self._refuse(f"drag {button} is not allowed in {st}", st, button)
        elif _table_key(st, button) not in self.transitions:
            raise self._refuse(f"click {button} is not allowed in {st}", st, button)
        e = self.entry(st, button)
        if e is None:
            raise self._refuse(f"the click map has no {st}.{button}", st, button)
        if denied_template(e.get("template")):
            raise self._refuse(f"{st}.{button} was discovered on denylisted template {e.get('template')}", st,
                               button)
        self._check_window(seen, e)
        # POPUP.no is exempt (coordinator decision 2026-10-27, like NEWS.back): "NO" is always the declining answer,
        # it cannot spend, buy, join or quit; yes / ok / close stay behind the popup-word rule
        if st == "POPUP" and button != "no":
            words = seen.words
            if words is None:
                raise self._refuse("popup words were not read: treated as UNKNOWN", st, button)
            bad = sorted(words & FORBIDDEN_POPUP_WORDS)
            if bad:
                raise self._refuse(f"popup holds {bad}: treated as UNKNOWN", st, button)
        x, y, w, h = _rect(e)  # type: ignore[misc]
        cx, cy = x + w / 2.0, y + h / 2.0
        pts = [(cx, cy)]
        if drag:
            pts += [(cx, y + 0.8 * h), (cx, y + 0.2 * h)]
        for px, py in pts:
            for dx, dy, dw, dh in self.deny_rects(st, seen):
                m = DENY_MARGIN
                if dx - m <= px <= dx + dw + m and dy - m <= py <= dy + dh + m:
                    raise self._refuse(f"{st}.{button} at ({px:.1f}, {py:.1f}) is inside a denylisted region "
                                       f"({dx:.0f}, {dy:.0f}, {dw:.0f}, {dh:.0f})", st, button)
        if self.window_coords:
            return cx, cy, (x, y, w, h)
        ox, oy = self._origin(seen)
        return ox + cx, oy + cy, (x, y, w, h)

    @property
    def window_coords(self) -> bool:
        """The backend takes the click map's window points (``coords == "window"``) instead of screen points."""
        return getattr(self.backend, "coords", "screen") == "window"

    def _refuse(self, why: str, state: str, button: str) -> Refused:
        self._ev("refused", state=state, button=button, why=why)
        return Refused(why, state)

    def _pace(self) -> None:
        gap = self.min_click_gap_s + self.rng.uniform(0.0, self.click_jitter_s)
        wait = self._last_click + gap - self.clock()
        if wait > 0:
            self.sleep(wait)
        if self.clock() - self._last_click < self.min_click_gap_s - 1e-6:
            self.disarmed = f"click rate above 1 per {self.min_click_gap_s:g} s"
            self._ev("disarmed", why=self.disarmed)
            raise Disarmed(self.disarmed)

    def _click(self, seen: Seen, button: str) -> None:
        """One guarded click on ``button`` of the state in ``seen`` (a fresh detection)."""
        sx, sy, rect = self._gate(seen, button)
        if self.clicks_this_match >= self.max_clicks_per_match:
            self.disarmed = f"more than {self.max_clicks_per_match} clicks in one match"
            self._ev("disarmed", why=self.disarmed)
            raise Disarmed(self.disarmed, seen.state)
        self._pace()
        self.check_stop()
        self.backend.click(sx, sy)
        self._last_click = self.clock()
        self.clicks_this_match += 1
        self._ev("click", state=seen.state, button=button, x=round(sx, 1), y=round(sy, 1), rect=rect)

    def drag(self, seen: Seen, button: str = "scroll_down") -> None:
        """Scroll a list: press at 80 % of the area's height, move to 20 %, release (not counted in the cap)."""
        sx, sy, (x, y, w, h) = self._gate(seen, button, drag=True)
        oy = sy - (y + h / 2.0)
        y0, y1 = oy + y + 0.8 * h, oy + y + 0.2 * h
        self._pace()
        self.check_stop()
        self.backend.move(sx, y0)
        self.backend.down(sx, y0)
        for k in range(1, 5):
            self.sleep(0.05)
            self.backend.move(sx, y0 + (y1 - y0) * k / 4)
        self.backend.up(sx, y1)
        self._last_click = self.clock()
        self._ev("drag", state=seen.state, button=button, x=round(sx, 1), y0=round(y0, 1), y1=round(y1, 1))

    def key(self, name: str, *, state: str | None = None) -> None:
        """One key (stop file and disarm checked first; a name outside ``KEYCODES`` raises before any event)."""
        self.check_stop()
        if self.disarmed:
            raise Disarmed(f"disarmed: {self.disarmed}", state)
        if name.lower() not in KEYCODES:
            raise ValueError(f"no key code for {name!r}")
        self.sleep(self.key_gap_s + self.rng.uniform(0.0, self.key_gap_s))
        self.check_stop()
        self.backend.key(name)
        self._ev("key", key=name, **({"state": state} if state else {}))

    @staticmethod
    def can_type(text: str) -> bool:
        """True when every character of ``text`` has a key code (:func:`text_keys` would not raise)."""
        try:
            text_keys(text)
        except ValueError:
            return False
        return True

    def type_text(self, text: str) -> None:
        """Types ``text`` (no click, no return): every character is checked before the first key."""
        keys = text_keys(text)
        for k in keys:
            self.key(k)

    def back(self) -> None:
        """Escape once (the session's ``UNKNOWN`` handling), then re-detect through the recovery settle window
        (:meth:`_await_known`) so the session's next detection does not catch a menu still animating in."""
        self.key("escape")
        self._await_known()

    def click(self, state: str, button: str) -> bool:
        """The session's click: one guarded transition ``state --button-->`` (``scroll_down``: one drag) with the
        retries of :meth:`go`. ``True`` when the expected state was reached; ``False`` when the screen was not
        ``state`` (nothing clicked) or the transition failed (one back done; the session re-detects). Safety
        refusals, the stop file, the rate cap and ``LOGIN`` raise. A screen that is not ``state`` (``UNKNOWN``
        included) sends nothing at all: the session runs its own UNKNOWN handling."""
        try:
            s = self.observe()
            if s.state == NEWS and state != NEWS:
                s = self._clear_news(s)
            if s.state in HUMAN_STATES:
                raise NeedsHuman(f"{s.state} needs the user", s.state)
            if s.state != state or s.state == UNKNOWN:
                raise WrongState(f"expected {state} before {button}, the screen is {s.state}", s.state)
            if button == "scroll_down":
                self.drag(s, button)
                return True
            self.go(state, button, seen=s)
            return True
        except _SOFT as exc:
            self._ev("click_failed", state=state, button=button, why=str(exc), now=exc.state)
            return False

    # ---- transitions ----
    def _settle(self) -> Seen:
        self.sleep(self.settle_s)
        s = self.observe()
        t0 = self.clock()
        while s.state in TRANSIENT and self.clock() - t0 < self.loading_s:
            self.sleep(self.poll_s)
            s = self.observe()
        return s

    def go(self, source: str, button: str, expect: Iterable[str] | None = None, *,
           seen: Seen | None = None) -> str:
        """``source --button--> expect``: detect, assert ``source``, click once, wait, re-detect; up to ``tries``
        clicks while the screen stays on ``source``; then one back and the UNKNOWN handling. Returns the reached
        state or raises."""
        exp = frozenset(expect) if expect is not None else self.transitions.get(_table_key(source, button),
                                                                                 frozenset())
        s = seen if seen is not None else self.observe()
        if s.state == NEWS and source != NEWS:
            s = self._clear_news(s)
        if s.state == UNKNOWN:
            st = self.handle_unknown(f"before {source}.{button}", s)
            raise TransitionFailed(f"UNKNOWN before {source}.{button}; recovered to {st}", st)
        if s.state in HUMAN_STATES:
            raise NeedsHuman(f"{s.state} needs the user", s.state)
        if s.state != source:
            self._ev("wrong_state", want=source, got=s.state, button=button)
            raise WrongState(f"expected {source} before {button}, the screen is {s.state}", s.state)
        same = source in exp
        for attempt in range(1, self.tries + 1):
            self._click(s, button)
            s = self._settle()
            if s.state in HUMAN_STATES:
                raise NeedsHuman(f"{s.state} after {source}.{button}", s.state)
            if s.state in exp:
                self._ev("transition", src=source, button=button, dst=s.state, attempt=attempt)
                return s.state
            if same or s.state != source:
                break
        return self._failed(source, button, exp, s)

    def _failed(self, source: str, button: str, exp: frozenset[str], s: Seen) -> str:
        """Screenshot of what the click opened, one back, re-detect through the recovery settle window; UNKNOWN ->
        :meth:`handle_unknown` (an escape back counts towards its :data:`MAX_RECOVERY_ESCAPES`). Always raises
        (``TransitionFailed`` with the state the screen is on, or ``QuitGame``): the caller re-plans from there."""
        shot = s.screenshot if s.screenshot else self._safe_screenshot("transition_failed")
        self._ev("transition_failed", src=source, button=button, want=sorted(exp), got=s.state,
                 **({"screenshot": shot} if shot else {}))
        via = self._back(s)
        s = self._await_known()
        escapes = 1 if via == "escape" else 0
        if s.state == UNKNOWN:
            st = self.handle_unknown(f"after {source}.{button} failed", s, escapes_sent=escapes)
            raise TransitionFailed(f"{source}.{button} failed; recovered to {st}", st)
        if escapes:
            self._ev("recovered", state=s.state, via="escape", escapes=escapes)
        raise TransitionFailed(f"{source}.{button} did not reach {sorted(exp)}; after one back the screen is "
                               f"{s.state}", s.state)

    def _back(self, s: Seen) -> str:
        """One back: the state's ``back`` button when it is allowed and mapped (returns ``"click"``), else the
        escape key (``"escape"``)."""
        if (s.state, "back") in self.transitions and self.entry(s.state, "back") is not None:
            try:
                self._click(s, "back")
                return "click"
            except Refused:
                pass
        self.key("escape", state=s.state)
        return "escape"

    def _safe_screenshot(self, tag: str) -> str | None:
        """:meth:`screenshot` that never stops the handling (the stop file still does)."""
        try:
            return self.screenshot(tag)
        except Stopped:
            raise
        except Exception as exc:  # a failed screenshot must not stop the handling
            return f"screenshot failed: {exc!r}"

    def _await_known(self) -> Seen:
        """After a recovery back: re-detect every ``poll_s`` until a known state appears, for at most
        ``recover_settle_s`` while the screen is UNKNOWN (a menu still animating in after an escape) and
        ``loading_s`` while it is LOADING. Dry run 1 (2026-10-27): a second escape 1.4 s after the first hit the
        main menu mid-slide and opened the game's quit prompt."""
        s = self._settle()
        t0 = self.clock()
        while ((s.state == UNKNOWN and self.clock() - t0 < self.recover_settle_s) or
               (s.state in TRANSIENT and self.clock() - t0 < self.loading_s)):
            self.sleep(self.poll_s)
            s = self.observe()
        return s

    def handle_unknown(self, why: str, s: Seen, *, escapes_sent: int = 0) -> str:
        """UNKNOWN: screenshot, no click; escape, then re-detect through the settle window (:meth:`_await_known`)
        and stop at the first known state; only a screen still UNKNOWN at the end of the window gets another
        escape, at most :data:`MAX_RECOVERY_ESCAPES` per recovery (``escapes_sent`` already spent by the caller's
        back); still UNKNOWN -> :class:`QuitGame`. A known state after an escape is logged ``recovered`` with
        ``via: "escape"`` (a POPUP included: the caller's POPUP handling decides what to do with it)."""
        shot = s.screenshot if s.screenshot is not None else self._safe_screenshot("unknown")
        self._ev("unknown", why=why, screenshot=shot)
        n = escapes_sent
        s2 = s
        while n < MAX_RECOVERY_ESCAPES:
            self.key("escape", state=UNKNOWN)
            n += 1
            s2 = self._await_known()
            if s2.state != UNKNOWN:
                break
        if s2.state == UNKNOWN:
            self._ev("quit_game", why=why, escapes=n)
            raise QuitGame(f"UNKNOWN persisted ({why})", UNKNOWN)
        if s2.state in HUMAN_STATES:
            raise NeedsHuman(f"{s2.state} after UNKNOWN", s2.state)
        self._ev("recovered", state=s2.state, via="escape", escapes=n)
        return s2.state

    def wait_for(self, states: Iterable[str], timeout_s: float, *, through: Iterable[str] = ()) -> str:
        """Polls (no click) until the screen is one of ``states``; ``through`` (and ``LOADING``) are waited
        through; another state or the timeout raises."""
        want, ok = frozenset(states), frozenset(through) | TRANSIENT
        t0 = self.clock()
        while True:
            s = self.observe()
            if s.state in want:
                return s.state
            if s.state in HUMAN_STATES:
                raise NeedsHuman(f"{s.state} while waiting for {sorted(want)}", s.state)
            if s.state == UNKNOWN:
                st = self.handle_unknown(f"while waiting for {sorted(want)}", s)
                if st in want:
                    return st
                raise TransitionFailed(f"UNKNOWN while waiting for {sorted(want)}; recovered to {st}", st)
            if s.state not in ok:
                raise WrongState(f"waiting for {sorted(want)}, the screen is {s.state}", s.state)
            if self.clock() - t0 >= timeout_s:
                raise TransitionFailed(f"{sorted(want)} not reached in {timeout_s:g} s", s.state)
            self.sleep(self.poll_s)

    # ---- routes (design 1b.4 / 1c) ----
    def open_leaderboard(self, board: str = "global") -> str:
        """``MAIN_MENU --leaderboards--> LEADERBOARD``, then the board's tab (step A)."""
        self.go("MAIN_MENU", "leaderboards")
        return self.go("LEADERBOARD", f"tab[{board}]")

    def scroll(self, state: str = "LEADERBOARD") -> None:
        s = self.observe()
        if s.state != state:
            raise WrongState(f"scroll needs {state}, the screen is {s.state}", s.state)
        self.drag(s, "scroll_down")

    def leaderboard_back(self) -> str:
        return self.go("LEADERBOARD", "back", {"MAIN_MENU"})

    def open_battles_tv(self) -> str:
        return self.go("MAIN_MENU", "battles_tv")

    def search(self, name: str, *, clear: int = 24) -> str:
        """B1: click the search field, clear it, type ``name``, ``return``; the list is re-detected. A character
        without a key code raises before any event."""
        keys = text_keys(name)
        s = self.observe()
        if s.state != "REPLAY_LIST":
            raise WrongState(f"search needs REPLAY_LIST, the screen is {s.state}", s.state)
        self._click(s, "search_field")
        for _ in range(clear):
            self.key("backspace", state="REPLAY_LIST")
        for k in keys:
            self.key(k, state="REPLAY_LIST")
        self.key("return", state="REPLAY_LIST")
        s = self._settle()
        if s.state != "REPLAY_LIST":
            return self._failed("REPLAY_LIST", "search_field", frozenset({"REPLAY_LIST"}), s)
        self._ev("searched", name=name)
        return s.state

    def open_row(self, i: int, state: str = "REPLAY_LIST") -> str:
        """``REPLAY_LIST --row[i]--> SPECTATE_WAIT|SPECTATING`` or ``LEADERBOARD --row[i]--> PLAYER_STATS``."""
        return self.go(state, f"row[{int(i)}]")

    def stats_replays(self) -> str:
        """B2: ``PLAYER_STATS --replays--> REPLAY_LIST`` (that player's replays)."""
        return self.go("PLAYER_STATS", "replays")

    def wait_spectating(self, timeout_s: float = 90.0) -> str:
        return self.wait_for({"SPECTATING"}, timeout_s, through={"SPECTATE_WAIT"})

    def click_play(self) -> str:
        """A paused replay (the session saw ``play_icon``): one click on play."""
        return self.go("SPECTATING", "play")

    def fast_forward(self) -> str:
        return self.go("SPECTATING", "fast_forward")

    def dismiss_news(self, *, seen: Seen | None = None) -> str:
        """``NEWS --back--> MAIN_MENU``: the news panel the client opens over the main menu (one guarded click; the
        denylist and the click cap apply as to every click)."""
        return self.go(NEWS, "back", seen=seen)

    def _clear_news(self, s: Seen) -> Seen:
        """The news panel covers the screen a step needs: dismiss it once, then re-detect (a failed dismissal
        leaves the screen as it is; the caller judges the state it finds)."""
        try:
            self.dismiss_news(seen=s)
        except (TransitionFailed, WrongState) as exc:
            self._ev("news_not_dismissed", why=str(exc))
        return self.observe()

    def dismiss_popup(self, button: str = "ok") -> str:
        """``ok|close|no|yes`` of a popup whose words were read and hold no purchase / ad word."""
        return self.go("POPUP", button)

    def popup_dismiss_button(self) -> str:
        """The button that leaves a popup without agreeing to it: ``close``, else ``no`` (the quit prompt's NO;
        its ``ok`` / ``yes`` is the tick that quits the game), else ``ok``; the first the click map has (``close``
        when none, which the gate then refuses)."""
        for b in ("close", "no", "ok"):
            if self.entry("POPUP", b) is not None:
                return b
        return "close"

    def quit_spectating(self) -> str:
        """``SPECTATING --home--> POPUP --yes-->`` (or straight to the post-match / list / menu)."""
        st = self.go("SPECTATING", "home")
        if st == "POPUP":
            st = self.go("POPUP", "yes")
        return st

    def leave_end_game(self) -> str:
        """``END_GAME --home-->`` the menu or the list (``continue`` when the map has no home)."""
        return self.go("END_GAME", "home" if self.entry("END_GAME", "home") is not None else "continue")

    def ensure_replay_list(self) -> str:
        """The Battles TV list from wherever the screen is (stays when already there)."""
        s = self.observe()
        if s.state == "REPLAY_LIST":
            return s.state
        if s.state != "MAIN_MENU":
            self.to_main_menu()
        return self.open_battles_tv()

    def ensure_leaderboard(self, board: str = "global") -> str:
        """The board's tab at the top of the list: always entered fresh from ``MAIN_MENU`` so the scroll position
        is the one step A read (``T100Entry.screen`` counts drags from the top)."""
        s = self.observe()
        if s.state != "MAIN_MENU":
            self.to_main_menu()
        return self.open_leaderboard(board)

    def to_main_menu(self, max_steps: int = 6) -> str:
        """Back / home until ``MAIN_MENU`` from any recognised state (bounded)."""
        for _ in range(max_steps):
            s = self.observe()
            if s.state == "MAIN_MENU":
                return s.state
            if s.state == UNKNOWN:
                self.handle_unknown("on the way to MAIN_MENU", s)
                continue
            if s.state in HUMAN_STATES:
                raise NeedsHuman(f"{s.state} on the way to MAIN_MENU", s.state)
            try:
                if s.state == "SPECTATING":
                    self.quit_spectating()
                elif s.state == "END_GAME":
                    self.leave_end_game()
                elif s.state == "POPUP":
                    self.dismiss_popup(self.popup_dismiss_button())
                elif s.state == NEWS:
                    self.dismiss_news(seen=s)
                elif s.state == "DISCONNECT":
                    self.go("DISCONNECT", "ok", seen=s)
                elif s.state in TRANSIENT or (s.state == "SPECTATE_WAIT" and self.entry(s.state, "back") is None):
                    self.sleep(self.poll_s)
                else:
                    self.go(s.state, "back", seen=s)
            except (TransitionFailed, WrongState):
                continue  # re-detect and go on from wherever the screen is now
        s = self.observe()
        if s.state != "MAIN_MENU":
            raise TransitionFailed(f"MAIN_MENU not reached in {max_steps} steps", s.state)
        return s.state

    # ---- the picker's seam (bloonsim.btv.picker, design 1c; session.PickerAdapter) ----
    def layouts(self) -> dict[str, Any]:
        """The picker's list layouts (``{"leaderboard": ListLayout, "replay_list": ListLayout}``), from the D2-fitted
        ``picker_layout.json`` or as given; {} when there is none yet."""
        if self._layouts is None:
            src = self._layouts_src
            if isinstance(src, Mapping):
                self._layouts = dict(src)
            elif src is not None and Path(src).is_file():
                from bloonsim.btv.picker import load_layouts

                self._layouts = load_layouts(src)
            else:
                self._layouts = {}
        return self._layouts

    def list_scroller(self, state: str = "LEADERBOARD") -> ListScroller:
        """The picker's duck-typed ``ListScroller`` (``grab()`` / ``scroll()``) over ``state``'s list."""
        return ListScroller(self, state)

    def read_leaderboard(self, board: str | None = None, *, scan: Callable[..., Any] | None = None,
                         **kw: Any) -> Any:
        """Step A: ``MAIN_MENU -> LEADERBOARD`` (board tab), ``picker.scan_leaderboard`` over a
        :class:`ListScroller`, back to ``MAIN_MENU``; saves ``t100_<board>_<date>.json`` in ``calib_dir`` and
        returns the ``T100Board``. None (nothing recorded) when no leaderboard layout exists yet (before D2)."""
        board = board or self.board
        lay = self.layouts().get("leaderboard")
        if lay is None:
            self._ev("no_layout", list="leaderboard")
            return None
        if scan is None:
            from bloonsim.btv.picker import scan_leaderboard as scan
        self.ensure_leaderboard(board)
        if self.reader is not None:
            kw.setdefault("reader", self.reader)
        b = scan(self.list_scroller("LEADERBOARD"), lay, board, **kw)
        self.leaderboard_back()
        if b is not None and self.calib_dir is not None and hasattr(b, "save"):
            p = b.save(self.calib_dir)
            self._ev("board_saved", board=board, path=str(p), entries=len(getattr(b, "entries", {}) or {}))
        return b

    def read_rows(self, state: str = "REPLAY_LIST") -> list[Any]:
        """The replay rows on screen (``picker.read_replay_rows`` on a fresh frame); [] without a layout."""
        lay = self.layouts().get("replay_list")
        if lay is None:
            self._ev("no_layout", list="replay_list")
            return []
        s = self.observe()
        if s.state != state:
            raise WrongState(f"reading {state}, the screen is {s.state}", s.state)
        from bloonsim.btv.picker import read_replay_rows

        return list(read_replay_rows(self.frame(fresh=False), lay, self.reader))

    def execute(self, action: Any, *, picker: Any = None) -> list[Any] | None:
        """``PickerAdapter``'s seam: :meth:`perform` the action, then the replay rows the list now shows
        (``SearchName`` / ``OpenStats`` / ``ScanList`` / ``Scroll``) or None (``OpenRow`` / ``NextPlayer`` /
        ``NoneAvailable``). A navigation failure (or a name with an untypeable character) is logged and gives []
        (None for ``OpenRow``, whose failure releases the pick through ``picker``) with :attr:`last_failure` set
        (``kind`` ``untypeable_name`` or ``navigation``), so the caller does not count it as an empty search; on
        success :attr:`last_failure` is None. Safety refusals raise."""
        from bloonsim.btv import picker as P

        lists = (P.SearchName, P.OpenStats, P.ScanList, P.Scroll)
        self.last_failure = None
        try:
            self.perform(action, picker=picker)
            if isinstance(action, lists):
                return self.read_rows("REPLAY_LIST")
            return None
        except (*_SOFT, ValueError) as exc:
            kind = "untypeable_name" if isinstance(exc, ValueError) and isinstance(action, P.SearchName) \
                else "navigation"
            self.last_failure = {"kind": kind, "why": str(exc), "state": getattr(exc, "state", None)}
            self._ev("action_failed", kind=type(action).__name__, failure=kind, why=str(exc),
                     now=getattr(exc, "state", None))
            return [] if isinstance(action, lists) else None

    def perform(self, action: Any, *, picker: Any = None, board: str | None = None,
                locate: Callable[[], int | None] | None = None, locate_tries: int = 2) -> Performed:
        """Carry out one picker action with guarded clicks / drags / typing:

        * ``SearchName`` (B1): the list (from anywhere), then :meth:`search` (a name with a character outside the
          key map raises ``ValueError`` before any event);
        * ``OpenStats`` (B2): the board fresh from the menu, ``screen`` drags, the row (``locate()`` -> on-screen
          row of that rank, e.g. ``Picker.locate_rank`` on a fresh read; ``None`` scrolls once more, up to
          ``locate_tries``, then :class:`TransitionFailed` without a click; without ``locate`` the cached ``row``),
          ``PLAYER_STATS``, its replays button -> the player's ``REPLAY_LIST``;
        * ``ScanList`` (C): the list, then its ``category[<name>]`` tab;
        * ``OpenRow``: ``REPLAY_LIST.row[index]`` -> ``SPECTATE_WAIT | SPECTATING``; a failure calls
          ``picker.release(pick, reason)`` (the row may be retried later) and re-raises;
        * ``Scroll``: one drag of the current list (``REPLAY_LIST`` or ``LEADERBOARD``);
        * ``NextPlayer``: stays on the list after a search (the next ``SearchName`` types over it), else back to
          ``MAIN_MENU``;
        * ``NoneAvailable``: back to ``MAIN_MENU`` and ``done`` (the session records nothing more).

        ``SearchName`` / ``OpenStats`` / ``ScanList`` start a new pick: the per-match click count is reset."""
        from bloonsim.btv import picker as P

        board = board or self.board
        self._ev("action", kind=type(action).__name__, **_action_fields(action))
        prev, self._last_action = self._last_action, action
        if isinstance(action, (P.SearchName, P.OpenStats, P.ScanList)):
            self.begin_match()
        if isinstance(action, P.SearchName):
            text_keys(action.name)  # before any event
            self.ensure_replay_list()
            return Performed(self.search(action.name), action)
        if isinstance(action, P.OpenStats):
            self.ensure_leaderboard(board)
            for _ in range(int(action.screen)):
                self.scroll("LEADERBOARD")
            row = int(action.row)
            if locate is not None:
                found = locate()
                k = 0
                while found is None and k < locate_tries:
                    self.scroll("LEADERBOARD")
                    found = locate()
                    k += 1
                if found is None:
                    self._ev("rank_not_found", rank=action.rank, name=action.name)
                    raise TransitionFailed(f"rank {action.rank} ({action.name!r}) not on the leaderboard screen: "
                                           "no click on a guess", "LEADERBOARD")
                row = int(found)
            else:
                self._ev("row_from_cache", rank=action.rank, row=row)
            self.open_row(row, "LEADERBOARD")
            return Performed(self.stats_replays(), action, row=row)
        if isinstance(action, P.ScanList):
            self.ensure_replay_list()
            return Performed(self.go("REPLAY_LIST", f"category[{action.category}]"), action)
        if isinstance(action, P.OpenRow):
            try:
                st = self.open_row(int(action.index), "REPLAY_LIST")
            except NavError as exc:
                if picker is not None and hasattr(picker, "release"):
                    picker.release(action.pick, f"open row failed: {exc}")
                raise
            return Performed(st, action, row=int(action.index))
        if isinstance(action, P.Scroll):
            s = self.observe()
            st = s.state if s.state in ("REPLAY_LIST", "LEADERBOARD") else "REPLAY_LIST"
            self.scroll(st)
            return Performed(st, action)
        if isinstance(action, P.NextPlayer):
            s = self.observe()
            if s.state == "REPLAY_LIST" and isinstance(prev, P.SearchName):
                return Performed(s.state, action)
            return Performed(self.to_main_menu(), action)
        if isinstance(action, P.NoneAvailable):
            return Performed(self.to_main_menu(), action, done=True)
        raise TypeError(f"not a picker action: {action!r}")

    def spectate_failed(self, picker: Any, pick: Any, reason: str) -> None:
        """The opened row never started recording (the watch loop saw no ``recording``): release it."""
        self._ev("spectate_failed", reason=reason)
        if picker is not None and hasattr(picker, "release"):
            picker.release(pick, reason)

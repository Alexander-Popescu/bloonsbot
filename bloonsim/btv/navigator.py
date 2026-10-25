"""Battles TV navigator: a table-driven state machine that walks the menus with guarded clicks.  [IO]

Design: ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` sections 1b.4 (this module), 1c (the routes it drives),
1f (safety). The navigator never decides *what* to watch (``bloonsim.btv.picker``) and never owns the game process
(``bloonsim.btv.session``); it turns "go to the replay list", "search this name", "open row i", "quit spectating"
into clicks and verifies every transition by re-detecting the screen state.

Every input event passes one gate (:meth:`Navigator._gate`), in this order, and a refusal raises before the backend
is called:

1. the STOP file (``game_data/traces/STOP`` by default, the live bot's file): present -> :class:`Stopped`;
2. the state is recognised: ``UNKNOWN`` never clicks (only the ``escape`` key of the UNKNOWN handling is sent);
3. ``(state, button)`` is a row of :data:`TRANSITIONS` (the allowlist: in ``SPECTATING`` only play / home / fast
   forward exist) and the click map has an entry for it whose template is not a denylisted one;
4. the click point is not inside any denylisted region (the play / matchmaking / purchase buttons of
   :data:`DENY_TEMPLATES`, from the click map and from the current detection) -> :class:`Refused`;
5. a popup is clicked only when the detector read its words and none is in :data:`FORBIDDEN_POPUP_WORDS`;
6. pacing: at least ``min_click_gap_s`` (1 s) between clicks, randomised on top; more than ``max_clicks_per_match``
   (60) clicks outside list scrolling disarms (:class:`Disarmed`).

The armed ``QuartzBackend`` is constructed in one place only, :func:`input_backend`, and only for a click map that
carries ``"approved": true`` and a non-empty ``approved_by`` (section 7, gate 2) while the STOP file is absent;
everything else gets ``DryRunBackend`` (pinned by a source scan, ``tests/btv/test_navigator.py``).

Interfaces from the sibling branch ``btv-screenstate`` are duck-typed here so the merge needs no edit:

* the detector is an object with ``detect()`` or a plain callable; it returns a state name (``str``, or an enum
  whose ``.name`` is the state) or a detection object with ``state`` and optionally ``window`` (``WindowInfo``:
  ``x, y, w, h`` in points), ``denylist`` (rects in window points), ``words`` (the words read on the screen, a set
  or a ``{word: found}`` dict; ``None`` = not read) and ``screenshot`` (a saved path);
* the click map is the JSON schema of section 1b.1 (``{state: {button: {"x", "y", "w", "h", "template", ...}}}``
  in window points, ``x, y`` the top-left corner), as a mapping or as an object with ``to_dict()`` / ``as_dict()``
  / ``data``; ``approved`` / ``approved_by`` at the top level (or as attributes); denylisted rects under a
  top-level or per-state ``denylist`` key in any nesting of lists / dicts. Indexed buttons (``row[2]``,
  ``tab[global]``) are looked up as that key directly, else as ``row`` -> list index / ``tab`` -> dict key.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

from bloonsim.screen.actuator import DryRunBackend
from bloonsim.screen.backends import KEYCODES, QuartzBackend

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STOP_FILE = ROOT / "game_data" / "traces" / "STOP"

UNKNOWN = "UNKNOWN"
STATES = ("MAIN_MENU", "LEADERBOARD", "PLAYER_STATS", "REPLAY_LIST", "SPECTATE_WAIT", "SPECTATING", "END_GAME",
          "POPUP", "DISCONNECT", "LOADING", "LOGIN")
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
    ("DISCONNECT", "ok"): frozenset({"MAIN_MENU", "REPLAY_LIST", "POPUP"}),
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


# ------------------------------------------------------------------------------------------------------------------
# errors
# ------------------------------------------------------------------------------------------------------------------
class NavError(RuntimeError):
    """Base of every navigator stop; ``state`` is the last detected state when known."""

    def __init__(self, msg: str, state: str | None = None) -> None:
        super().__init__(msg)
        self.state = state


class Refused(NavError):
    """A safety rule refused an input event; nothing reached the backend."""


class Stopped(NavError):
    """The STOP file exists: no further event (the session quits the game with ``--quit-on-stop``)."""


class Disarmed(NavError):
    """The rate cap was exceeded; the navigator posts nothing until a new one is built."""


class WrongState(NavError):
    """The screen is a recognised state other than the one the step needs; nothing was clicked."""


class TransitionFailed(NavError):
    """A transition did not happen after the retries and one back; ``state`` is where the screen is now."""


class QuitGame(NavError):
    """UNKNOWN persisted after one back: the session must quit the game (design 1b.4 / 1d)."""


class NeedsHuman(NavError):
    """A state only the user can resolve (``LOGIN``): the session stops and reports it (section 6 item 2)."""


# ------------------------------------------------------------------------------------------------------------------
# the duck-typed interfaces of btv-screenstate
# ------------------------------------------------------------------------------------------------------------------
class Detector(Protocol):
    def detect(self) -> Any: ...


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


def _as_seen(d: Any) -> Seen:
    if d is None or isinstance(d, str) or not hasattr(d, "state"):
        return Seen(state_name(d), raw=d)
    shot = getattr(d, "screenshot", None)
    return Seen(state_name(d.state), getattr(d, "window", None), tuple(_rects(getattr(d, "denylist", None))),
                _words(getattr(d, "words", None)), str(shot) if shot is not None else None, d)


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
    """The click map as the JSON dict of design 1b.1."""
    if cm is None:
        return {}
    if isinstance(cm, Mapping):
        return dict(cm)
    for attr in ("to_dict", "as_dict"):
        f = getattr(cm, attr, None)
        if callable(f):
            return dict(f())
    data = getattr(cm, "data", None)
    if isinstance(data, Mapping):
        out = dict(data)
        for k in ("approved", "approved_by"):
            if k not in out and hasattr(cm, k):
                out[k] = getattr(cm, k)
        return out
    raise TypeError(f"cannot read a click map from {type(cm).__name__}")


def is_approved(cm: Any) -> bool:
    """Gate 2 (section 7): ``"approved": true`` (the boolean, not a truthy string) and a non-empty
    ``approved_by`` line."""
    if cm is None:
        return False
    d = clickmap_dict(cm)
    ok = d.get("approved", getattr(cm, "approved", None))
    by = d.get("approved_by", getattr(cm, "approved_by", None))
    return ok is True and isinstance(by, str) and bool(by.strip())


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
    """The key names that type ``text`` (letters lower-cased, digits, space). Raises ``ValueError`` for a
    character outside ``KEYCODES`` before anything is sent."""
    out = []
    for ch in text:
        k = "space" if ch == " " else ch.lower()
        if len(k) == 1 and not k.isalnum():
            raise ValueError(f"cannot type {ch!r} in {text!r}: no key code (letters, digits and space only)")
        if k not in KEYCODES:
            raise ValueError(f"cannot type {ch!r} in {text!r}: no key code")
        out.append(k)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the only armed backend
# ------------------------------------------------------------------------------------------------------------------
def _require_approved(clickmap: Any, stop_file: Path) -> None:
    if not is_approved(clickmap):
        raise Refused("refusing --armed: click_map.json is not approved (\"approved\": true and approved_by)")
    if Path(stop_file).exists():
        raise Refused(f"refusing --armed: the stop file {stop_file} exists")


def input_backend(armed: bool, clickmap: Any, *, stop_file: Path = DEFAULT_STOP_FILE, echo: bool = False) -> Any:
    """``DryRunBackend`` unless ``armed``; armed only for an approved click map with the STOP file absent. The only
    ``QuartzBackend(armed=True)`` of ``bloonsim/btv``."""
    if not armed:
        return DryRunBackend(echo=echo)
    _require_approved(clickmap, stop_file)
    return QuartzBackend(armed=True)


# ------------------------------------------------------------------------------------------------------------------
# the navigator
# ------------------------------------------------------------------------------------------------------------------
class Navigator:
    def __init__(self, detector: Any, clickmap: Any, backend: Backend, log: Callable[[dict], None] | None = None,
                 *, stop_file: Path | str = DEFAULT_STOP_FILE, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, rng: random.Random | None = None,
                 tries: int = 3, settle_s: float = 0.3, loading_s: float = 20.0, poll_s: float = 0.5,
                 min_click_gap_s: float = 1.0, click_jitter_s: float = 0.6, key_gap_s: float = 0.12,
                 max_clicks_per_match: int = 60, origin: tuple[float, float] | None = None,
                 window_tol: float = 1.0) -> None:
        self.detector = detector
        self.cm = clickmap_dict(clickmap)
        self.backend = backend
        self._log = log
        self.stop_file = Path(stop_file)
        self.clock, self.sleep = clock, sleep
        self.rng = rng if rng is not None else random.Random()
        self.tries, self.settle_s, self.loading_s, self.poll_s = tries, settle_s, loading_s, poll_s
        self.min_click_gap_s, self.click_jitter_s, self.key_gap_s = min_click_gap_s, click_jitter_s, key_gap_s
        self.max_clicks_per_match = max_clicks_per_match
        self.origin = origin
        self.window_tol = window_tol
        self.events: list[dict] = []
        self.clicks_this_match = 0
        self.disarmed: str | None = None
        self._last_click = -1e18
        if getattr(backend, "armed", False) and not is_approved(clickmap):
            raise Refused("an armed backend needs an approved click map")

    # ---- log ----
    def _ev(self, ev: str, **kw: Any) -> None:
        row = {"ev": ev, "t": round(self.clock(), 3), **kw}
        self.events.append(row)
        if self._log is not None:
            self._log(row)

    # ---- detection ----
    def detect(self) -> Seen:
        self.check_stop()
        d = self.detector.detect() if hasattr(self.detector, "detect") else self.detector()
        s = _as_seen(d)
        self._ev("detect", state=s.state, **({"screenshot": s.screenshot} if s.screenshot else {}))
        return s

    def check_stop(self) -> None:
        if self.stop_file.exists():
            self._ev("stop", file=str(self.stop_file))
            raise Stopped(f"stop file {self.stop_file} present")

    def begin_match(self) -> None:
        """Resets the per-match click count (call once per picked match)."""
        self.clicks_this_match = 0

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
        raise Refused("no window origin (the detection has no window and no origin was given)", seen.state)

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
            raise Refused(f"window is {w.w}x{w.h} points, the click map was discovered at {ww}x{wh}", seen.state)

    # ---- the gate ----
    def _gate(self, seen: Seen, button: str, *, drag: bool = False) -> tuple[float, float, tuple]:
        """Every check before a click / drag on ``button`` of ``seen.state``; returns the screen point of the
        centre, its window-point rect. Raises before the backend is touched."""
        self.check_stop()
        if self.disarmed:
            raise Disarmed(f"disarmed: {self.disarmed}", seen.state)
        st = seen.state
        if st == UNKNOWN or st not in STATES:
            raise self._refuse(f"state {st} is not recognised: no click", st, button)
        if st in HUMAN_STATES:
            raise self._refuse(f"state {st} needs the user: no click", st, button)
        key = (st, button)
        if drag:
            if key not in DRAGS:
                raise self._refuse(f"drag {button} is not allowed in {st}", st, button)
        elif _table_key(st, button) not in TRANSITIONS:
            raise self._refuse(f"click {button} is not allowed in {st}", st, button)
        e = self.entry(st, button)
        if e is None:
            raise self._refuse(f"the click map has no {st}.{button}", st, button)
        if denied_template(e.get("template")):
            raise self._refuse(f"{st}.{button} was discovered on denylisted template {e.get('template')}", st,
                               button)
        self._check_window(seen, e)
        if st == "POPUP":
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
        ox, oy = self._origin(seen)
        return ox + cx, oy + cy, (x, y, w, h)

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

    def click(self, seen: Seen, button: str) -> None:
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
        ox, oy = sx - (x + w / 2.0), sy - (y + h / 2.0)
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
        self.check_stop()
        if self.disarmed:
            raise Disarmed(f"disarmed: {self.disarmed}", state)
        if name.lower() not in KEYCODES:
            raise ValueError(f"no key code for {name!r}")
        self.sleep(self.key_gap_s + self.rng.uniform(0.0, self.key_gap_s))
        self.check_stop()
        self.backend.key(name)
        self._ev("key", key=name, **({"state": state} if state else {}))

    # ---- transitions ----
    def _settle(self) -> Seen:
        self.sleep(self.settle_s)
        s = self.detect()
        t0 = self.clock()
        while s.state in TRANSIENT and self.clock() - t0 < self.loading_s:
            self.sleep(self.poll_s)
            s = self.detect()
        return s

    def go(self, source: str, button: str, expect: Iterable[str] | None = None, *,
           seen: Seen | None = None) -> str:
        """``source --button--> expect``: detect, assert ``source``, click once, wait, re-detect; up to ``tries``
        clicks while the screen stays on ``source``; then one back and the UNKNOWN handling."""
        exp = frozenset(expect) if expect is not None else TRANSITIONS.get(_table_key(source, button), frozenset())
        s = seen if seen is not None else self.detect()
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
            self.click(s, button)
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
        """One back, re-detect; UNKNOWN -> :meth:`handle_unknown`. Always raises (``TransitionFailed`` with the
        state the screen is on, or ``QuitGame``): the caller re-plans from there."""
        self._ev("transition_failed", src=source, button=button, want=sorted(exp), got=s.state,
                 **({"screenshot": s.screenshot} if s.screenshot else {}))
        self.back(s)
        s = self._settle()
        if s.state == UNKNOWN:
            st = self.handle_unknown(f"after {source}.{button} failed", s)
            raise TransitionFailed(f"{source}.{button} failed; recovered to {st}", st)
        raise TransitionFailed(f"{source}.{button} did not reach {sorted(exp)}; after one back the screen is "
                               f"{s.state}", s.state)

    def back(self, s: Seen) -> None:
        """One back: the state's ``back`` button when it is allowed and mapped, else the escape key."""
        if (s.state, "back") in TRANSITIONS and self.entry(s.state, "back") is not None:
            try:
                self.click(s, "back")
                return
            except Refused:
                pass
        self.key("escape", state=s.state)

    def handle_unknown(self, why: str, s: Seen) -> str:
        """UNKNOWN: screenshot, no click, escape once, re-detect; still UNKNOWN -> :class:`QuitGame`."""
        shot = s.screenshot
        if shot is None and hasattr(self.detector, "screenshot"):
            try:
                shot = str(self.detector.screenshot())
            except Exception as exc:  # a failed screenshot must not stop the handling
                shot = f"screenshot failed: {exc!r}"
        self._ev("unknown", why=why, screenshot=shot)
        self.key("escape", state=UNKNOWN)
        s2 = self._settle()
        if s2.state == UNKNOWN:
            self._ev("quit_game", why=why)
            raise QuitGame(f"UNKNOWN persisted ({why})", UNKNOWN)
        if s2.state in HUMAN_STATES:
            raise NeedsHuman(f"{s2.state} after UNKNOWN", s2.state)
        self._ev("recovered", state=s2.state)
        return s2.state

    def wait_for(self, states: Iterable[str], timeout_s: float, *, through: Iterable[str] = ()) -> str:
        """Polls (no click) until the screen is one of ``states``; ``through`` (and ``LOADING``) are waited
        through; another state or the timeout raises."""
        want, ok = frozenset(states), frozenset(through) | TRANSIENT
        t0 = self.clock()
        while True:
            s = self.detect()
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
        s = self.detect()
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
        s = self.detect()
        if s.state != "REPLAY_LIST":
            raise WrongState(f"search needs REPLAY_LIST, the screen is {s.state}", s.state)
        self.click(s, "search_field")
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

    def dismiss_popup(self, button: str = "ok") -> str:
        """``ok|close|yes`` of a popup whose words were read and hold no purchase / ad word."""
        return self.go("POPUP", button)

    def quit_spectating(self) -> str:
        """``SPECTATING --home--> POPUP --yes-->`` (or straight to the post-match / list / menu)."""
        st = self.go("SPECTATING", "home")
        if st == "POPUP":
            st = self.go("POPUP", "yes")
        return st

    def leave_end_game(self) -> str:
        """``END_GAME --home-->`` the menu or the list (``continue`` when the map has no home)."""
        return self.go("END_GAME", "home" if self.entry("END_GAME", "home") is not None else "continue")

    def to_main_menu(self, max_steps: int = 6) -> str:
        """Back / home until ``MAIN_MENU`` from any recognised state (bounded)."""
        for _ in range(max_steps):
            s = self.detect()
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
                    self.dismiss_popup("close" if self.entry("POPUP", "close") is not None else "ok")
                elif s.state == "DISCONNECT":
                    self.go("DISCONNECT", "ok", seen=s)
                elif s.state in TRANSIENT or (s.state == "SPECTATE_WAIT" and self.entry(s.state, "back") is None):
                    self.sleep(self.poll_s)
                else:
                    self.go(s.state, "back", seen=s)
            except (TransitionFailed, WrongState):
                continue  # re-detect and go on from wherever the screen is now
        s = self.detect()
        if s.state != "MAIN_MENU":
            raise TransitionFailed(f"MAIN_MENU not reached in {max_steps} steps", s.state)
        return s.state

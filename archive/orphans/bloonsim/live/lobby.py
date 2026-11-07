"""The in-match lobby of one Battle Arena match: loadout, map skip, powers, the handoff, the result.  [IO]

Scope: ``docs/backlog/FEATURE_QUEUE.md`` §7, reduced 2026-11-01 to the in-match part (queuing, matches per
session, loss-streak stops and the medallion budget are the owner's and are not here). Safety rules from
``docs/live/ACCOUNT_SAFETY_2026-11-01.md`` §4.2 (never act while the opponent-disconnected dialog is up) and §4.6 (a
screen capture on every unknown screen).

**Machine.** The Battles TV navigator's table-driven gate (``bloonsim/btv/navigator.py``: stop file, the
``(state, button)`` allowlist, the click map, the denylist, pacing, the per-match click cap) over this module's own
tables: :data:`STATES`, :data:`TRANSITIONS` (:class:`LobbyNavigator`). :class:`LobbyMachine` walks one match:

1. ``LOBBY_LOADOUT`` (the lobby the moment the opponent is found): the loadout row for the offered map
   (``bloonsim.decision.loadouts.choice``: the map's row, else the pooled row, rows holding a manual-aim tower,
   ``loadouts.MANUAL_AIM_TOWERS``, skipped; else the caller's ``fallback``); one
   map skip (``skip_map``) when the map is not one of the chosen row's maps (:func:`loadout_maps`: the maps whose
   rows hold that loadout), else accept; after a skip the row is chosen again for the new map and accepted. Then
   each tower slot: ``slot[i]`` -> ``LOBBY_TOWER_SELECT`` -> ``tower[<name>]`` (a slot whose tower the detection
   already reports, ``info["towers"][i]``, is kept); the powers the row names (``row["powers"]``; today no row names
   any, so none) the same way through ``power_slot[i]`` / ``LOBBY_POWER_SELECT``; then ``ready`` once. ``LOADING``
   and ``LOBBY_WAIT`` are waited through.
2. ``IN_MATCH``: the **match start handoff**: ``on_match_start(MatchStart)`` is called once (the live runner takes
   over the input from here; this module never imports ``live/run.py``). The machine then only watches, never
   clicks: ``IN_MATCH`` / ``LOADING`` / ``OPPONENT_WAIT`` (the opponent-disconnected dialog: no input while it is
   up) / ``RECONNECTING`` (bounded by ``reconnect_timeout_s``) are waited through.
3. The result: ``END_WIN`` -> ``win``, ``END_LOSS`` -> ``loss``, ``DISCONNECT`` (our connection lost; its ``ok``
   is clicked, the only click after the handoff) -> ``disconnect``. The end screen is left as it is (what comes after
   the result is the owner's queue step).

**Unknown screen** (``UNKNOWN``, or a known state that has no place at that point): stop, a screenshot into the
session dir (``<session>/shots/``), one ``stopped`` log row, never a click or a key (:meth:`LobbyNavigator.handle_unknown`
and :meth:`LobbyNavigator._failed` replace the Battles TV recovery escapes). Every stop, refusal or timeout ends
the run with ``result == "stopped"``.

**Click maps.** ``screen_calibration/lobby/<state>.json`` (git-ignored like every real-client calibration), one file
per screen with buttons, in the Battles TV click-map format (``bloonsim/btv/clickmap.py``: ``{STATE: {button: {"x",
"y", "w", "h", ...}}}``, window points, top-left) plus the lobby's own keys ``placeholder`` / ``state`` /
``screenshot`` / ``shows`` / ``fill``. Until the owner's screenshots exist every map is a PLACEHOLDER (all
rectangles 0): ``python -m bloonsim.live.lobby --init-maps`` writes them, ``--status`` lists what is missing, and a
missing file counts as its placeholder. An armed machine (``armed=True``) is refused while any map is a placeholder,
lacks a button or is not approved (``"approved": true`` and ``"approved_by"``, written by the owner only, the
Battles TV gate 2).

**Guesses the screenshots confirm** (a correction is a change of :data:`SCREENS` / :data:`TRANSITIONS`): the tower
list opens from a slot (if the tower grid is always on the lobby screen, ``tower[]`` moves to ``LOBBY_LOADOUT``);
the power list likewise; ``ready`` exists (if the lobby only counts down, drop it); the connection-lost dialog has
one ``ok``. The detector for these states (templates or memory class names) is the caller's (duck-typed like the
navigator's: an object with ``detect()`` returning a state name or an object with ``state`` and an ``info`` dict:
``map``, ``side``, ``towers``, ``powers``); this module adds no perception.

Dry run (nothing reaches the game; the planted screens are a fake game that moves on at each click)::

    python -m bloonsim.live.lobby --dry-run --screens tests/live/fixtures/lobby_happy
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.btv.clickmap import ClickMap, ClickMapError
from bloonsim.btv.navigator import DEFAULT_STOP_FILE, UNKNOWN, Navigator, NavError, Seen, TransitionFailed
from bloonsim.decision import loadouts as L
from bloonsim.screen.actuator import DryRunBackend

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MAPS_DIR = ROOT / "screen_calibration" / "lobby"

# ------------------------------------------------------------------------------------------------------------------
# states, screens, transitions
# ------------------------------------------------------------------------------------------------------------------
LOBBY_LOADOUT = "LOBBY_LOADOUT"
LOBBY_TOWER_SELECT = "LOBBY_TOWER_SELECT"
LOBBY_POWER_SELECT = "LOBBY_POWER_SELECT"
LOBBY_WAIT = "LOBBY_WAIT"
LOADING = "LOADING"
IN_MATCH = "IN_MATCH"
OPPONENT_WAIT = "OPPONENT_WAIT"
RECONNECTING = "RECONNECTING"
DISCONNECT = "DISCONNECT"
END_WIN = "END_WIN"
END_LOSS = "END_LOSS"
MAIN_MENU = "MAIN_MENU"
STATES = (LOBBY_LOADOUT, LOBBY_TOWER_SELECT, LOBBY_POWER_SELECT, LOBBY_WAIT, LOADING, IN_MATCH, OPPONENT_WAIT,
          RECONNECTING, DISCONNECT, END_WIN, END_LOSS, MAIN_MENU)

#: the towers the lobby's tower list must offer: every tower of a playable ``loadouts.json`` row (a test pins it)
TOWERS = ("BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey", "DartMonkey", "DartlingGun",
          "GlueGunner", "HeliPilot", "IceTower", "MonkeyAce", "MonkeyApprentice", "MonkeyBuccaneer", "MonkeyEngineer",
          "MonkeySub", "MonkeyVillage", "MortarTower", "NinjaMonkey", "SniperMonkey", "SpikeFactory", "SuperMonkey",
          "TackTower")
#: the powers the bot may bring (the three boosts, review 2026-11-01 §6.3); a row naming another power is refused at
#: the gate (no click-map entry)
POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")
TOWER_SLOTS = L.SELECTABLE  # LobbyRules.SelectableTowerCount
POWER_SLOTS = 3  # MaximumPowers (research/economy_and_rules.md §9)


@dataclass(frozen=True, slots=True)
class Screen:
    """One lobby screen: the screenshot the owner takes of it, what must be visible, the buttons its map holds."""

    state: str
    screenshot: str
    shows: str
    buttons: tuple[str, ...] = ()


SCREENS: tuple[Screen, ...] = (
    Screen(LOBBY_LOADOUT, "lobby_loadout.png",
           "the arena lobby the moment the opponent is found, nothing clicked yet: the offered map and its name, the "
           "map-skip button, the three tower slots, the power slots, the ready button, the countdown",
           ("skip_map", *(f"slot[{i}]" for i in range(TOWER_SLOTS)),
            *(f"power_slot[{i}]" for i in range(POWER_SLOTS)), "ready")),
    Screen(LOBBY_TOWER_SELECT, "lobby_tower_select.png",
           "what a click on a tower slot opens: the tower list with every selectable tower icon visible (if it "
           "scrolls, one more shot per page: lobby_tower_select_2.png, ...)",
           tuple(f"tower[{t}]" for t in TOWERS)),
    Screen(LOBBY_POWER_SELECT, "lobby_power_select.png",
           "what a click on a power slot opens: the power list with Tower Boost, Bloon Boost and Red Hot Spikes "
           "visible",
           tuple(f"power[{p}]" for p in POWERS)),
    Screen(LOBBY_WAIT, "lobby_wait.png", "the lobby after ready was pressed: waiting for the opponent, the countdown "
                                         "running"),
    Screen(IN_MATCH, "in_match.png", "our own arena match running: the HUD (cash, lives, round), no panel open"),
    Screen(OPPONENT_WAIT, "opponent_disconnected.png",
           "the dialog \"Your opponent has disconnected, waiting for their response\" during a match (E5: drop the "
           "second account's network)"),
    Screen(RECONNECTING, "reconnecting.png", "what our client shows while it reconnects after our own network drops "
                                             "for a few seconds in a match (E5)"),
    Screen(DISCONNECT, "disconnect.png", "the connection-lost dialog that ends the match for us, with its OK button "
                                         "(E5: our network off until it appears)", ("ok",)),
    Screen(END_WIN, "end_win.png", "the end-of-match screen after a win (victory banner), before any click"),
    Screen(END_LOSS, "end_loss.png", "the end-of-match screen after a loss (defeat banner), before any click"),
)
SCREEN_BY_STATE: dict[str, Screen] = {s.state: s for s in SCREENS}
#: the screens with buttons: one click-map file each
MAP_SCREENS: tuple[Screen, ...] = tuple(s for s in SCREENS if s.buttons)

#: the click allowlist (navigator format: ``slot[]`` covers every index). Nothing after the handoff is clickable
#: except the connection-lost dialog's ``ok``.
TRANSITIONS: dict[tuple[str, str], frozenset[str]] = {
    (LOBBY_LOADOUT, "skip_map"): frozenset({LOBBY_LOADOUT, LOADING}),
    (LOBBY_LOADOUT, "slot[]"): frozenset({LOBBY_TOWER_SELECT}),
    (LOBBY_TOWER_SELECT, "tower[]"): frozenset({LOBBY_LOADOUT}),
    (LOBBY_LOADOUT, "power_slot[]"): frozenset({LOBBY_POWER_SELECT}),
    (LOBBY_POWER_SELECT, "power[]"): frozenset({LOBBY_LOADOUT}),
    (LOBBY_LOADOUT, "ready"): frozenset({LOBBY_LOADOUT, LOBBY_WAIT, LOADING, IN_MATCH}),
    (DISCONNECT, "ok"): frozenset({MAIN_MENU, LOADING}),
}
#: lower-case keys of a lobby map file that are not click-map metadata
LOBBY_META = ("placeholder", "state", "screenshot", "shows", "fill")
FILL_NOTE = ("from the screenshot: each button's rectangle x, y (top-left), w, h in window points (frame px / the "
             "display's backing scale, 2 on a Retina screen) and frame_size [W, H] = the screenshot's px; then "
             "\"placeholder\": false; the owner alone sets \"approved\": true and \"approved_by\"")


class LobbyMapError(ClickMapError):
    """A lobby click map is a placeholder, incomplete, unapproved or malformed when it must not be."""


class LobbyStop(NavError):
    """The machine stopped by itself (unknown or unexpected screen, timeout, hook failure); nothing was clicked."""


# ------------------------------------------------------------------------------------------------------------------
# click maps
# ------------------------------------------------------------------------------------------------------------------
def map_path(maps_dir: str | Path, state: str) -> Path:
    return Path(maps_dir) / f"{state.lower()}.json"


def placeholder_json(screen: Screen) -> dict[str, Any]:
    """The PLACEHOLDER click map of one screen (every rectangle 0, the screenshot it needs)."""
    return {"placeholder": True, "state": screen.state, "screenshot": screen.screenshot, "shows": screen.shows,
            "fill": FILL_NOTE,
            screen.state: {b: {"x": 0, "y": 0, "w": 0, "h": 0, "template": "", "source": "hand"}
                           for b in screen.buttons},
            "approved": False, "approved_by": None}


def write_placeholders(maps_dir: str | Path = DEFAULT_MAPS_DIR) -> list[Path]:
    """Writes the placeholder map of every screen with buttons that has no file yet (never overwrites)."""
    out = []
    for sc in MAP_SCREENS:
        p = map_path(maps_dir, sc.state)
        if p.exists():
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(placeholder_json(sc), indent=1) + "\n", encoding="utf-8")
        out.append(p)
    return out


@dataclass
class LobbyMaps:
    """The lobby's click maps merged into one :class:`ClickMap`, and why each one is not ready for an armed run."""

    click_map: ClickMap
    files: dict[str, Path | None] = field(default_factory=dict)  # state -> file (None: built-in placeholder)
    placeholders: dict[str, str] = field(default_factory=dict)  # state -> what is missing
    unapproved: list[str] = field(default_factory=list)

    def problems(self) -> list[str]:
        out = [f"{st}: PLACEHOLDER ({why}; screenshot {SCREEN_BY_STATE[st].screenshot})"
               for st, why in self.placeholders.items()]
        out += [f"{st}: not approved (\"approved\": true and \"approved_by\" are the owner's)" for st in self.unapproved]
        return out

    @property
    def ready(self) -> bool:
        return not self.problems()

    def require_armed(self) -> None:
        """Raises :class:`LobbyMapError` unless every map is filled and approved."""
        p = self.problems()
        if p:
            raise LobbyMapError("armed lobby refused: " + "; ".join(p))

    def is_placeholder(self, state: str, button: str) -> bool:
        e = self.click_map.get(state, button)
        return e is None or e.w <= 0 or e.h <= 0


def load_maps(maps_dir: str | Path = DEFAULT_MAPS_DIR) -> LobbyMaps:
    """Every screen's map from ``maps_dir`` (a missing file = its placeholder). Raises :class:`LobbyMapError` for a
    malformed file, a file holding another screen's buttons, or filled maps of different frame sizes."""
    lm = LobbyMaps(ClickMap())
    sizes: dict[tuple[int, int], str] = {}
    for sc in MAP_SCREENS:
        p = map_path(maps_dir, sc.state)
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                raise LobbyMapError(f"{p}: not JSON: {e}") from e
            lm.files[sc.state] = p
        else:
            d = placeholder_json(sc)
            lm.files[sc.state] = None
        if not isinstance(d, Mapping):
            raise LobbyMapError(f"{p}: a lobby map is a JSON object")
        meta = {k: d[k] for k in LOBBY_META if k in d}
        cm = ClickMap.from_json({k: v for k, v in d.items() if k not in LOBBY_META})
        other = set(cm.entries) - {sc.state}
        if other:
            raise LobbyMapError(f"{p}: holds buttons of {sorted(other)} (one screen per file: {sc.state})")
        got = cm.buttons(sc.state)
        lm.click_map.entries[sc.state] = got
        why = []
        if lm.files[sc.state] is None:
            why.append("no file")
        elif meta.get("placeholder", True) is not False:
            why.append("\"placeholder\" is not false")
        missing = [b for b in sc.buttons if b not in got]
        if missing:
            why.append(f"missing {missing}")
        empty = sorted(b for b, e in got.items() if e.w <= 0 or e.h <= 0)
        if empty:
            why.append(f"empty rectangles {empty}")
        if why:
            lm.placeholders[sc.state] = ", ".join(why)
        elif not cm.approved:
            lm.unapproved.append(sc.state)
        for b, e in got.items():
            if e.w > 0 and e.h > 0 and e.frame_size != (0, 0):
                first = sizes.setdefault(e.frame_size, f"{sc.state}.{b}")
                if len(sizes) > 1:
                    raise LobbyMapError(f"lobby maps mix frame sizes {sorted(sizes)} ({first} vs {sc.state}.{b}): "
                                        "the window changed between the screenshots")
    return lm


# ------------------------------------------------------------------------------------------------------------------
# the navigator over the lobby's tables
# ------------------------------------------------------------------------------------------------------------------
class LobbyNavigator(Navigator):
    """The Battles TV navigator's gate over :data:`STATES` / :data:`TRANSITIONS`; an unknown screen or a failed
    transition stops (screenshot, log) instead of sending the recovery escapes: a key in a match is an input."""

    states = STATES
    transitions = TRANSITIONS
    drags: frozenset[tuple[str, str]] = frozenset()

    def handle_unknown(self, why: str, s: Seen, *, escapes_sent: int = 0) -> str:
        shot = s.screenshot if s.screenshot is not None else self._safe_screenshot("unknown")
        self._ev("unknown", why=why, screenshot=shot)
        raise LobbyStop(f"unknown screen ({why}): stopped, nothing clicked", UNKNOWN)

    def _failed(self, source: str, button: str, exp: frozenset[str], s: Seen) -> str:
        shot = s.screenshot if s.screenshot else self._safe_screenshot("transition_failed")
        self._ev("transition_failed", src=source, button=button, want=sorted(exp), got=s.state,
                 **({"screenshot": shot} if shot else {}))
        raise TransitionFailed(f"{source}.{button} did not reach {sorted(exp)}; the screen is {s.state}: stopped",
                               s.state)


# ------------------------------------------------------------------------------------------------------------------
# the machine
# ------------------------------------------------------------------------------------------------------------------
def loadout_maps(table: Mapping[str, Any], key: str | None) -> frozenset[str]:
    """The maps whose rows (any side) hold the playable loadout ``key`` (the pooled ``*`` entry not counted)."""
    if not key:
        return frozenset()
    out = set()
    for m, e in (table.get("maps") or {}).items():
        if m == L.POOL:
            continue
        for lst in ("any", *L.SIDES):
            if any(r.get("key") == key and r.get("playable") for r in e.get(lst) or ()):
                out.add(m)
                break
    return frozenset(out)


@dataclass(frozen=True)
class Decision:
    """The loadout chosen for the offered map, and whether that map is skipped."""

    map: str | None
    side: str | None
    towers: tuple[str, ...]
    powers: tuple[str, ...]
    source: str  # map:<map> | side:<map>/<side> | pool | fallback
    key: str | None
    skip: bool
    row_maps: int  # how many maps hold the row


@dataclass(frozen=True)
class MatchStart:
    """What the live runner gets at the handoff (the towers in slot order: the in-match hotkeys 1-3)."""

    map: str | None
    side: str | None
    towers: tuple[str, ...]
    powers: tuple[str, ...]
    source: str
    skipped: bool
    t: float


@dataclass
class Outcome:
    """One match: ``result`` = ``win`` | ``loss`` | ``disconnect`` | ``stopped``."""

    result: str
    reason: str
    decision: Decision | None = None
    skipped: bool = False
    started: MatchStart | None = None
    screenshot: str | None = None
    clicks: list[dict] = field(default_factory=list)

    def to_json(self) -> dict:
        d = self.decision
        return {"result": self.result, "reason": self.reason, "skipped": self.skipped,
                "started": self.started is not None, "screenshot": self.screenshot, "clicks": len(self.clicks),
                "map": d.map if d else None, "towers": list(d.towers) if d else [],
                "powers": list(d.powers) if d else [], "source": d.source if d else None}


def _info(s: Seen) -> dict[str, Any]:
    raw = s.raw
    if isinstance(raw, Mapping):
        return dict(raw.get("info") or {})
    inf = getattr(raw, "info", None)
    return dict(inf) if isinstance(inf, Mapping) else {}


class JsonlLog:
    """The navigator's log callable: one JSON row per event appended to ``path`` (and passed to ``also``)."""

    def __init__(self, path: str | Path | None, also: Callable[[dict], None] | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.also = also
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, row: dict) -> None:
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")
        if self.also is not None:
            self.also(row)


class LobbyMachine:
    """One Battle Arena match from the lobby to the result (module docstring). ``armed`` refuses placeholder maps
    (:meth:`LobbyMaps.require_armed`); ``backend`` is the caller's (the in-process input in a real run, a dry-run
    backend otherwise); ``table`` the loadout table (None: the committed ``loadouts.json``); ``fallback`` the
    loadout when no row applies; ``session_dir`` takes the log (``lobby.jsonl``) and the screenshots (``shots/``)."""

    def __init__(self, detector: Any, backend: Any, maps: LobbyMaps, *,
                 on_match_start: Callable[[MatchStart], Any] | None = None, armed: bool = False,
                 table: Mapping[str, Any] | None = None, fallback: Sequence[str] = (),
                 session_dir: str | Path | None = None, log: Callable[[dict], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 stop_file: str | Path = DEFAULT_STOP_FILE, poll_s: float = 0.5, match_poll_s: float = 2.0,
                 lobby_timeout_s: float = 120.0, match_timeout_s: float = 3600.0, reconnect_timeout_s: float = 90.0,
                 **nav_kw: Any) -> None:
        if armed:
            maps.require_armed()
        self.maps, self.armed = maps, armed
        self.on_match_start = on_match_start
        self.table = table if table is not None else L.load_table()
        self.fallback = tuple(fallback)
        self.session_dir = Path(session_dir) if session_dir is not None else None
        sink = JsonlLog(self.session_dir / "lobby.jsonl" if self.session_dir is not None else None, log)
        nav_kw.setdefault("tries", 2)
        self.nav = LobbyNavigator(detector, maps.click_map, backend, sink, stop_file=stop_file, layouts=None,
                                  calib_dir=self.session_dir, clock=clock, sleep=sleep, poll_s=poll_s, **nav_kw)
        self.poll_s, self.match_poll_s = poll_s, match_poll_s
        self.lobby_timeout_s, self.match_timeout_s = lobby_timeout_s, match_timeout_s
        self.reconnect_timeout_s = reconnect_timeout_s
        self.decision: Decision | None = None
        self.skipped = False
        self._redecide = False
        self.slots_done: set[int] = set()
        self.power_slots_done: set[int] = set()
        self._pending: tuple[str, int, str] | None = None
        self.ready_clicked = False
        self.started: MatchStart | None = None
        self._shot: str | None = None

    # ---- helpers ----
    def _ev(self, ev: str, **kw: Any) -> None:
        self.nav._ev(ev, **kw)

    def _stop(self, why: str, s: Seen | None) -> LobbyStop:
        """Screenshot (the detection's own, else a fresh one into the session dir), one log row; no input."""
        shot = (s.screenshot if s is not None and s.screenshot else None) or self.nav._safe_screenshot("stopped")
        self._shot = shot
        st = s.state if s is not None else None
        self._ev("stopped", why=why, state=st, screenshot=shot)
        return LobbyStop(why, st)

    def _outcome(self, result: str, reason: str) -> Outcome:
        out = Outcome(result, reason, self.decision, self.skipped, self.started, self._shot,
                      [e for e in self.nav.events if e.get("ev") == "click"])
        self._ev("result", **out.to_json())
        return out

    def decide(self, map_name: str | None, side: str | None) -> Decision:
        # map None (not read): the pooled row; [live-no-manual-aim-2] rows with a Dartling / Mortar skipped (owner rule)
        c = L.choice(map_name, side, table=self.table, exclude=L.MANUAL_AIM_TOWERS)
        if c is None:
            towers, powers, source, key = self.fallback, (), "fallback", None
        else:
            towers, source = tuple(c["towers"]), str(c["source"])
            powers = tuple(c["row"].get("powers") or ())
            key = L.loadout_key(towers)
        rm = loadout_maps(self.table, key)
        skip = (not self.skipped) and c is not None and map_name is not None and map_name not in rm
        d = Decision(map_name, side, tuple(towers), tuple(powers), source, key, skip, len(rm))
        self._ev("decision", map=map_name, side=side, towers=list(d.towers), powers=list(d.powers), source=source,
                 row_maps=len(rm), skip=skip)
        return d

    # ---- run ----
    def run(self) -> Outcome:
        try:
            r = self._lobby_phase()
            if isinstance(r, Outcome):
                return r
            self._handoff()
            return self._match_phase()
        except NavError as exc:  # LobbyStop, Refused, Stopped, Disarmed, TransitionFailed, WrongState, NeedsHuman
            if self._shot is None and not isinstance(exc, LobbyStop):
                self._shot = next((e.get("screenshot") for e in reversed(self.nav.events) if e.get("screenshot")),
                                  None)
            return self._outcome("stopped", f"{type(exc).__name__}: {exc}")

    def _lobby_phase(self) -> Seen | Outcome:
        t0 = self.nav.clock()
        while True:
            s = self.nav.observe()
            st = s.state
            if st == IN_MATCH:
                return s
            if st == DISCONNECT:
                return self._disconnect(s)
            if self.nav.clock() - t0 > self.lobby_timeout_s:
                raise self._stop(f"the lobby did not start a match in {self.lobby_timeout_s:g} s", s)
            if st in (LOADING, LOBBY_WAIT):
                self.nav.sleep(self.poll_s)
            elif st == LOBBY_LOADOUT:
                self._on_loadout(s)
            elif st in (LOBBY_TOWER_SELECT, LOBBY_POWER_SELECT):
                self._on_select(s)
            else:
                raise self._stop("unknown screen" if st == UNKNOWN else f"{st} during the lobby", s)

    def _on_loadout(self, s: Seen) -> None:
        info = _info(s)
        if self.decision is None or self._redecide:
            self.decision = self.decide(info.get("map"), info.get("side"))
            self._redecide = False
        d = self.decision
        if not d.towers:
            raise self._stop("no loadout: no table row and no fallback", s)
        if d.skip and not self.skipped:
            self.nav.go(LOBBY_LOADOUT, "skip_map", seen=s)
            self.skipped, self._redecide = True, True
            return
        for kind, names, done, have in (("tower", d.towers, self.slots_done, info.get("towers")),
                                        ("power", d.powers, self.power_slots_done, info.get("powers"))):
            for i, name in enumerate(names):
                if i in done:
                    continue
                if isinstance(have, (list, tuple)) and i < len(have) and have[i] == name:
                    done.add(i)
                    self._ev("slot_kept", kind=kind, slot=i, name=name)
                    continue
                self._pending = (kind, i, name)
                self.nav.go(LOBBY_LOADOUT, f"{'slot' if kind == 'tower' else 'power_slot'}[{i}]", seen=s)
                return
        if not self.ready_clicked:
            self.nav.go(LOBBY_LOADOUT, "ready", seen=s)
            self.ready_clicked = True
            return
        self.nav.sleep(self.poll_s)  # ready pressed: the countdown runs on the same screen

    def _on_select(self, s: Seen) -> None:
        kind = "tower" if s.state == LOBBY_TOWER_SELECT else "power"
        if self._pending is None or self._pending[0] != kind:
            raise self._stop(f"{s.state} without a pending {kind} pick", s)
        _k, i, name = self._pending
        self.nav.go(s.state, f"{kind}[{name}]", seen=s)
        (self.slots_done if kind == "tower" else self.power_slots_done).add(i)
        self._pending = None

    def _handoff(self) -> None:
        d = self.decision
        self.started = MatchStart(d.map if d else None, d.side if d else None, d.towers if d else (),
                                  d.powers if d else (), d.source if d else "none", self.skipped, self.nav.clock())
        self._ev("handoff", map=self.started.map, towers=list(self.started.towers), powers=list(self.started.powers),
                 lobby_seen=d is not None)
        if self.on_match_start is not None:
            try:
                self.on_match_start(self.started)
            except Exception as exc:  # noqa: BLE001 - the runner's failure ends the lobby run, logged
                raise self._stop(f"the match-start hook raised {type(exc).__name__}: {exc}", None) from exc

    def _match_phase(self) -> Outcome:
        t0 = self.nav.clock()
        t_rec: float | None = None
        while True:
            s = self.nav.observe()
            st = s.state
            if st == END_WIN:
                return self._outcome("win", "victory screen")
            if st == END_LOSS:
                return self._outcome("loss", "defeat screen")
            if st == DISCONNECT:
                return self._disconnect(s)
            now = self.nav.clock()
            if now - t0 > self.match_timeout_s:
                raise self._stop(f"no result in {self.match_timeout_s:g} s", s)
            if st == RECONNECTING:
                if t_rec is None:
                    t_rec = now
                    self._ev("reconnecting")
                elif now - t_rec > self.reconnect_timeout_s:
                    raise self._stop(f"still reconnecting after {self.reconnect_timeout_s:g} s", s)
            elif st in (IN_MATCH, LOADING, OPPONENT_WAIT):
                if t_rec is not None and st == IN_MATCH:
                    self._ev("reconnected", after_s=round(now - t_rec, 3))
                    t_rec = None
            else:
                raise self._stop("unknown screen" if st == UNKNOWN else f"{st} during the match", s)
            self.nav.sleep(self.match_poll_s)

    def _disconnect(self, s: Seen) -> Outcome:
        """The connection-lost dialog: screenshot, its ``ok`` (one guarded click), ``disconnect``."""
        self._shot = s.screenshot or self.nav._safe_screenshot("disconnect")
        try:
            self.nav.go(DISCONNECT, "ok", seen=s)
        except NavError as exc:
            return self._outcome("disconnect", f"connection lost; dialog left open ({type(exc).__name__}: {exc})")
        return self._outcome("disconnect", "connection lost; dialog dismissed")


# ------------------------------------------------------------------------------------------------------------------
# planted screens (dry run and tests)
# ------------------------------------------------------------------------------------------------------------------
class PlantedScreens:
    """A fake game: a planted sequence of screens. A step is ``{"state", "info": {...}, "polls": n}``: shown until
    the next click, or (``polls``) for ``n`` detections; the last step stays. ``screenshot(tag)`` writes the shown
    step as JSON into ``shots_dir`` (never a capture)."""

    def __init__(self, steps: Iterable[Mapping[str, Any]], shots_dir: str | Path | None = None) -> None:
        self.steps = [dict(s) for s in steps]
        if not self.steps:
            raise ValueError("no planted screens")
        self.i = 0
        self.seen = 0
        self.shots_dir = Path(shots_dir) if shots_dir is not None else None
        self._n = 0

    @classmethod
    def from_dir(cls, d: str | Path, shots_dir: str | Path | None = None) -> "PlantedScreens":
        """Every ``*.json`` of ``d`` in name order; a file holds one step or a list of steps."""
        steps: list[Mapping[str, Any]] = []
        for p in sorted(Path(d).glob("*.json")):
            v = json.loads(p.read_text(encoding="utf-8"))
            steps += v if isinstance(v, list) else [v]
        return cls(steps, shots_dir)

    @property
    def current(self) -> dict[str, Any]:
        return self.steps[self.i]

    def _advance(self) -> None:
        if self.i < len(self.steps) - 1:
            self.i += 1
        self.seen = 0

    def detect(self) -> Any:
        st = self.current
        out = SimpleNamespace(state=str(st.get("state") or UNKNOWN), info=dict(st.get("info") or {}), window=None)
        self.seen += 1
        if st.get("polls") is not None and self.seen >= int(st["polls"]):
            self._advance()
        return out

    def clicked(self) -> None:
        self._advance()

    def screenshot(self, tag: str = "shot") -> str | None:
        if self.shots_dir is None:
            return None
        self._n += 1
        p = self.shots_dir / "shots" / f"{self._n:04d}_{tag}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"planted_step": self.i, **self.current}, indent=1) + "\n", encoding="utf-8")
        return str(p)


@dataclass
class PlantedBackend(DryRunBackend):
    """The dry-run backend in window points; a click moves the planted screens on."""

    screens: Any = None
    coords: str = "window"

    def click(self, x: float, y: float, button: str = "left") -> None:
        super().click(x, y, button)
        if self.screens is not None:
            self.screens.clicked()


class FakeClock:
    """A clock that a ``sleep`` advances (dry runs never wait)."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += max(0.0, float(s))


def dry_run(screens_dir: str | Path, *, maps_dir: str | Path = DEFAULT_MAPS_DIR, session_dir: str | Path,
            table: Mapping[str, Any] | None = None, fallback: Sequence[str] = (),
            echo: Callable[[str], None] | None = print) -> Outcome:
    """Walks the machine over the planted screens with the dry-run backend and the fake clock; prints every
    would-be click (``PLACEHOLDER`` marks a point from a placeholder map), the decisions, the handoff, the result."""
    maps = load_maps(maps_dir)
    sess = Path(session_dir)
    screens = PlantedScreens.from_dir(screens_dir, shots_dir=sess)
    clock = FakeClock()

    def show(row: dict) -> None:
        if echo is None:
            return
        ev = row.get("ev")
        if ev == "click":
            st, b = row.get("state"), row.get("button")
            ph = "  PLACEHOLDER" if maps.is_placeholder(str(st), str(b)) else ""
            echo(f"t={row['t']:8.2f}  would click {st}.{b} at ({row['x']}, {row['y']}){ph}")
        elif ev in ("decision", "handoff", "stopped", "result", "reconnecting", "reconnected", "slot_kept",
                    "transition_failed", "refused", "unknown"):
            rest = {k: v for k, v in row.items() if k not in ("ev", "t")}
            echo(f"t={row['t']:8.2f}  {ev}: {json.dumps(rest, default=str)}")

    def hook(start: MatchStart) -> None:
        if echo is not None:
            echo(f"t={start.t:8.2f}  [hook] the live runner would take over: {start}")

    m = LobbyMachine(screens, PlantedBackend(screens=screens), maps, on_match_start=hook, armed=False, table=table,
                     fallback=fallback, session_dir=sess, log=show, clock=clock, sleep=clock.sleep,
                     stop_file=sess / "STOP")
    return m.run()


# ------------------------------------------------------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------------------------------------------------------
def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.live.lobby",
                                 description="In-match lobby state machine: dry run over planted screens, the "
                                             "placeholder click maps and their status. Armed runs are the live "
                                             "runner's (on_match_start hook); this entry point never sends input.")
    ap.add_argument("--dry-run", action="store_true", help="walk the machine over --screens, print every click")
    ap.add_argument("--screens", type=Path, help="directory of planted screen states (*.json, name order)")
    ap.add_argument("--maps", type=Path, default=DEFAULT_MAPS_DIR, help="click-map dir (default %(default)s)")
    ap.add_argument("--session", type=Path, default=None, help="log + screenshot dir (default <maps>/dryrun_<time>)")
    ap.add_argument("--table", type=Path, default=None, help="loadout table (default the committed loadouts.json)")
    ap.add_argument("--init-maps", action="store_true", help="write the placeholder maps that do not exist yet")
    ap.add_argument("--status", action="store_true", help="list the maps that are not ready for an armed run")
    a = ap.parse_args(argv)
    if a.init_maps:
        for p in write_placeholders(a.maps):
            print(f"wrote {p}")
    if a.status:
        lm = load_maps(a.maps)
        for line in lm.problems() or ["every lobby map is filled and approved"]:
            print(line)
    if a.dry_run:
        if a.screens is None:
            ap.error("--dry-run needs --screens")
        sess = a.session or Path(a.maps) / f"dryrun_{time.strftime('%Y%m%d_%H%M%S')}"
        table = L.load_table(a.table) if a.table is not None else None
        out = dry_run(a.screens, maps_dir=a.maps, session_dir=sess, table=table)
        print(json.dumps(out.to_json()))
        print(f"log: {sess / 'lobby.jsonl'}")
        return 0 if out.result != "stopped" else 1
    if not (a.init_maps or a.status):
        ap.error("nothing to do: --dry-run --screens DIR, --init-maps or --status (no armed mode here)")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())

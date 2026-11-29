"""The live bot on the real client, offline: ``live`` (E4), ``practice`` (E4 without hands), ``probe`` (E1 / E6) and
``replay`` (the dry-run chain).  [IO]

docs/io/LIVE_CALIBRATION.md §7b has the user's steps. **This is the
only module that constructs the bot's armed input backend** (the in-process ring, ``btv.inproc.InProcBackend`` behind
:class:`WindowInput`, in :func:`_input_backend`), and only after :meth:`actuate.OfflineGuard.check` passed for the
match being played. The other ``InProcBackend`` of ``bloonsim/live`` is ``practice.real_world``'s, behind
``live.session.GuardedBackend``: the menu / lobby / Quit?-flag clicks of the ``practice`` navigation, never a bot
action. No global OS event is posted (input goes through the dylib's ``/btdb_input`` ring);
``QuartzBackend`` is not used here. A dry run is the default: the ``DryRunBackend`` prints every click and nothing
reaches the game.

    python -m bloonsim.live.run live --calib CALIB [--dry-run | --armed] [--channel auto] [--workers 8]
        [--preset default] --latency-log L --decision-log D --actuation-log A --summary S
        [--allow-mode Training] [--allow-private] [--online]
    python -m bloonsim.live.run practice --calib CALIB [--dry-run | --armed] [--loadout DartMonkey,MortarTower,
        DartlingGun] [--workers 8] [--max-ticks N] --latency-log L --decision-log D --actuation-log A --summary S
    python -m bloonsim.live.run probe --calib CALIB [--armed] [--count 10] [--actions place,sell,target]
        --actuation-log A --latency-log L
    python -m bloonsim.live.run replay TRACE --calib CALIB|synthetic [--fast] [--workers 0]

``--calib`` may hold ``{map}`` / ``{side}`` (e.g. ``screen_calibration/calib_{map}.json``): filled with the match's
map and our map side (a practice match's map is the lobby's choice).

The player (``live`` / ``practice`` / ``arena`` / ``replay``) is the plan bot,
``decision_core.player.PlanPlayer`` (``--workers`` is kept and ignored: it forks in the decider's thread); with
``--net WEIGHTS`` the network's player ``decision_core.net_player.NetLivePlayer`` (the summary's ``net`` block).

* ``live``: :func:`feed.open_live` (ring or file) -> the importer -> ``loop.make_search_player`` (deferred thinks)
  -> ``LiveLoop(feed, player, enact.MemoryEnactor(ScreenActuator(...)))`` (the loop sees only the ``Enactor``
  contract, ``live.enact``; this module keeps the actuator for the disarm wiring). ``--armed`` exits 3 with the guard's reason unless the guard
  passes (and, with ``--allow-private``, unless the typed line ``private match against my own second account`` is
  entered; with ``--online``, unless the dylib's mode file says ``matchmaking``, the match is a live online Arena
  match and the typed line ``I accept the ban risk`` is entered: ``actuate.OfflineGuard`` ``allow_online``); the
  calibration must name the trace's map and our map side, the game window must still have the calibrated size and
  the in-process input segment must be live (``InProcBackend.status``). The run ends at the end of the match (ring flag), after ``--idle-s`` without a frame, on the stop
  file (``<trace dir>/STOP``), on Ctrl-C (which first disarms the actuator) or when the match header changes.
* ``practice``: launches the game with the recorder dylib (``practice.PracticeGame.launch``, features
  ``trace,ring,screen,input``, no online variable), walks it into a Battle School practice match with ``--loadout``
  (``practice.Navigator.enter_practice``; the navigation's clicks happen also with ``--dry-run``), runs exactly what
  ``live`` runs on that match (the guard must accept it: offline Training) until the match ends, ``--max-ticks`` or a
  stop, then leaves the match (``leave_match``: the Quit? flag, SURRENDER? YES, home; on a match that ended by itself
  only the end screen's home) and quits the game. An unknown screen anywhere: the ``unknown_*.png`` shot and the
  ``nav.jsonl`` row in ``--nav-dir`` (default ``<trace dir>/practice_nav``), the game quit, exit 4. The summary gets a
  ``practice`` block (loadout picked / seen, nav log, how it left, how the game was quit).
* ``arena``: one live online Battle Arena match in Yellow Stadium, the lowest arena. One ``--session-dir`` per match (default
  ``game_data/live_sessions/arena_<UTC start>/``, printed, created when the attempt is recorded): every per-session
  path not given explicitly defaults into it (:data:`ARENA_SESSION_PATHS`: ``traces/``, ``nav/``, ``summary.json``,
  ``lat.jsonl``, ``dec.jsonl.gz``, ``act.jsonl``; the once file ``nav/arena_once.json``; the stop file
  ``traces/STOP``). Refused unless ``--armed --online`` (no ``--allow-private`` / ``--allow-mode`` /
  ``--matches``), the once file (``--once-file``, default ``<nav dir>/arena_once.json``) records no started match and
  fewer than 3 launches, the dylib's mode file says ``matchmaking`` and the line ``I accept the ban risk`` is typed
  (``--accept-ban-risk LINE`` gives it for both locks without a prompt). Launches with
  ``BTDB_TRACE_ALLOW_ONLINE=matchmaking`` + ``BTDB_TRACE_ONLINE_FILE=1`` (``practice.PracticeGame.launch``
  ``allow_matchmaking``), walks main menu -> Quick Play -> BATTLE ARENAS -> the carousel paged LEFT to its first
  view (page dot 1 lit, the left card checked against ``nav_arena_7.png``; blind: stop) -> the left card (Yellow
  Stadium) -> matchmaking (``--queue-s``) -> the lobby (``--loadout`` picked, READY!) -> the match
  (``practice.Navigator.enter_arena``), runs what ``live --armed --online`` runs until the match ends, leaves, quits.
  ``--shots-dir`` (``screen_calibration/lobby/``) is a read-only reference set (``nav_arena_7.png``); the run's
  shots (not when blind: ``lobby_loadout.png`` before READY, ``nav_*.png``, ``unknown_*.png``) go to the session's
  nav dir; only ``tools/take_lobby_shots.py`` writes the reference set. From the READY press until the end /
  rematch screen is left the run reads the memscreen ring only: no capture, no PNG, no window listing (the session's
  window is the last pre-READY capture's, ``PracticeGame.match_window``), no activation; the game exiting after the match is a normal end
  (``left``: ``game exited after the match``). The summary gets an ``arena``
  block; each match summary a ``final`` block (:func:`final_state`). Once the match started (a normal end, the
  bot's error or Ctrl-C), after the quit: the match reading (``tools/match_reading.py``) of the session folder
  (``--session-dir``) with the newest ``<session>/traces/validation/*.btrace``, written to
  ``<session>/reading.md`` (:func:`write_reading`; never raises, a failure is the file's header), and one line
  naming it with the class and the first fix; ``--no-reading`` turns it off. ``--overlay`` (default on for
  ``arena``, off for ``practice``): right after the launch the overlay child ``python -m bloonsim.live.overlay
  --session <session dir>`` over the game window (:func:`start_overlay`; its pid in the nav.jsonl ``overlay`` row, its output
  ``<nav dir>/overlay.log``), terminated after the game's quit, also on Ctrl-C or an error (:func:`stop_overlay`).
* ``probe``: the same feed and actuator with :class:`ProbePlayer` instead of the decision player: a cheap loadout
  tower on the first legal book spot, a targeting cycle on it, its sale, one action every ``--interval-s`` (2 s),
  ``--count`` actions; each actuation row holds the decision frame's source time, the input times and the verifying
  frame's source time (frame -> input -> verified effect).
* ``replay``: the whole chain on a recorded trace with ``DryRunBackend`` and the memory planner (``--fast``: the
  trace's tick clock, lockstep, every action planned on the caller's thread at submit): every action the bot issues
  is planned and plan errors are counted by kind (exit 1 when there is one); the verifier is not judged (a recording
  does not contain our actions). An action the game itself would refuse on the plan's Observation (a power still
  cooling down: ``actuate.power_refusal``) is a rejection (``rejected`` by reason), not a plan error. ``--calib
  synthetic``: the bloonsim UI layout (``screen.layout.sim_ui_layout``) on the trace's map, our side.

Exit codes: 0 done, 1 replay plan errors, 2 no feed / bad calibration file, 3 refused (guard, confirmation,
calibration or window mismatch, stop file present), 4 ``practice``: the game could not be launched or navigated (the
game was quit).

**Session log** (docs/live/ACCOUNT_SAFETY_2026-11-01.md §4.6): every invocation makes one session id
(:func:`new_session_id`); it is the ``session`` field of every latency and actuation row, of the decision log's
``header`` / ``summary`` records, and the summary's ``session`` block (:func:`session_block`: the dylib mode file,
the recorder log's path and byte range, the trace header, map / mode / live_online / our slot, start and end wall
time, actions by kind, the stop reason, the log paths). ``tools/live_session_report.py`` reads it.
"""

from __future__ import annotations

import json
import math
import secrets
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from bloonsim.btv.inproc import InProcBackend
from bloonsim.live.actuate import (DEFAULT_ALLOW_MODES, ONLINE_CONFIRM, GuardResult, MemoryActionPlanner,
                                   OfflineGuard, ScreenActuator, ToggleTracker)
from bloonsim.live.enact import MemoryEnactor
from bloonsim.players.scripted import SPOT_MARGIN_PX  # [dec-spot-margin-2] the live bot's scored-spot margin
from bloonsim.screen.actuator import AsyncExecutor, DryRunBackend, Timing

#: the typed confirmation of ``--armed --allow-private`` (E5 option b, §7 Q2)
PRIVATE_CONFIRM = "private match against my own second account"
DEFAULT_TRACE_DIR = "game_data/traces"
EXIT_OK, EXIT_PLAN_ERRORS, EXIT_NO_FEED, EXIT_REFUSED, EXIT_NAV = 0, 1, 2, 3, 4
#: verification waits for frames published up to this long after the timeout (the file channel delivers 0.5-1.5 s
#: late; the ring 0-2 ticks)
PUBLISH_SLACK_S = {"ring": 0.5, "ring>file": 2.0, "file": 2.0}
#: the recorder build's mode file (``build.py --matchmaking-mode`` writes ``matchmaking``; absent today)
MODE_FILE = Path(__file__).resolve().parents[2] / "tools" / "trace" / "build" / "btdb_recorder.mode"


class Refused(RuntimeError):
    """An armed run that must not start (the reason is printed, exit 3)."""


# ------------------------------------------------------------------------------------------------------------------
# the guard for a live reader
# ------------------------------------------------------------------------------------------------------------------
def guard_reader(reader: Any, *, allow_modes: Sequence[str] = DEFAULT_ALLOW_MODES, allow_private: bool = False,
                 retries: int = 10, wait_s: float = 0.5, **online: Any) -> GuardResult:
    """``OfflineGuard.check`` for the match ``reader`` (``open_live``'s) delivers: the live header (ring or file)
    and the trace file's match record, notes and setup records (re-read a few times: the file is being written).
    ``online``: the guard's ``allow_online`` / ``online_line`` / ``mode_file``."""
    path = getattr(reader, "path", None)
    if path is None:
        return GuardResult(False, "the feed has no trace file: the match records cannot be read")
    header = getattr(reader, "header", None)
    res = OfflineGuard.check_trace(path, header=header, allow_modes=allow_modes, allow_private=allow_private,
                                   **online)
    k = 0
    while not res.ok and res.reason.startswith("cannot read") and k < retries:
        time.sleep(wait_s)
        k += 1
        res = OfflineGuard.check_trace(path, header=header, allow_modes=allow_modes, allow_private=allow_private,
                                       **online)
    return res


class WindowInput:
    """The armed backend: the planner's screen points (global pt) -> the in-process ring's window points
    (``InProcBackend.coords == "window"``: the capture frame's top-left = the CGWindow bounds with the title bar), i.e.
    ``pt - (window.x_pt, window.y_pt)`` with ``window()`` = the calibration's current ``geometry.WindowInfo`` (moved
    to the live window by :func:`refresh_window`). A point outside the window is refused (``ValueError``), never
    sent."""

    def __init__(self, inner: Any, window: Callable[[], Any]) -> None:
        self.inner = inner
        self.window = window

    def _pt(self, x: float, y: float) -> tuple[float, float]:
        w = self.window()
        if w.w_pt and w.h_pt and not w.contains_pt(x, y):
            raise ValueError(f"input point {x:.1f},{y:.1f} outside the game window "
                             f"({w.x_pt:.0f},{w.y_pt:.0f} {w.w_pt:.0f}x{w.h_pt:.0f})")
        return float(x) - float(w.x_pt), float(y) - float(w.y_pt)

    def move(self, x: float, y: float) -> None:
        self.inner.move(*self._pt(x, y))

    def click(self, x: float, y: float, button: str = "left") -> None:
        self.inner.click(*self._pt(x, y), button)

    def down(self, x: float, y: float) -> None:
        self.inner.down(*self._pt(x, y))

    def up(self, x: float, y: float) -> None:
        self.inner.up(*self._pt(x, y))

    def key(self, name: str) -> None:
        self.inner.key(name)

    def sleep(self, seconds: float) -> None:
        self.inner.sleep(seconds)


def _input_backend(armed: bool, guard: GuardResult | None, *, echo: bool = True,
                   window: Callable[[], Any] | None = None, wrap: Callable[[Any], Any] | None = None) -> Any:
    """The input backend: ``DryRunBackend`` unless ``armed``; armed only for a match whose ``OfflineGuard.check``
    passed: the in-process ring (the only ``InProcBackend`` of ``bloonsim/live``) behind :class:`WindowInput`
    (``wrap``: another wrapper of the ring, ``--ui``'s :class:`UIWindowInput`), once its segment is live
    (``InProcBackend.status``: attached, active, not dormant, heartbeat)."""
    if not armed:
        return DryRunBackend(echo=echo)
    if guard is None or not guard.ok:
        raise Refused(f"refusing --armed: {guard.reason if guard is not None else 'no guard result'}")
    if window is None and wrap is None:
        raise Refused("refusing --armed: no game window (the in-process input needs the window origin)")
    inner = InProcBackend()
    ok, why = inner.status()
    if not ok:
        raise Refused(f"refusing --armed: the in-process input (/btdb_input) is not ready: {why}")
    return wrap(inner) if wrap is not None else WindowInput(inner, window)


# ------------------------------------------------------------------------------------------------------------------
# --ui: the game's own UI tree (ui_tree / navigator2 / enact_ui) in place of the calibration and the fixed points
# ------------------------------------------------------------------------------------------------------------------
class LazyUITree:
    """The recorder's ``/btdb_ui`` tree (:class:`bloonsim.live.ui_tree.UITree`), attached on first use: the dylib
    publishes it once the client draws, so a read before that (or a segment of another layout) is ``None`` and the
    attach is tried again after ``retry_s``. ``names``: the trace's tower / power name tables (the HUD's power
    buttons); ``attach``: ``UITree.attach`` (tests pass a fake's)."""

    def __init__(self, *, names: Any = None, attach: Callable[..., Any] | None = None, retry_s: float = 1.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.names = names
        self._attach = attach
        self.retry_s = float(retry_s)
        self.clock = clock
        self.tree: Any = None
        self.error: str | None = None
        self._next_try = -math.inf

    def _get(self) -> Any:
        if self.tree is None and self.clock() >= self._next_try:
            fn = self._attach
            if fn is None:
                from bloonsim.live.ui_tree import UITree

                fn = UITree.attach
            try:
                self.tree = fn(names=self.names)
                self.error = None
            except (FileNotFoundError, ValueError, OSError) as e:
                self.error = f"{type(e).__name__}: {e}"
                self._next_try = self.clock() + self.retry_s
        return self.tree

    def snapshot(self) -> Any:
        t = self._get()
        if t is None:
            return None
        try:
            return t.snapshot()
        except ValueError as e:  # a layout mismatch: another recorder build
            self.error = f"{type(e).__name__}: {e}"
            return None

    def to_window(self, x: float, y: float) -> tuple[float, float] | None:
        t = self._get()
        return None if t is None else t.to_window(x, y)

    def geometry(self) -> Any:
        return ui_geometry(self._get())

    def close(self) -> None:
        close = getattr(self.tree, "close", None)
        if callable(close):
            close()


def ui_geometry(ui: Any) -> Any:
    """The window geometry of a UI tree source (``geometry()``; ``FakeUITree.geometry_``), None when unknown."""
    if ui is None:
        return None
    g = getattr(ui, "geometry", None)
    if callable(g):
        try:
            return g()
        except Exception:  # noqa: BLE001 - an unreadable header is "unknown"
            return None
    return getattr(ui, "geometry_", None)


def geometry_unusable(g: Any) -> str | None:
    """Why geometry ``g`` cannot map a point (``Geometry.unusable_reason``), None when it can. Only the mapping
    matters: input goes through the in-process ring, so the window's occlusion / key / main / app-active / Space /
    overlay state never refuses a point (ui-no-focus-hold)."""
    fn = getattr(g, "unusable_reason", None)
    if callable(fn):
        return fn()
    usable = getattr(g, "usable", None)
    return "no input mapping" if callable(usable) and not usable() else None


class UIWindowInput:
    """The armed ``--ui`` backend: the enactor's points are window points already (``ui_tree.game_to_window``: the
    in-process ring's space), so nothing is added; a point outside the tree's current window (0..win_w, 0..win_h)
    or with no / an unknown geometry (:func:`geometry_unusable`) is refused (``ValueError``), never sent. The window
    being occluded, inactive, not key or on another Space is no refusal: the ring does not need focus."""

    def __init__(self, inner: Any, ui: Any) -> None:
        self.inner = inner
        self.ui = ui

    def _pt(self, x: float, y: float) -> tuple[float, float]:
        g = ui_geometry(self.ui)
        if g is None:
            raise ValueError(f"input point {x:.1f},{y:.1f}: the UI tree has no window geometry")
        why = geometry_unusable(g)
        if why is not None:  # the mapping unknown; occluded / not key / inactive / other Space do not matter (ring)
            raise ValueError(f"input point {x:.1f},{y:.1f}: the window geometry is unknown ({why})")
        if not (0.0 <= float(x) < float(g.win_w) and 0.0 <= float(y) < float(g.win_h)):
            raise ValueError(f"input point {x:.1f},{y:.1f} outside the game window ({g.win_w:.0f}x{g.win_h:.0f})")
        return float(x), float(y)

    def move(self, x: float, y: float) -> None:
        self.inner.move(*self._pt(x, y))

    def click(self, x: float, y: float, button: str = "left") -> None:
        self.inner.click(*self._pt(x, y), button)

    def down(self, x: float, y: float) -> None:
        self.inner.down(*self._pt(x, y))

    def up(self, x: float, y: float) -> None:
        self.inner.up(*self._pt(x, y))

    def key(self, name: str) -> None:
        self.inner.key(name)

    def sleep(self, seconds: float) -> None:
        self.inner.sleep(seconds)


def _ui_input_backend(armed: bool, guard: GuardResult | None, *, echo: bool, ui: Any) -> Any:
    """:func:`_input_backend` for ``--ui``: the same refusals, the ring behind :class:`UIWindowInput` (no
    calibration window)."""
    return _input_backend(armed, guard, echo=echo, wrap=lambda inner: UIWindowInput(inner, ui))


#: texts of the hands-off screens in the match (screens_spec: match-opponent-disconnected / match-our-reconnecting /
#: match-disconnect-screen)
DISCONNECT_TEXT = r"opponent has disconnected|opponent disconnected|reconnect|lost connection|you have disconnected"


class UIStopHook:
    """``LiveLoop.stop_fn`` for ``--ui``: a reason while the UI tree shows a disconnect / reconnecting screen (a
    catalogue class of role ``popup_disconnect``, or a visible text of :data:`DISCONNECT_TEXT`: whole texts since
    ui-tree-2), else None. The loop then submits nothing (hands off: the surrender flow would give us the loss) and
    logs the reason. Classified once per snapshot. The window state (occluded, minimised, not key, inactive, another
    Space, the overlay) is never a stop (ui-no-focus-hold): input goes through the in-process ring, which needs no
    focus; an unknown geometry refuses the point itself (:class:`UIWindowInput`)."""

    def __init__(self, ui: Any, catalogue: Any = None) -> None:
        import re

        self.ui = ui
        self.cat = catalogue
        self.rx = re.compile(DISCONNECT_TEXT, re.I)
        self._snap: Any = None
        self._why: str | None = None
        self.hits = 0

    def __call__(self) -> str | None:
        snap = self.ui.snapshot() if self.ui is not None else None
        if snap is None:
            return None
        if snap is self._snap:
            return self._why
        self._snap, self._why = snap, self._reason(snap)
        if self._why:
            self.hits += 1
        return self._why

    def _reason(self, snap: Any) -> str | None:
        if self.cat is None:
            from bloonsim.live.screens import default_catalogue

            self.cat = default_catalogue()
        try:
            c = self.cat.classify(snap)
        except Exception:  # noqa: BLE001 - a snapshot the catalogue cannot read: the texts still count
            c = None
        if c is not None and "popup_disconnect" in (c.role, c.screen_role):
            return f"disconnect screen {c.popup_cls or c.cls}"
        for w in getattr(snap, "widgets", ()) or ():
            t = str(getattr(w, "text", "") or "")
            if t and getattr(w, "visible", True) and self.rx.search(t):
                return f"disconnect text {t[:60]!r}"
        return None


class UIGame:
    """``--ui`` navigation for ``practice`` / ``arena``: the :class:`practice.PracticeGame` (process, log, quit,
    loadout check) whose walk into the match and out of it is :class:`navigator2.Navigator2` over the UI tree
    (``tree``; ``input``: the world's guarded in-process backend, window points). Memory only: there is no fallback
    to the old navigator and no capture on this path (no ``grab``, no ``wait_window_onscreen``, no PNG); the old
    navigator object (``game.nav``) only keeps the flags the run reads (``lobby_reached``, ``started``) and the
    process check. The tree not published within ``tree_wait_s``, a stuck goal, or a click on a screen no real ui
    tree record holds (``require_observed``; ``observed``: class -> record) is a :class:`practice.Abort`
    (``EXITED``, hard, when the process is gone). ``record_dir``: :meth:`observe` writes the ui tree records there."""

    def __init__(self, game: Any, *, tree: Any, input: Any = None, config: Any = None,
                 echo: Callable[[str], None] | None = None, observed: dict[str, str] | None = None,
                 record_dir: Path | None = None) -> None:
        from bloonsim.live.navigator2 import NavConfig, Navigator2

        self.game = game
        self.nav = game.nav
        self.tree = tree
        w = game.world
        t = game.nav.t
        cfg = config or NavConfig(queue_s=float(t.queue_s), match_start_s=float(t.match_start_s))
        self.nav2 = Navigator2(tree, input if input is not None else w.backend, log=game.log, clock=w.clock,
                               sleep=w.sleep, config=cfg, echo=echo or getattr(game.nav, "echo", None),
                               require_observed=True, observed=observed, record_dir=record_dir)
        self.results: list[Any] = []
        self._loadout: tuple[str, ...] = ()

    #: how long a navigation step is retried after errors / stuck verdicts while the game is alive (never left)
    RETRY_S = 900.0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.game, name)

    # ---- the goals ----
    def _goal(self, step: str, fn: Callable[[], Any], *, retry: bool = True) -> Any:
        """``fn`` run to its result; a stuck verdict / an error is retried over the current state for up to
        :attr:`RETRY_S` (``retry`` False: the first one stops the step, as :class:`practice.Abort`)."""
        from bloonsim.live import practice as PR
        from bloonsim.live.navigator2 import NavigationStuck

        self.nav.check_alive()
        # a stuck navigation or a code error while the game is alive is logged and the step run again over the state
        # as it is now, for up to RETRY_S
        t0 = self.game.world.clock()
        tries = 0
        while True:
            tries += 1
            try:
                r = fn()
                break
            except NavigationStuck as e:
                self._dead_check()
                self.game.log.row("ui_goal_retry", step=step, tries=tries, why=f"stuck: {e}",
                                  role=str(getattr(e, "role", "UNKNOWN") or "UNKNOWN"))
                if not retry or self.game.world.clock() - t0 > self.RETRY_S:
                    raise PR.Abort(f"{step}: {e}", str(getattr(e, "role", "UNKNOWN") or "UNKNOWN")) from e
            except (PR.Abort, KeyboardInterrupt):
                raise
            except Exception as e:  # noqa: BLE001 - logged, the step run again while the game is alive
                self.game.log.row("error", step=step, error=f"{type(e).__name__}: {e}", tries=tries)
                self._dead_check()
                if not retry or self.game.world.clock() - t0 > self.RETRY_S:
                    raise PR.Abort(f"{step}: {type(e).__name__}: {e}", "UNKNOWN") from e
            finally:
                if self.nav2.match_seen and self.nav.lobby_reached:
                    self.nav.started = True  # a match screen after the lobby: the one match
            self.game.world.sleep(1.0)
        self.results.append(r)
        self.game.log.row("ui_goal", step=step, ok=r.ok, role=r.role, why=r.why, via=r.via, steps=r.steps)
        if not r.ok:
            self._dead_check()
            raise PR.Abort(f"{step}: {r.why}", r.role)
        return r

    def _dead_check(self) -> None:
        """The game gone: the hard ``EXITED`` :class:`practice.Abort` (raised by the old navigator's check)."""
        self.nav.check_alive()

    #: lobbies that closed before the match (the opponent left / a disconnect alert) re-entered at most this many
    #: times; the game is left for it only when no match came after all of them
    LOBBY_RETRIES = 5

    def _into_match(self, loadout: Sequence[str] | None, first: Callable[[], Any], step: str) -> Any:
        from bloonsim.live import practice as PR

        self._loadout = tuple(loadout or ())
        tries = 0
        while True:
            tries += 1
            r = self._goal(step, first)
            self.nav.lobby_reached = True
            try:
                self._goal("pick loadout", lambda: self.nav2.pick_loadout(list(self._loadout)))
                self.nav.enter_match()
                r = self._goal("wait match start", self.nav2.wait_match_start)
            except PR.Abort as e:
                if self.nav2.match_seen or (self.nav2.last is not None
                                            and getattr(self.nav2.last, "role", "") in ("game", "popup_rules")):
                    # the match is on: whatever the lobby step reported, the session plays it
                    self.game.log.row("ui_into_match_anyway", step=step, why=str(e)[:200])
                    break
                closed = "the lobby closed" in str(e) or "opponent left" in str(e) or "declined" in str(e)
                if not closed or self.nav.started or tries >= self.LOBBY_RETRIES:
                    raise
                self.game.log.row("ui_lobby_closed_retry", step=step, tries=tries, why=str(e)[:200])
                self.nav.exit_match("the lobby closed before the match: entering the arena again")
                self.nav.lobby_reached = False
                continue
            break
        self.nav.started = True
        self.game.check_loadout(self._loadout)
        return r

    def observe(self) -> Any:
        """The read-only observe walk (no match, nothing armed): the real ui tree records into ``record_dir``. One
        walk, not retried: a stop (a screen with no button to walk on) ends the observation, it is no match to
        keep alive."""
        return self._goal("observe", self.nav2.observe, retry=False)

    def powers(self, out: Path, want: Sequence[str], *, equip: bool = False) -> Any:
        """The POWERS & TOWERS walk (:meth:`navigator2.Navigator2.powers`), not retried."""
        return self._goal("powers", lambda: self.nav2.powers(out, want, equip=equip), retry=False)

    def to_main_menu(self) -> Any:
        return self._goal("main menu", self.nav2.to_main_menu, retry=False)

    def enter_arena(self, loadout: Sequence[str] | None = None, *, shots_dir: Path | None = None,
                    room: str | None = None) -> Any:
        from bloonsim.live import practice as PR

        return self._into_match(loadout, lambda: self.nav2.enter_arena(room or PR.ARENA_ROOM), "enter arena")

    def enter_practice(self, loadout: Sequence[str] | None = None) -> Any:
        return self._into_match(loadout, self.nav2.enter_practice, "enter practice")

    def leave_match(self, *, to_menu: bool = True, wait_end_s: float = 0.0, over: str | None = None) -> Any:
        r = self._goal("leave match", lambda: self.nav2.leave_match(wait_end_s, over))
        self.nav.exit_match("left the match (ui)")
        if to_menu and r.role != "menu":
            r = self._goal("main menu", self.nav2.to_main_menu)
        return r


def ui_game(a: Any, game: Any) -> Any:
    """``game`` itself, or with ``--ui`` its :class:`UIGame` (the tree: the game's ``ui_tree`` when a test planted
    one, else ``a.ui_tree_factory`` / :class:`LazyUITree`; the input: ``ui_input`` or the world's backend)."""
    if not getattr(a, "ui", False):
        return game
    tree = getattr(game, "ui_tree", None)
    if tree is None:
        factory = getattr(a, "ui_tree_factory", None) or (lambda names=None: LazyUITree(names=names))
        tree = factory(names=None)
    game.log.row("ui_navigation", tree=str(getattr(tree, "source", None) or type(tree).__name__))
    rd = getattr(a, "ui_record_dir", None)
    return UIGame(game, tree=tree, input=getattr(game, "ui_input", None),
                  observed=getattr(game, "ui_observed", None), record_dir=Path(rd) if rd else None)


# ------------------------------------------------------------------------------------------------------------------
# calibration and window
# ------------------------------------------------------------------------------------------------------------------
def load_calibration(spec: str, *, map_name: str, my_side: str, hotkeys: str = "layout",
                     deselect: str = "layout") -> Any:
    """``spec``: a calibration file (``screen.calibrate.Calibration``) or ``synthetic`` (the bloonsim UI layout and
    geometry on ``map_name``, our side ``my_side``: the replay's stand-in). ``hotkeys`` (``layout`` | ``on`` |
    ``off``) / ``deselect`` (``layout`` | ``escape`` | ``click_empty`` | ``none``) override the layout's client
    options (§7 Q6: unconfirmed until the user's session)."""
    from dataclasses import replace

    from bloonsim.screen.calibrate import Calibration

    if spec == "synthetic":
        from bloonsim.screen.geometry import sim_ui_geometry
        from bloonsim.screen.layout import sim_ui_layout

        cal = Calibration(sim_ui_geometry(), sim_ui_layout(), map_name, my_side)
    else:
        cal = Calibration.load(spec)
    opts = dict(cal.layout.options)
    if hotkeys != "layout":
        opts["use_hotkeys"] = hotkeys == "on"
    if deselect != "layout":
        opts["deselect"] = deselect
    if opts != dict(cal.layout.options):
        cal.layout = replace(cal.layout, options=opts)
    return cal


def check_calibration(cal: Any, *, map_name: str, my_side: str) -> list[str]:
    """What does not match between the calibration and the match (empty: fine)."""
    out = []
    if str(cal.map_name) != str(map_name):
        out.append(f"calibration map {cal.map_name!r} != the match's map {map_name!r}")
    if str(cal.my_map_side) != str(my_side):
        out.append(f"calibration side {cal.my_map_side!r} != our field's map side {my_side!r}")
    return out


def calib_path(spec: str, *, map_name: str, my_side: str) -> str:
    """``--calib`` with ``{map}`` / ``{side}`` filled from the match (any other text unchanged)."""
    if "{map}" not in spec and "{side}" not in spec:
        return spec
    return spec.replace("{map}", str(map_name)).replace("{side}", str(my_side))


FALLBACK_CALIB = "calib_tablet.json"


def calib_fallback(spec: str, path: str) -> str | None:
    """The file to load when a ``{map}`` / ``{side}`` spec's file ``path`` is missing: ``calib_tablet.json`` beside it
    (the tablet HUD and the field rectangle are the same on every map). None: no fallback (a plain spec, the file exists, or no tablet file)."""
    if ("{map}" not in spec and "{side}" not in spec) or Path(path).is_file():
        return None
    fb = Path(path).parent / FALLBACK_CALIB
    return str(fb) if fb.is_file() else None


def retarget_calibration(cal: Any, *, map_name: str, my_side: str) -> list[str]:
    """A map-independent calibration (the fallback) set to this match: ``map_name`` = the match's map; when our map
    side differs from the calibrated one, the two field origins are swapped so our field stays the screen-left one
    (§3: our field is drawn on the left). Returns what changed (for the log)."""
    from dataclasses import replace

    notes = []
    if str(cal.map_name) != str(map_name):
        notes.append(f"map {cal.map_name} -> {map_name}")
        cal.map_name = str(map_name)
    if str(cal.my_map_side) != str(my_side):
        fo = dict(cal.geometry.field_origin)
        if set(fo) >= {"left", "right"}:
            fo["left"], fo["right"] = fo["right"], fo["left"]
            cal.geometry = replace(cal.geometry, field_origin=fo)
        notes.append(f"side {cal.my_map_side} -> {my_side} (field origins swapped: ours stays screen-left)")
        cal.my_map_side = str(my_side)
    return notes


def refresh_window(cal: Any, finder: Callable[[], Any] | None) -> str | None:
    """Move the calibration's window to where the game window is now (``finder``: ``backends.find_game_window``).
    Returns a problem (None: fine): no window, or a size other than the calibrated one (recalibrate)."""
    from bloonsim.screen.geometry import WindowInfo

    if finder is None:
        return "no window finder"
    try:
        win = finder()
    except Exception as e:  # noqa: BLE001 - reported
        return f"window lookup failed: {type(e).__name__}: {e}"
    if not win:
        return "the game window was not found"
    old = cal.geometry.window
    if old.w_pt and old.h_pt and (abs(float(win["w"]) - old.w_pt) > 1.0 or abs(float(win["h"]) - old.h_pt) > 1.0):
        return (f"the game window is {win['w']:.0f}x{win['h']:.0f} pt, calibrated at {old.w_pt:.0f}x{old.h_pt:.0f}: "
                f"recalibrate")
    nw = WindowInfo(float(win["x"]), float(win["y"]), float(win["w"]), float(win["h"]), old.backing_scale,
                    win.get("id"), str(win.get("owner", "")), str(win.get("title", "")))
    cal.geometry = cal.geometry.with_window(nw)
    return None


# ------------------------------------------------------------------------------------------------------------------
# building the actuator
# ------------------------------------------------------------------------------------------------------------------
def planner_for(cal: Any, gd: Any, importer: Any, slot: int, *, verify_timeout_s: float = 1.0,
                toggles_start: str = "off") -> MemoryActionPlanner:
    """The memory planner for our slot: the shop order = our loadout's tower order, the power buttons = our power
    trackers' order (both assumed to be the HUD's order: §7b)."""
    cfg = importer.ctx.config
    loadout = tuple(cfg.loadouts[slot].towers)
    powers = tuple(t.power for t in importer.ms.players[slot].powers)
    return MemoryActionPlanner(cal, gd, loadout, powers, Timing(), tracker=ToggleTracker(toggles_start),
                               verify_timeout_s=verify_timeout_s, importer=importer)


def build_actuator(feed: Any, planner: MemoryActionPlanner, backend: Any, *, dry_run: bool,
                   guard: GuardResult | None, log_path: str | None, stop_file: str | Path | None, clock: Callable[[], float],
                   max_rate_s: float | str | None = "pro", max_actions: int | str | None = "pro",
                   synchronous: bool = False,
                   verify: bool = True, sleep: Callable[[float], None] = time.sleep, publish_slack: float = 1.0,
                   echo: Callable[[str], None] | None = None, session: str | None = None) -> ScreenActuator:
    """``AsyncExecutor`` (no retry: an unverified action may have happened; the next decision sees the truth) on
    ``backend`` behind the actuator's input gate; ``session``: the id every actuation row carries."""
    ex = AsyncExecutor(backend, planner, retries=0, clock=clock, sleep=sleep, verify=verify,
                       start=not synchronous, publish_slack=publish_slack)
    act = ScreenActuator(feed, ex, log_path=log_path, max_rate_s=max_rate_s, max_actions=max_actions,
                         stop_file=stop_file, dry_run=dry_run, guard=guard, clock=clock, synchronous=synchronous,
                         echo=echo)
    act.session = session
    return act


class RunFeed:
    """The feed as ``LiveLoop`` sees it, plus ``done``: the stop file, the ring's match-ended flag, a game-over frame,
    a changed match header (the actuator is disarmed), ``idle_s`` without a frame, or ``until()`` (the probe is
    through).

    Game over: the recorder raises the ring's ended flag only from ``end_match``, i.e. when ``CGameScreen::Process``
    next sees other game objects (the next match) or at exit, so in an online match it does not fire at the match's
    end. A game-over frame ends the run as "match ended" at
    that frame (``end_detail`` says which); ``idle_s`` stays the backstop. Game over = a slot's ``over2``
    (CGame+0xe16) going 0 -> 1 during the run, or its lives at 0 after they were seen above 0, held on ``confirm_n``
    consecutive snapshots spanning at least ``confirm_s`` of trace time (ticks at 60 per second); only then is the
    run ended and the actuator disarmed. A candidate that goes away first resets the count, the run goes on and
    ``notes`` gets one line. An over2 already set on the slot's first frame of the run is ignored for the whole run.
    ``over1`` (CGame+0xe15) does not end the run: a recorded Arena trace (riverside, 2026-11-05 172851) has it pulse
    to 1 on both slots for one frame at t21893 in round 19 (lives 147 / 73, over2 0, back to 0 at t21973).

    What the flags do in the recorded traces (first frame, then changes):
    - over2 is the end-of-match flag: 0 at tick 1 everywhere; E10 match 1 (online Arena) 0 -> 1 on both slots at
      tick 4155 with slot 0 lives 0 (the client kept stepping to 4358); wattle_resorts Assault (online) 0 -> 1 at
      17973 with lives 0; the 2026-11-02 Battle School practice traces (marsh, mondrian) 0 -> 1 with lives above 0
      (the match left by surrender), so it is set by any end, not only by lives 0.
    - over1 is a start-of-match flag, not a game over: park Training 2026-10-17 (163257, the fork-config test trace)
      has over1 = 1 on both slots from tick 1 to 551 with lives 150, then 0 for the rest; every other trace read
      (Training, Sandbox, Assault, E10 Arena, Battles TV supermonkey Arena / dreadbloon Assault) has it 0 throughout.
    - Battles TV replays set neither flag (they stop at their last tick, the loser alive); Sandbox reaches lives 0
      without either flag (live runs do not play Sandbox)."""

    def __init__(self, feed: Any, *, stop_file: Path | None = None, idle_s: float = 30.0,
                 actuator: ScreenActuator | None = None, until: Callable[[], bool] | None = None,
                 confirm_n: int = 3, confirm_s: float = 0.5) -> None:
        self.feed = feed
        self.confirm_n = max(1, int(confirm_n))
        self.confirm_s = max(0.0, float(confirm_s))
        self.stop_file = stop_file
        self.idle_s = float(idle_s)
        self.actuator = actuator
        self.until = until
        self.reader = getattr(feed, "reader", None)
        h = getattr(self.reader, "header", None)
        self.match_header = (h or {}).get("match") if isinstance(h, dict) else None
        self.t_last = feed.clock()
        self.ended: str | None = None
        self.end_detail: str | None = None
        self._lives_seen: set[int] = set()
        self._flags_first: dict[tuple[int, str], bool] = {}  # (slot, flag) -> set on the slot's first frame
        # slot -> [first tick, last tick, snapshots, first description] of a game-over candidate not yet confirmed
        self._cand: dict[int, list[Any]] = {}
        self._over1_last: dict[int, bool] = {}
        self.notes: list[str] = []  # pulses ignored (one line each, capped at NOTES_MAX)

    def __getattr__(self, name: str) -> Any:
        if name == "feed":
            raise AttributeError(name)
        return getattr(self.feed, name)

    def _end(self, why: str, detail: str | None = None) -> bool:
        if self.ended is None:
            self.ended = why
            self.end_detail = detail
            if self.actuator is not None and why != "probe done":
                self.actuator.disarm(f"{why} ({detail})" if detail else why)
        return True

    NOTES_MAX = 50
    TICKS_PER_SECOND = 60  # = loop.TICKS_PER_SECOND (trace time of a frame tick)

    def _note(self, line: str) -> None:
        if len(self.notes) < self.NOTES_MAX:
            self.notes.append(line)
        elif len(self.notes) == self.NOTES_MAX:
            self.notes.append("... further pulses not listed")

    def _game_over(self, st: Any) -> str | None:
        """The game-over candidate confirmed by the newest snapshot, described, or None. A candidate = a slot's over2
        risen during the run or its lives at 0 after they were seen above 0; confirmed once it held on ``confirm_n``
        consecutive snapshots (a snapshot repeating the slot's last frame tick is not counted) spanning at least
        ``confirm_s`` of trace time. over1 rising is only noted."""
        snap = getattr(getattr(st, "estimate", None), "snapshot", None)
        frames = getattr(snap, "frames", None) or {}
        for s in sorted(frames):
            fr = frames[s]
            f = getattr(fr, "frame", None) or {}
            lives = (getattr(fr, "player", None) or {}).get("lives")
            if lives is not None and lives > 0:
                self._lives_seen.add(s)
            o1, o2 = f.get("over1"), f.get("over2")
            tick = getattr(fr, "tick", None)
            if tick is None:
                tick = getattr(snap, "tick", None)
            what = f"slot {s} over1 {o1} over2 {o2} lives {lives}"
            b1 = bool(o1)
            if b1 and self._over1_last.get(s) is False:  # 0 -> 1 during the run: never a game over
                self._note(f"game-over flag pulse ignored at tick {tick}: {what} (over1 never ends the run)")
            self._over1_last[s] = b1
            first = self._flags_first.setdefault((s, "over2"), bool(o2))
            cand = (bool(o2) and not first) or (lives is not None and lives <= 0 and s in self._lives_seen)
            c = self._cand.get(s)
            if not cand:
                if c is not None:
                    del self._cand[s]
                    self._note(f"game-over flag pulse ignored at tick {c[0]}: {c[3]} (held {c[2]} snapshot(s) to "
                               f"tick {c[1]}, gone at tick {tick})")
                continue
            t = tick / self.TICKS_PER_SECOND if isinstance(tick, (int, float)) else float(self.feed.clock())
            if c is None:
                c = self._cand[s] = [tick, tick, 0, what, t]
            if c[2] == 0 or tick is None or tick != c[1]:
                c[1] = tick
                c[2] += 1
            if c[2] >= self.confirm_n and t - c[4] >= self.confirm_s - 1e-9:
                return (f"game over at tick {c[0]}: slot {s} lives {lives}, over1 {o1} over2 {o2} "
                        f"(held {c[2]} snapshots to tick {tick})")
        return None

    @property
    def done(self) -> bool:
        if self.ended is not None:
            return True
        if self.stop_file is not None and self.stop_file.exists():
            return self._end(f"stop file {self.stop_file}")
        if self.reader is not None and getattr(self.reader, "ended", False):
            return self._end("match ended")
        h = getattr(self.reader, "header", None)
        if self.match_header is not None and isinstance(h, dict) and h.get("match") != self.match_header:
            return self._end("the match header changed")
        if self.until is not None and self.until():
            return self._end("probe done")
        if self.feed.clock() - self.t_last > self.idle_s:
            return self._end(f"no frame for {self.idle_s:g} s")
        return bool(getattr(self.feed, "done", False))

    def step(self, timeout: float = 5.0) -> Any:
        st = self.feed.step(timeout=min(float(timeout), max(0.05, self.idle_s)))
        self.t_last = self.feed.clock()
        if self.ended is None:
            over = self._game_over(st)
            if over is not None:  # confirmed: the actuator is disarmed before the loop sees this frame
                self._end("match ended", over)
        return st


class _SigintDisarm:
    """Ctrl-C disarms the actuator before anything else runs (then raises KeyboardInterrupt as usual)."""

    def __init__(self, actuator: ScreenActuator) -> None:
        self.actuator = actuator
        self.old: Any = None

    def __enter__(self) -> "_SigintDisarm":
        if threading.current_thread() is threading.main_thread():
            self.old = signal.getsignal(signal.SIGINT)

            def handler(signum: int, frame: Any) -> None:
                self.actuator.disarm("Ctrl-C")
                raise KeyboardInterrupt

            signal.signal(signal.SIGINT, handler)
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.old is not None:
            signal.signal(signal.SIGINT, self.old)


# ------------------------------------------------------------------------------------------------------------------
# the probe player
# ------------------------------------------------------------------------------------------------------------------
class ProbePlayer:
    """E1 / E6 latency probe (§3.9): instead of the decision player, one scripted action every ``interval_ticks``:
    ``place`` (the cheapest loadout tower on the first legal book spot of our side, else of a grid), ``target`` (the
    next targeting mode of the probe tower) and ``sell`` (the probe tower), in that cycle, restricted to ``kinds``;
    ``count`` actions in all. It decides from the request's Observation and its fork (the importer's state: the
    placement check); actions wait while the placed tower is not yet in our board (unverified). With ``ready`` (the
    actuator's ``idle``) the next action also waits until the previous one has its result: each action is measured
    on its own and the next targeting mode is read from the effect of the last, so an order is never issued while
    the previous one is still queued (the executor would drop it as superseded: no row to measure)."""

    ORDER = ("place", "target", "sell")

    def __init__(self, gd: Any, slot: int, *, kinds: Sequence[str] = ORDER, count: int = 10,
                 interval_ticks: int = 120, tol: float = 2.0, ready: Callable[[], bool] | None = None) -> None:
        bad = [k for k in kinds if k not in self.ORDER]
        if bad:
            raise ValueError(f"probe actions {bad}: one of {self.ORDER}")
        self.gd = gd
        self.slot = int(slot)
        self.kinds = [k for k in self.ORDER if k in kinds]
        self.count = int(count)
        self.interval = int(interval_ticks)
        self.tol = float(tol)
        self.ready = ready
        self.issued: list[tuple[int, str, Any]] = []
        self.next_tick: int | None = None
        self.k = 0
        self.tower_id: int | None = None
        self.placed: tuple[str, float, float] | None = None
        self.issue: Any = None  # LiveLoop sets it (early actions); the probe has none
        self.forks = None
        self.waits = 0

    @property
    def finished(self) -> bool:
        return len(self.issued) >= self.count

    def reset(self, info: Any) -> None:
        return None

    def _own(self, obs: Any) -> list[Any]:
        return list(obs.my_board.towers or ())

    def _spot(self, obs: Any, fork: Any, tower: str) -> tuple[float, float] | None:
        from bloonsim.engine.placement import can_place
        from bloonsim.maps_ai.book import load_book, side_spots

        side = fork.sides[self.slot]
        map_name = fork.config.map_name
        spots = side_spots(load_book(), map_name, side.map_side)
        cands = list(spots.get(tower, ())) + [p for t, ps in spots.items() if t != tower for p in ps]
        cands += [(float(x), float(y)) for y in range(20, 320, 12) for x in range(16, 240, 12)]
        for x, y in cands:
            try:
                if can_place(side, self.gd, map_name, tower, x, y).ok:
                    return float(x), float(y)
            except Exception:  # noqa: BLE001 - a bad spot is skipped
                continue
        return None

    def _next_mode(self, tv: Any) -> str | None:
        from bloonsim.ui.catalog import DEFAULT_CYCLE_MODES

        modes = list(DEFAULT_CYCLE_MODES)
        for m in self.gd.towers[tv.type_name].available_target_modes or ():
            if m not in modes:
                modes.append(m)
        cur = tv.targeting if tv.targeting in modes else modes[0]
        return modes[(modes.index(cur) + 1) % len(modes)] if len(modes) > 1 else None

    def _action(self, kind: str, obs: Any, fork: Any) -> Any:
        from bloonsim.match.actions import PlaceTower, SellTower, SetTargeting

        own = self._own(obs)
        if self.placed is not None and self.tower_id is None:
            name, x, y = self.placed
            hit = [t for t in own if t.type_name == name and math.hypot(t.x - x, t.y - y) <= self.tol]
            if hit:
                self.tower_id = int(hit[0].id)
        if self.tower_id is not None and not any(t.id == self.tower_id for t in own):
            self.tower_id, self.placed = None, None  # sold (or never placed)
        if kind == "place":
            if self.tower_id is not None or self.placed is not None:
                return "skip"
            loadout = [t for t in (obs.me.loadout_towers or ()) if t in self.gd.towers]
            if not loadout:
                return None
            pm = float(self.gd.rules.price_modifier)
            tower = min(loadout, key=lambda t: float(self.gd.towers[t].base_cost))
            if (obs.me.cash or 0.0) < float(self.gd.towers[tower].base_cost) * pm:
                return None
            spot = self._spot(obs, fork, tower)
            if spot is None:
                return None
            self.placed = (tower, spot[0], spot[1])
            return PlaceTower(tower, spot[0], spot[1])
        target = None
        if self.tower_id is not None:
            target = next((t for t in own if t.id == self.tower_id), None)
        elif "place" not in self.kinds and own:
            target = own[0]
        if target is None:
            return "skip" if "place" not in self.kinds and not own else None
        if kind == "target":
            mode = self._next_mode(target)
            return SetTargeting(int(target.id), mode) if mode is not None else "skip"
        if kind == "sell":
            if "place" not in self.kinds:
                return "skip"  # never sell a tower the probe did not place
            return SellTower(int(target.id))
        return None

    def decide(self, req: Any) -> tuple[list[Any], dict[str, Any]]:
        obs = req.obs
        tick = int(obs.tick)
        info = {"thinks": [], "rush_event": False, "decision_id": f"t{tick}", "decision_logged": None}
        if self.finished or (self.next_tick is not None and tick < self.next_tick):
            return [], info
        if self.ready is not None and self.issued and not self.ready():
            self.waits += 1  # the previous action has no result yet
            return [], info
        for _ in range(len(self.kinds)):
            kind = self.kinds[self.k % len(self.kinds)]
            a = self._action(kind, obs, req.fork)
            if a == "skip":
                self.k += 1
                continue
            if a is None:
                self.waits += 1
                return [], info
            self.k += 1
            self.issued.append((tick, kind, a))
            self.next_tick = tick + self.interval
            return [a], info
        return [], info


# ------------------------------------------------------------------------------------------------------------------
# the session log (ACCOUNT_SAFETY §4.6)
# ------------------------------------------------------------------------------------------------------------------
def new_session_id(now: float | None = None) -> str:
    """One id per invocation: the UTC start time and a short random suffix (``20261101T183005Z-3f9a1c``)."""
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now)) + "-" + secrets.token_hex(3)


def _utc(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class SessionSink:
    """The decision log's sink with the session id in its ``header`` and ``summary`` records."""

    def __init__(self, inner: Any, session: str | None) -> None:
        self.inner = inner
        self.session = session

    def write(self, record: dict[str, Any]) -> None:
        if self.session is not None and record.get("type") in ("header", "summary"):
            record = {**record, "session": self.session}
        self.inner.write(record)

    def close(self) -> None:
        self.inner.close()


def _recorder_log(trace_dir: str | None, trace: Any) -> dict[str, Any] | None:
    """The recorder's ``recorder.log`` (``<trace dir>/recorder.log``; the trace's folder or its parent) and its size
    now: the run does not write to it, the byte range ``size_at_start`` .. ``size_at_end`` holds this session's lines."""
    cands = [Path(trace_dir) / "recorder.log"] if trace_dir else []
    if trace:
        cands += [Path(str(trace)).parent / "recorder.log", Path(str(trace)).parent.parent / "recorder.log"]
    for p in cands:
        if p.is_file():
            return {"path": str(p), "size_at_start": p.stat().st_size, "size_at_end": None}
    return None


def session_block(a: Any, *, header: Any, cfg: Any, slot: int | None, t_start: float, recorder: Any,
                  stop: str | None, actuator: dict[str, Any] | None) -> dict[str, Any]:
    """The summary's ``session`` block (module docstring). ``header``: the trace / ring header; ``cfg``: the match's
    ``MatchConfig`` (None when the run was refused before the importer was read)."""
    h = header if isinstance(header, dict) else {}
    m = h.get("match") if isinstance(h.get("match"), dict) else {}
    replay = next((x[k] for x in (m, h) for k in ("replay_id", "match_id", "battles_tv_id") if x.get(k) is not None),
                  None)
    try:
        mode_file = MODE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        mode_file = None
    t_end = time.time()
    if recorder is not None and Path(recorder["path"]).is_file():
        recorder["size_at_end"] = Path(recorder["path"]).stat().st_size
    act = actuator or {}
    return {"id": getattr(a, "session", None), "cmd": getattr(a, "cmd", None), "argv": getattr(a, "argv", None),
            "start_utc": _utc(t_start), "end_utc": _utc(t_end), "start_unix": round(t_start, 3),
            "end_unix": round(t_end, 3), "mode_file": mode_file, "mode_file_path": str(MODE_FILE),
            "recorder_log": recorder,
            "trace_header": {k: h.get(k) for k in ("format", "version", "game", "uuid", "pid", "unix_time")},
            "match": dict(m), "replay_id": replay, "map": getattr(cfg, "map_name", None),
            "mode": None if cfg is None else str(cfg.mode), "live_online": m.get("live_online"), "slot": slot,
            "actions": int(act.get("rows", 0)), "by_kind": dict(act.get("by_kind") or {}), "stop": stop,
            "logs": {"latency": getattr(a, "latency_log", None), "decision": getattr(a, "decision_log", None),
                     "actuation": getattr(a, "actuation_log", None), "summary": getattr(a, "summary", None)}}


# ------------------------------------------------------------------------------------------------------------------
# commands
# ------------------------------------------------------------------------------------------------------------------
def _write_json(path: str | None, obj: Any) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(obj, indent=1, default=str) + "\n", encoding="utf-8")


def _close_player(lp: Any) -> None:
    forks = getattr(lp, "forks", None)
    if forks is not None:
        forks.close()
    log = getattr(getattr(lp, "player", None), "log", None)
    if log is not None:
        log.close()


def _open(a: Any, opener: Callable[..., Any] | None, out: Callable[[str], None]) -> tuple[Any, Any, int] | None:
    from bloonsim.live.feed import open_live
    from bloonsim.live.ring import RingError

    fn = opener or open_live
    try:
        return fn(a.trace, channel=a.channel, ring_name=a.ring_name, wait_s=a.wait_s, trace_dir=a.trace_dir)
    except (FileNotFoundError, TimeoutError, ValueError, OSError, RingError) as e:
        out(f"cannot open the live feed: {type(e).__name__}: {e}")
        return None


def _session(a: Any, *, probe: bool, opener: Callable[..., Any] | None, confirm: Callable[[str], str],
             out: Callable[[str], None], window_finder: Callable[[], Any] | None,
             sink: list[dict[str, Any]] | None = None) -> int:
    """``live`` / ``probe`` / ``practice``: one match after another (``--matches``), each guarded again; ``sink``
    receives each match's summary."""
    armed = bool(a.armed)
    allow_modes = tuple(a.allow_mode or DEFAULT_ALLOW_MODES)
    stop_file = Path(a.stop_file) if a.stop_file else Path(a.trace_dir) / "STOP"
    if armed and stop_file.exists():
        out(f"refusing --armed: the stop file {stop_file} exists (remove it to arm)")
        return EXIT_REFUSED
    if armed and getattr(a, "allow_private", False):
        try:
            line = confirm(f"armed in a live online private match: type '{PRIVATE_CONFIRM}' to go on: ")
        except EOFError:
            line = ""
        if str(line).strip() != PRIVATE_CONFIRM:
            out("refusing --armed --allow-private: the confirmation line was not typed")
            return EXIT_REFUSED
    if armed and getattr(a, "online", False):
        try:
            line = confirm(f"armed in a live online Arena match: type '{ONLINE_CONFIRM}' to go on: ")
        except EOFError:
            line = ""
        if str(line).strip() != ONLINE_CONFIRM:
            out("refusing --armed --online: the confirmation line was not typed")
            return EXIT_REFUSED
        a.online_line = str(line).strip()  # the guard checks it again for every match
    out(f"{'ARMED: real input' if armed else 'dry run: no input reaches the game'}; stop: Ctrl-C or touch {stop_file}")
    summaries = []
    rc = EXIT_OK
    for k in range(max(1, int(a.matches))):
        opened = _open(a, opener, out)
        if opened is None:
            return EXIT_NO_FEED
        reader, imp, slot = opened
        t_start = time.time()
        recorder = _recorder_log(a.trace_dir, getattr(reader, "path", None))
        try:
            rc, summ = _one_match(a, reader, imp, slot, armed=armed, probe=probe, allow_modes=allow_modes,
                                  stop_file=stop_file, out=out, window_finder=window_finder)
        finally:
            close = getattr(reader, "close", None)
            if close is not None:
                close()
        summ["session"] = session_block(a, header=getattr(reader, "header", None),
                                        cfg=getattr(getattr(imp, "ctx", None), "config", None), slot=slot,
                                        t_start=t_start, recorder=recorder, stop=summ.get("ended"),
                                        actuator=summ.get("actuator"))
        summaries.append(summ)
        if sink is not None:
            sink.append(summ)
        if rc != EXIT_OK or summ.get("ended") in ("interrupted",) or stop_file.exists():
            break
    _write_json(a.summary, summaries[0] if len(summaries) == 1 else {"session": a.session, "matches": summaries})
    return rc


def _one_match(a: Any, reader: Any, imp: Any, slot: int, *, armed: bool, probe: bool, allow_modes: Sequence[str],
               stop_file: Path, out: Callable[[str], None],
               window_finder: Callable[[], Any] | None) -> tuple[int, dict[str, Any]]:
    from bloonsim.live.feed import MemoryFeed
    from bloonsim.screen.live import FreshnessLog

    guard = guard_reader(reader, allow_modes=allow_modes, allow_private=bool(getattr(a, "allow_private", False)),
                         allow_online=bool(getattr(a, "online", False)), online_line=getattr(a, "online_line", None))
    out(guard.line())
    summ: dict[str, Any] = {"guard": {"ok": guard.ok, "reason": guard.reason, "facts": dict(guard.facts)},
                            "armed": armed, "trace": str(getattr(reader, "path", None))}
    if armed and not guard.ok:
        out(f"refusing --armed: {guard.reason}")
        summ["ended"] = "refused"
        return EXIT_REFUSED, summ
    if getattr(a, "ui", False):
        return _one_match_ui(a, reader, imp, slot, guard, summ, armed=armed, probe=probe, stop_file=stop_file,
                             out=out)
    cfg = imp.ctx.config
    my_side = imp.ms.sides[slot].map_side
    calib = calib_path(a.calib, map_name=cfg.map_name, my_side=my_side)
    fallback = calib_fallback(a.calib, calib)
    if fallback is not None:
        out(f"calibration: no {calib}; using {fallback} for map {cfg.map_name}")
        calib = fallback
    summ["calibration"] = calib
    try:
        cal = load_calibration(calib, map_name=cfg.map_name, my_side=my_side, hotkeys=a.hotkeys,
                               deselect=a.deselect)
    except (OSError, ValueError, KeyError) as e:
        out(f"cannot load the calibration {calib}: {type(e).__name__}: {e}")
        summ["ended"] = "no calibration"
        return EXIT_NO_FEED, summ
    if fallback is not None:
        notes = retarget_calibration(cal, map_name=cfg.map_name, my_side=my_side)
        summ["calibration_fallback"] = {"file": fallback, "changed": notes}
        for n in notes:
            out(f"calibration fallback: {n}")
    problems = check_calibration(cal, map_name=cfg.map_name, my_side=my_side)
    if calib != "synthetic":
        if window_finder is None:
            from bloonsim.screen.backends import find_game_window as window_finder
        w = refresh_window(cal, window_finder)
        if w is not None:
            problems.append(w)
    for p in problems:
        out(f"calibration: {p}")
    summ["calibration_problems"] = problems
    if armed and problems:
        out("refusing --armed: the calibration does not fit this match / window")
        summ["ended"] = "refused"
        return EXIT_REFUSED, summ
    try:
        backend = _input_backend(armed, guard, echo=not armed and not a.quiet, window=lambda: cal.geometry.window)
    except Refused as e:
        out(str(e))
        summ["ended"] = "refused"
        return EXIT_REFUSED, summ
    feed = MemoryFeed(reader, imp, slot, freshness=FreshnessLog(every=0))
    gd = imp.gd
    planner = planner_for(cal, gd, imp, slot, verify_timeout_s=a.verify_timeout, toggles_start=a.toggles_start)
    slack = PUBLISH_SLACK_S.get(str(feed.channel), 2.0)
    act = build_actuator(feed, planner, backend, dry_run=not armed, guard=guard if armed else None,
                         log_path=a.actuation_log, stop_file=stop_file, clock=feed.clock,
                         max_rate_s=a.max_rate or None, max_actions=a.max_actions or None, verify=armed,
                         publish_slack=slack, echo=None if a.quiet else out, session=a.session)
    # the enactment side behind its contract (live.enact): the loop sees only the Enactor; the run keeps the
    # actuator itself for the safety wiring (RunFeed's and Ctrl-C's disarm)
    return _play(a, reader, imp, slot, feed, act, MemoryEnactor(act), summ, probe=probe, stop_file=stop_file,
                 out=out)


def _one_match_ui(a: Any, reader: Any, imp: Any, slot: int, guard: GuardResult, summ: dict[str, Any], *,
                  armed: bool, probe: bool, stop_file: Path, out: Callable[[str], None]) -> tuple[int, dict[str, Any]]:
    """``--ui``: :func:`_one_match` without a calibration. The UI tree (:class:`LazyUITree` with the trace's name
    tables; ``a.ui_tree_factory`` in tests), the field mapping from the match record (``importer.ctx.rects`` of our
    slot: never guessed; without it placements are refused), :class:`enact_ui.UIEnactor` as the Enactor (its
    actuator: the same stop file, rate / action caps, Ctrl-C and RunFeed disarm, actuation log), the stop hook
    :class:`UIStopHook` (hands off on a disconnect screen). The guard and every lock before are unchanged."""
    from bloonsim.live.enact_ui import FieldMap, UIEnactor
    from bloonsim.live.feed import MemoryFeed
    from bloonsim.screen.live import FreshnessLog

    factory = getattr(a, "ui_tree_factory", None) or (lambda names=None: LazyUITree(names=names))
    ui = factory(names=getattr(imp.ctx, "names", None))
    fm = FieldMap.from_rects(getattr(imp.ctx, "rects", None), slot)
    summ["calibration"] = None
    summ["calibration_problems"] = []
    summ["ui"] = {"tree": str(getattr(ui, "source", None) or type(ui).__name__),
                  "field_map": None if fm is None else {"slot": fm.slot, "rect": list(fm.rect)}}
    out(f"ui: enactment on the UI tree; field mapping {summ['ui']['field_map']}")
    if fm is None:
        out("ui: no CMap rect for our slot in the match record: placements are refused (never guessed)")
    try:
        backend = _ui_input_backend(armed, guard, echo=not armed and not a.quiet, ui=ui)
    except Refused as e:
        out(str(e))
        summ["ended"] = "refused"
        return EXIT_REFUSED, summ
    feed = MemoryFeed(reader, imp, slot, freshness=FreshnessLog(every=0))
    slack = PUBLISH_SLACK_S.get(str(feed.channel), 2.0)
    enactor = UIEnactor(feed, ui, ui.to_window, backend, imp.gd, dry_run=not armed, guard=guard if armed else None,
                        field_map=fm, log_path=a.actuation_log, clock=feed.clock,
                        planner_kw={"tracker": ToggleTracker(a.toggles_start), "verify_timeout_s": a.verify_timeout},
                        executor_kw={"verify": armed, "publish_slack": slack},
                        actuator_kw={"max_rate_s": a.max_rate or None, "max_actions": a.max_actions or None,
                                     "stop_file": stop_file, "echo": None if a.quiet else out})
    act = enactor.actuator
    act.session = a.session
    hook = UIStopHook(ui)
    close = getattr(ui, "close", None)
    rc, summ = _play(a, reader, imp, slot, feed, act, enactor, summ, probe=probe, stop_file=stop_file, out=out,
                     stop_fn=hook, on_close=close if callable(close) else None)
    summ["ui"]["stop_hook_hits"] = hook.hits
    return rc, summ


def _play(a: Any, reader: Any, imp: Any, slot: int, feed: Any, act: Any, enactor: Any, summ: dict[str, Any], *,
          probe: bool, stop_file: Path, out: Callable[[str], None], stop_fn: Callable[[], str | None] | None = None,
          on_close: Callable[[], Any] | None = None) -> tuple[int, dict[str, Any]]:
    """The player, the loop and the match summary (both enactment paths): ``act`` the actuator (disarms),
    ``enactor`` the loop's Enactor, ``stop_fn`` the loop's stop hook, ``on_close`` after the enactor closed."""
    from bloonsim.live.loop import LiveLoop, make_search_player
    from bloonsim.live.ring import RingGap
    from bloonsim.match.match import match_info

    gd = imp.gd
    sink = None
    if probe:
        lp: Any = ProbePlayer(gd, slot, kinds=[k.strip() for k in a.actions.split(",") if k.strip()],
                              count=a.count, interval_ticks=int(round(a.interval_s * 60)), ready=act.idle)
    else:
        if a.decision_log:
            from bloonsim.live.declog import FileSink

            sink = SessionSink(FileSink(a.decision_log), a.session)
        ov = {"react_stamp_ticks": int(feed.decision_kwargs()["react_stamp_ticks"])}
        lp = make_search_player(gd, slot, match_info(imp.ms, gd, slot), preset_name=a.preset,
                                workers="all", clock=feed.clock, overrides=ov, log_sink=sink,
                                match_id=Path(str(getattr(reader, "path", "live"))).name, think_mode=a.think_mode,
                                spot_margin=SPOT_MARGIN_PX, net=getattr(a, "net", None))
    until = (lambda: lp.finished and act.idle()) if probe else None
    rfeed = RunFeed(feed, stop_file=stop_file, idle_s=a.idle_s, actuator=act, until=until)
    loop = LiveLoop(rfeed, lp, enactor, feed.clock, realtime=True, log_path=a.latency_log, warm_up=not probe,
                    stop_fn=stop_fn)
    loop.log.session = a.session
    t0 = time.monotonic()
    ended = None
    max_ticks = getattr(a, "max_ticks", None)
    try:
        with _SigintDisarm(act):
            loop.run(seconds=a.seconds, max_ticks=max_ticks)
            if max_ticks and rfeed.ended is None:
                ft, lt = getattr(loop, "first_tick", None), getattr(loop, "last_tick", None)
                if ft is not None and lt is not None and lt - ft >= max_ticks:
                    ended = f"max ticks {max_ticks}"
    except RingGap as g:
        ended = f"new match on the ring ({g.detail})"
    except KeyboardInterrupt:
        ended = "interrupted"
    finally:
        act.disarm("run over")
        if probe:  # the probe's last action: wait (bounded) for its verification
            t_end = time.monotonic() + 3.0
            while not act.idle() and time.monotonic() < t_end:
                time.sleep(0.05)
        enactor.close()
        flushed = enactor.poll()  # the results the close flushed: the loop summary's enact block
        if hasattr(loop, "on_results"):
            loop.on_results(flushed)
        if not probe:
            _close_player(lp)
        if on_close is not None:
            on_close()
    summ.update(ended=ended or rfeed.ended or "time", end_detail=rfeed.end_detail, game_over_pulses=list(rfeed.notes),
                wall_s=round(time.monotonic() - t0, 2), loop=loop.summary(),
                actuator=enactor.summary(), channel=str(feed.channel), source_kind=str(feed.source_kind),
                final=final_state(feed))
    if probe:
        summ["probe"] = {"issued": [(t, k, repr(x)) for t, k, x in lp.issued], "waits": lp.waits}
    elif getattr(a, "net", None):
        summ["net"] = lp.player.report().get("net")
    out(f"ended: {summ['ended']}; actions {act.summary()['rows']} (ok {act.summary()['ok']}), "
        f"disarmed: {act.disarmed}")
    return EXIT_OK, summ


def final_state(feed: Any) -> dict[str, Any] | None:
    """The last Observation the feed built: tick, round, both players' lives / cash / towers, and ``result``
    (``win``: the opponent's lives at 0 and ours not, ``loss``: ours at 0, else ``unknown``: a surrender, a
    disconnect or a run that stopped before the end)."""
    st = getattr(feed, "last", None)
    obs = getattr(st, "observation", None)
    if obs is None:
        return None
    me, opp = obs.me, obs.opponent
    ml, ol = me.lives, opp.lives
    result = "loss" if ml is not None and ml <= 0 else "win" if ol is not None and ol <= 0 else "unknown"
    return {"tick": int(obs.tick), "round": obs.round, "my_lives": ml, "opp_lives": ol, "my_cash": me.cash,
            "opp_cash": opp.cash, "my_towers": len(obs.my_board.towers or ()),
            "opp_towers": len(obs.opponent_board.towers or ()), "result": result}


def _add_practice_block(path: str | None, block: dict[str, Any], key: str = "practice") -> None:
    """The ``practice`` block in the summary file (written by the session; created when the run stopped before)."""
    if not path:
        return
    p = Path(path)
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {"matches": d}
    d[key] = block
    _write_json(path, d)


#: ``--overlay``: the overlay child (``python -m bloonsim.live.overlay``), run from the repo root
OVERLAY_MODULE = "bloonsim.live.overlay"
_REPO_ROOT = Path(__file__).resolve().parents[2]
#: the overlay child's output file in the nav dir
OVERLAY_LOG = "overlay.log"


def _popen(*args: Any, **kw: Any) -> Any:
    """``subprocess.Popen`` (tests replace :data:`overlay_popen`)."""
    import subprocess

    return subprocess.Popen(*args, **kw)


#: the overlay child's process factory (``Popen``-like: ``pid``, ``poll()``, ``terminate()``, ``wait(t)``,
#: ``kill()``); tests set a fake
overlay_popen: Callable[..., Any] = _popen


def overlay_argv(a: Any, *, session_dir: Path, stop_file: Path, pid: int | None) -> list[str]:
    """The overlay child's command line: ``--session <session dir>`` (over the game window, not beside it) plus the run's trace dir / ring / stop
    file (the overlay finds the recorder's ring and the stop file there), the game's pid (its window), and each of
    the run's logs given explicitly (``practice``: they need not sit in the session folder)."""
    argv = [sys.executable, "-m", OVERLAY_MODULE, "--session", str(session_dir),
            "--trace-dir", str(a.trace_dir), "--ring-name", str(a.ring_name), "--stop-file", str(stop_file)]
    if pid is not None:
        argv += ["--pid", str(int(pid))]
    for flag, key in (("--latency-log", "latency_log"), ("--decision-log", "decision_log"),
                      ("--actuation-log", "actuation_log"), ("--summary", "summary")):
        v = getattr(a, key, None)
        if v:
            argv += [flag, str(v)]
    return argv


def start_overlay(a: Any, game: Any, *, session_dir: Path, stop_file: Path, nav_dir: Path,
                  out: Callable[[str], None]) -> Any:
    """``--overlay``: start the overlay child once the game (and its window) is up; its pid and command line go to
    nav.jsonl (``overlay`` row). Read-only, click-through, on the game's Space only (the overlay's own window
    settings). Returns the process, None when ``--overlay`` is off or it could not start (a failure is logged and
    printed, never a stop: the run goes on without it)."""
    if not getattr(a, "overlay", False):
        return None
    argv = overlay_argv(a, session_dir=session_dir, stop_file=stop_file, pid=getattr(game, "pid", None))
    log_path = Path(nav_dir) / OVERLAY_LOG
    fh = None
    try:
        import subprocess

        Path(nav_dir).mkdir(parents=True, exist_ok=True)
        fh = open(log_path, "ab")
        proc = overlay_popen(argv, cwd=str(_REPO_ROOT), stdin=subprocess.DEVNULL, stdout=fh,
                             stderr=subprocess.STDOUT)
    except (OSError, ValueError) as e:
        if fh is not None:
            fh.close()
        game.log.row("overlay", pid=None, argv=argv, error=f"{type(e).__name__}: {e}")
        out(f"overlay: not started ({type(e).__name__}: {e}); the run goes on without it")
        return None
    proc._btdb_log = fh  # closed by stop_overlay
    game.log.row("overlay", pid=getattr(proc, "pid", None), argv=argv, log=str(log_path))
    out(f"overlay: pid {getattr(proc, 'pid', None)} (output {log_path})")
    return proc


def stop_overlay(proc: Any, log: Any, *, grace_s: float = 3.0) -> str | None:
    """Terminate the overlay child (SIGTERM, then SIGKILL after ``grace_s``); logs ``overlay_stop`` with how it
    ended. Never raises. Returns ``exited`` (it had ended by itself), ``terminated``, ``killed`` or an error."""
    if proc is None:
        return None
    how: str | None
    try:
        if proc.poll() is not None:
            how = "exited"
        else:
            proc.terminate()
            try:
                proc.wait(grace_s)
                how = "terminated"
            except Exception:  # noqa: BLE001 - subprocess.TimeoutExpired
                proc.kill()
                proc.wait(grace_s)
                how = "killed"
    except Exception as e:  # noqa: BLE001 - the run's end goes on
        how = f"error: {type(e).__name__}: {e}"
    fh = getattr(proc, "_btdb_log", None)
    if fh is not None:
        try:
            fh.close()
        except OSError:
            pass
    try:
        log.row("overlay_stop", pid=getattr(proc, "pid", None), how=how, rc=proc.poll())
    except Exception:  # noqa: BLE001
        pass
    return how


def cmd_practice(a: Any, *, opener: Callable[..., Any] | None, confirm: Callable[[str], str],
                 out: Callable[[str], None], window_finder: Callable[[], Any] | None,
                 practice_game: Callable[..., Any] | None = None) -> int:
    """``practice`` (module docstring): launch -> the practice match -> the ``live`` session on it -> leave -> quit.
    ``practice_game``: ``practice.PracticeGame.launch`` (tests pass a fake game's)."""
    from bloonsim.live import practice as PR

    if a.online or a.allow_private or a.allow_mode or int(a.matches) != 1:
        out("refusing practice: it plays one offline Training match (no --online / --allow-private / --allow-mode / "
            "--matches)")
        return EXIT_REFUSED
    stop_file = Path(a.stop_file) if a.stop_file else Path(a.trace_dir) / "STOP"
    if stop_file.exists():
        out(f"refusing practice: the stop file {stop_file} exists (remove it first)")
        return EXIT_REFUSED
    nav_dir = Path(a.nav_dir) if a.nav_dir else Path(a.trace_dir) / "practice_nav"

    def stamp(s: str) -> None:
        out(time.strftime("%H:%M:%S ") + s)

    if a.loadout is None:
        a.loadout = default_live_loadout()
        out(f"loadout: {','.join(a.loadout)} (the bot's loadout table, no manual-aim tower)")
    block: dict[str, Any] = {"nav_dir": str(nav_dir), "nav_log": str(nav_dir / "nav.jsonl"),
                             "loadout": list(a.loadout), "loadout_seen": None, "entered": False, "left": None,
                             "quit": None, "stop": None}
    try:
        game = (practice_game or PR.PracticeGame.launch)(nav_dir, stop_file=stop_file, trace_dir=a.trace_dir,
                                                         ring=a.ring_name, echo=stamp)
    except PR.LaunchRefused as e:
        out(f"practice: {e}")
        block["stop"] = str(e)
        _add_practice_block(a.summary, block)
        return EXIT_NAV
    game.log.row("practice_session", session=a.session, armed=bool(a.armed), loadout=list(a.loadout))
    game = ui_game(a, game)
    rc = EXIT_NAV
    sink: list[dict[str, Any]] = []
    old_term = None
    if threading.current_thread() is threading.main_thread():
        def on_term(*_: Any) -> None:
            raise KeyboardInterrupt  # a SIGTERM stops the run like Ctrl-C: the game is still left and quit

        old_term = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, on_term)
    overlay = None
    try:
        overlay = start_overlay(a, game, session_dir=Path(a.summary).parent if a.summary else Path(a.trace_dir),
                                stop_file=stop_file, nav_dir=nav_dir, out=out)
        try:
            game.enter_practice(a.loadout)
        except PR.Abort as e:
            block["stop"] = f"before the match: {e} (screen {e.state})"
            out(f"practice: stopped before the match: {e} (screen {e.state})")
            return EXIT_NAV
        block["entered"] = True
        block["loadout_seen"], block["loadout_ok"] = game.loadout, game.loadout_ok
        rc = _session(a, probe=False, opener=opener, confirm=confirm, out=out,
                      window_finder=window_finder or game.find_window, sink=sink)
        ended = sink[-1].get("ended") if sink else None
        try:
            game.leave_match(to_menu=True, wait_end_s=30.0 if ended == "match ended" else 0.0,
                             over=sink[-1].get("end_detail") if ended == "match ended" else None)
            block["left"] = "ok"
        except PR.Abort as e:
            block["left"] = f"stopped: {e} (screen {e.state})"
            out(f"practice: leaving the match stopped: {e} (screen {e.state})")
            if rc == EXIT_OK:
                rc = EXIT_NAV
    except KeyboardInterrupt:
        block["stop"] = "interrupted"
        out("practice: interrupted")
    finally:
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)
        block["quit"] = game.quit()
        block["overlay"] = stop_overlay(overlay, game.log)
        game.log.row("practice_end", rc=rc, **{k: block[k] for k in ("entered", "left", "quit", "stop")})
        _add_practice_block(a.summary, block)
        out(f"practice: game quit ({block['quit']}); navigation log {block['nav_log']}")
    return rc


def cmd_powers(a: Any, *, out: Callable[[str], None], practice_game: Callable[..., Any] | None = None) -> int:
    """``powers``: launch as ``practice`` does -> main menu -> POWERS & TOWERS -> the powers page (``--explore``: the
    read-only walk, :class:`navigator2.PowersExplore`; ``--equip``: the ``--want`` powers into the loadout,
    :class:`navigator2.PowersEquip`), every screen's tree dumped to ``<nav dir>/powers_tree.json`` -> the main menu
    -> quit. Exit 0 only when the walk ended done (``--equip``: the slots read back exactly the wanted powers)."""
    from bloonsim.live import practice as PR

    if not (a.ui and a.armed):
        out("refusing powers: it needs --ui --armed (the UI tree navigation, real menu input)")
        return EXIT_REFUSED
    if a.explore == a.equip:
        out("refusing powers: give exactly one of --explore (read-only) / --equip (changes the loadout)")
        return EXIT_REFUSED
    if a.want is None:
        from bloonsim.league.game import BOT_POWERS

        a.want = list(BOT_POWERS)
    stop_file = Path(a.stop_file) if a.stop_file else Path(a.trace_dir) / "STOP"
    if stop_file.exists():
        out(f"refusing powers: the stop file {stop_file} exists (remove it first)")
        return EXIT_REFUSED
    nav_dir = Path(a.nav_dir)
    tree_path = nav_dir / "powers_tree.json"

    def stamp(s: str) -> None:
        out(time.strftime("%H:%M:%S ") + s)

    try:
        game = (practice_game or PR.PracticeGame.launch)(nav_dir, stop_file=stop_file, trace_dir=a.trace_dir,
                                                         ring=a.ring_name, echo=stamp)
    except PR.LaunchRefused as e:
        out(f"powers: {e}")
        return EXIT_NAV
    game.log.row("powers_session", session=a.session, want=list(a.want), equip=bool(a.equip), tree=str(tree_path))
    game = ui_game(a, game)
    rc, how, menu = EXIT_NAV, None, None
    try:
        r = game.powers(tree_path, a.want, equip=bool(a.equip))
        out(f"powers: {r.why}; equipped {r.detail.get('equipped')}; categories {r.detail.get('categories')}")
        rc = EXIT_OK
    except PR.Abort as e:
        out(f"powers: stopped: {e} (screen {e.state})")
    except KeyboardInterrupt:
        out("powers: interrupted")
    finally:
        try:
            # a stop over a popup / unknown screen after the slot tap: no walk back (a generic close may press ok)
            menu = "hands off: quit without walking back" if getattr(game.nav2, "hands_off_quit", False) \
                else game.to_main_menu().why
        except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - the game is quit all the same
            menu = f"not at the main menu: {e}"
            rc = EXIT_NAV
        how = game.quit()
        game.log.row("powers_end", rc=rc, menu=menu, quit=how, tree=str(tree_path))
        out(f"powers: {menu}; game quit ({how}); tree {tree_path}; navigation log {nav_dir / 'nav.jsonl'}")
    return rc


#: ``arena``: launches at most this many times while no match has started (``--once-file``)
ARENA_ATTEMPTS = 3
#: the final Observation's results that mean the match is over (``final_state``): the leave waits for its end screen.
#: The names were the end screen's shots; none is taken any more (no capture in the match)
END_SHOTS = {"win": "end_win.png", "loss": "end_loss.png"}


#: the match reading written into the session folder at the end of an arena run
READING_NAME = "reading.md"
_TOOL_MATCH_READING = Path(__file__).resolve().parents[2] / "tools" / "match_reading.py"


def _match_reading_tool() -> Any:
    """``tools/match_reading.py`` (not a package: loaded by path)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("_live_run_match_reading", _TOOL_MATCH_READING)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def newest_trace(session_dir: Path) -> Path | None:
    """The newest ``.btrace`` the recorder wrote into ``<session>/traces/validation/`` (None when there is none)."""
    d = Path(session_dir) / "traces" / "validation"
    try:
        cands = sorted(d.glob("*.btrace"), key=lambda p: (p.stat().st_mtime, p.name)) if d.is_dir() else []
    except OSError:
        return None
    return cands[-1] if cands else None


def write_reading(session_dir: Path, *, session: str | None = None, sim: bool = True,
                  reader: Callable[..., tuple[str, dict[str, Any]]] | None = None) -> dict[str, Any]:
    """The match reading of the session folder into ``<session_dir>/reading.md``: a header (the session, the trace
    read, or why there is none, or the reading's error with its traceback) then the tool's markdown. ``reader(trace,
    session_dir) -> (markdown, reading)`` (tests pass a fake; default :func:`tools.match_reading.read_match` with
    ``sim`` (the engine replay, section 5) + ``markdown``). Never raises (an error writing the file is in the returned
    dict). Returns ``path``, ``trace``, ``class``, ``fix``, ``error``."""
    import traceback

    sdir = Path(session_dir)
    path = sdir / READING_NAME
    res: dict[str, Any] = {"path": str(path), "trace": None, "class": None, "fix": None, "error": None}
    head = [f"<!-- written by `bloonsim.live.run arena` at the end of session {session or '-'}, "
            f"{_utc(time.time())} -->", ""]
    body = ""
    try:
        trace = newest_trace(sdir)
        res["trace"] = None if trace is None else str(trace)
        if trace is None:
            head.append(f"> No .btrace in `{sdir / 'traces' / 'validation'}`: the reading ran without a trace "
                        "(only the trace the session summary names, if any).")
        else:
            head.append(f"> Automatic reading of session folder `{sdir}` with the trace `{trace.name}` (the newest "
                        "in traces/validation/).")
        if reader is None:
            mr = _match_reading_tool()

            def reader(t: Any, s: Any) -> tuple[str, dict[str, Any]]:
                R = mr.read_match(t, s, sim=sim)
                return mr.markdown(R), R

        text, R = reader(trace, sdir)
        C = (R or {}).get("classification") or {}
        res["class"], res["fix"] = C.get("class"), C.get("fix")
        body = text
    except (Exception, KeyboardInterrupt) as e:  # the reading never breaks the session's end
        res["error"] = f"{type(e).__name__}: {e}"
        head += [f"> The reading failed: {res['error']}", "", "```",
                 *traceback.format_exception(type(e), e, e.__traceback__)[-6:], "```"]
    try:
        sdir.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(x.rstrip("\n") for x in head) + "\n\n" + body, encoding="utf-8")
    except OSError as e:
        res["error"] = (res["error"] + "; " if res["error"] else "") + f"cannot write {path}: {e}"
    return res


def reading_line(res: dict[str, Any]) -> str:
    """The run's last line about the reading."""
    if res.get("error"):
        return f"reading: {res['path']} (failed: {res['error']})"
    return f"reading: {res['path']} (class {res.get('class')}; first fix: {res.get('fix')})"


def _end_reading(a: Any, out: Callable[[str], None]) -> None:
    """The end-of-session reading (``cmd_arena``): the session folder is ``--session-dir`` (else the ``--summary``
    file's folder)."""
    try:
        sdir = getattr(a, "session_dir", None) or (Path(a.summary).parent if a.summary else None)
        if not sdir:
            out("reading: skipped (no --summary: no session folder)")
            return
        out(reading_line(write_reading(Path(sdir), session=getattr(a, "session", None))))
    except (Exception, KeyboardInterrupt) as e:  # never breaks the run's end
        out(f"reading: failed: {type(e).__name__}: {e}")


#: ``arena``: the default ``--session-dir`` is ``<this>/arena_<UTC start>`` (a new folder per invocation)
DEFAULT_SESSION_ROOT = Path(__file__).resolve().parents[2] / "game_data" / "live_sessions"
#: ``arena``: each per-session path relative to the session dir (an explicit argument overrides it)
ARENA_SESSION_PATHS = {"trace_dir": "traces", "nav_dir": "nav", "summary": "summary.json", "latency_log": "lat.jsonl",
                       "decision_log": "dec.jsonl.gz", "actuation_log": "act.jsonl"}


def new_arena_session_dir(root: Path | None = None, now: float | None = None) -> Path:
    """A session dir that does not exist yet: ``<root>/arena_<UTC start>``, ``_2``, ``_3``... when taken (not
    created here: :func:`cmd_arena` creates it when it records the attempt)."""
    root = Path(DEFAULT_SESSION_ROOT if root is None else root)
    base = "arena_" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
    cand, k = root / base, 1
    while cand.exists():
        k += 1
        cand = root / f"{base}_{k}"
    return cand


def arena_session_paths(a: Any) -> Path:
    """Fill the arena's per-session paths on ``a`` from ``a.session_dir`` (default :func:`new_arena_session_dir`):
    each of :data:`ARENA_SESSION_PATHS` left unset is ``<session dir>/<its name>``, the once file
    ``<nav dir>/arena_once.json``. Returns the session dir."""
    sdir = Path(a.session_dir) if getattr(a, "session_dir", None) else new_arena_session_dir()
    a.session_dir = str(sdir)
    for key, name in ARENA_SESSION_PATHS.items():
        if not getattr(a, key, None):
            setattr(a, key, str(sdir / name))
    if not getattr(a, "once_file", None):
        a.once_file = str(Path(a.nav_dir) / "arena_once.json")
    return sdir


def _read_once(path: Path) -> dict[str, Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def cmd_arena(a: Any, *, opener: Callable[..., Any] | None, confirm: Callable[[str], str],
              out: Callable[[str], None], window_finder: Callable[[], Any] | None,
              arena_game: Callable[..., Any] | None = None) -> int:
    """``arena`` (module docstring): the one live online Battle Arena match in Yellow Stadium. The locks, in order:
    ``--armed --online`` and nothing else online; the once file (no match started yet, fewer than
    :data:`ARENA_ATTEMPTS` launches); the dylib's mode file ``matchmaking``; the typed line ``I accept the ban
    risk`` (``--accept-ban-risk`` passes it non-interactively) for the matchmaking
    launch and again for the ``--online`` guard. Then launch (``allow_matchmaking``, ``online_file``: the guard
    and the importer read the match's trace file), :meth:`practice.PracticeGame.enter_arena`, the ``live``
    session, leave, quit. ``arena_game``: ``practice.PracticeGame.launch`` (tests pass a fake game's)."""
    from bloonsim.live import practice as PR
    from bloonsim.live.actuate import read_mode_file

    if not a.armed or not a.online or a.allow_private or a.allow_mode or int(a.matches) != 1:
        out("refusing arena: it plays exactly one live online Arena match, armed (--armed --online; no "
            "--allow-private / --allow-mode / --matches)")
        return EXIT_REFUSED
    sdir = arena_session_paths(a)
    out(f"session dir {sdir}")
    stop_file = Path(a.stop_file) if a.stop_file else Path(a.trace_dir) / "STOP"
    if stop_file.exists():
        out(f"refusing arena: the stop file {stop_file} exists (remove it first)")
        return EXIT_REFUSED
    nav_dir = Path(a.nav_dir)
    once_path = Path(a.once_file)
    once = _read_once(once_path)
    if once.get("started"):
        out(f"refusing arena: the one arena match was played already ({once_path}: session "
            f"{once.get('started_session')}; session dir {sdir}: a new match takes a new --session-dir)")
        return EXIT_REFUSED
    if int(once.get("attempts") or 0) >= ARENA_ATTEMPTS:
        out(f"refusing arena: {once.get('attempts')} launches already ({once_path}; at most {ARENA_ATTEMPTS})")
        return EXIT_REFUSED
    mode = read_mode_file(MODE_FILE)
    if mode != "matchmaking":
        out(f"refusing arena: the dylib mode file {MODE_FILE} says {mode!r}, not 'matchmaking' (build with "
            "tools/trace/build.py --matchmaking-mode)")
        return EXIT_REFUSED
    from bloonsim.btv import process

    lt = process.launcher()
    out(lt.MATCHMAKING_CAVEATS)
    if a.accept_ban_risk is not None:
        line = str(a.accept_ban_risk)
        out("ban-risk line given by --accept-ban-risk (the owner's go of 2026-11-02: one Yellow Stadium match)")
    else:
        try:
            line = confirm(f"Type '{lt.MATCHMAKING_CONFIRM}' to launch the game in matchmaking mode: ")
        except EOFError:
            line = ""
    if str(line).strip() != lt.MATCHMAKING_CONFIRM:
        out("refusing arena: the ban-risk line was not given; nothing launched")
        return EXIT_REFUSED
    session_confirm = (lambda _prompt: str(line)) if a.accept_ban_risk is not None else confirm

    def stamp(s: str) -> None:
        out(time.strftime("%H:%M:%S ") + s)

    if a.loadout is None:
        a.loadout = default_live_loadout()
        out(f"loadout: {','.join(a.loadout)} (the bot's loadout table, no manual-aim tower)")
    attempt = int(once.get("attempts") or 0) + 1
    sdir.mkdir(parents=True, exist_ok=True)
    room = str(getattr(a, "arena_room", None) or PR.ARENA_ROOM)  # --arena-room
    once.update(attempts=attempt, last_session=a.session, last_start_utc=_utc(time.time()), arena=room,
                session_dir=str(sdir))
    _write_json(str(once_path), once)
    block: dict[str, Any] = {"arena": room, "attempt": attempt, "session_dir": str(sdir),
                             "once_file": str(once_path),
                             "nav_dir": str(nav_dir), "nav_log": str(nav_dir / "nav.jsonl"),
                             "shots_dir": str(a.shots_dir), "loadout": list(a.loadout), "loadout_seen": None,
                             "lobby_reached": False, "entered": False, "final": None, "result": None,
                             "end_shot": None, "shots": [], "left": None, "quit": None, "stop": None}
    timeouts = PR.Timeouts(queue_s=float(a.queue_s), match_start_s=180.0)
    try:
        game = (arena_game or PR.PracticeGame.launch)(nav_dir, stop_file=stop_file, trace_dir=a.trace_dir,
                                                      ring=a.ring_name, echo=stamp, timeouts=timeouts,
                                                      allow_matchmaking=True, online_file=True)
    except PR.LaunchRefused as e:
        out(f"arena: {e}")
        block["stop"] = str(e)
        _add_practice_block(a.summary, block, key="arena")
        return EXIT_NAV
    game.log.row("arena_session", session=a.session, loadout=list(a.loadout), attempt=attempt)
    game = ui_game(a, game)
    rc = EXIT_NAV
    sink: list[dict[str, Any]] = []
    old_term = None
    if threading.current_thread() is threading.main_thread():
        def on_term(*_: Any) -> None:
            raise KeyboardInterrupt  # a SIGTERM stops the run like Ctrl-C: the game is still left and quit

        old_term = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, on_term)
    overlay = None
    keep_open = False
    try:
        overlay = start_overlay(a, game, session_dir=sdir, stop_file=stop_file, nav_dir=nav_dir, out=out)
        try:
            game.enter_arena(a.loadout, shots_dir=Path(a.shots_dir), room=room)
        except PR.Abort as e:
            block["stop"] = f"before the match: {e} (screen {e.state})"
            # the game stays open; only a game that already exited is reported as such
            keep_open = e.state != "EXITED"
            out(f"arena: stopped before the match: {e} (screen {e.state}); the game is left open")
            return EXIT_NAV
        finally:
            block["lobby_reached"] = bool(game.nav.lobby_reached)
            if game.nav.lobby_reached or game.nav.started:
                once.update(lobby_reached=True)
            if game.nav.started:  # the one match: never another launch
                once.update(started=True, started_session=a.session, started_utc=_utc(time.time()))
            _write_json(str(once_path), once)
        block["entered"] = True
        block["loadout_seen"], block["loadout_ok"] = game.loadout, game.loadout_ok
        rc = _session(a, probe=False, opener=opener, confirm=session_confirm, out=out,
                      window_finder=window_finder or game.match_window, sink=sink)
        last = sink[-1] if sink else {}
        fin = last.get("final") or {}
        block["final"] = fin or None
        block["result"] = fin.get("result")
        ended = last.get("ended")
        over = ended == "match ended" or fin.get("result") in END_SHOTS
        try:
            game.leave_match(to_menu=True, wait_end_s=60.0 if over else 0.0,
                             over=last.get("end_detail") if ended == "match ended" else None)
            block["left"] = "ok"
        except PR.Abort as e:
            if e.state == "EXITED" and over:  # E10 match 2: the game quit by itself on the rematch screen
                block["left"] = "game exited after the match"
                out("arena: the game exited after the match")
            else:
                block["left"] = f"stopped: {e} (screen {e.state})"
                out(f"arena: leaving the match stopped: {e} (screen {e.state})")
                if rc == EXIT_OK:
                    rc = EXIT_NAV
        block["end_shot"] = game.nav.end_name if game.nav.end_name in game.nav.taken else None
    except KeyboardInterrupt:
        block["stop"] = "interrupted"
        out("arena: interrupted")
    finally:
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)
        block["shots"] = list(game.nav.taken)
        block["quit"] = "left open (stopped before the match)" if keep_open else game.quit()
        block["overlay"] = stop_overlay(overlay, game.log)
        game.log.row("arena_end", rc=rc, **{k: block[k] for k in ("lobby_reached", "entered", "result", "left", "quit",
                                                                   "stop")})
        _add_practice_block(a.summary, block, key="arena")
        out(f"arena: game quit ({block['quit']}); result {block['result']}; navigation log {block['nav_log']}")
        if getattr(a, "reading", True) and (block["entered"] or getattr(game.nav, "started", False)):
            _end_reading(a, out)  # after the quit; never raises
    return rc


def cmd_replay(a: Any, *, out: Callable[[str], None] = print) -> int:
    """The dry-run chain on a recorded trace (module docstring)."""
    from bloonsim.live.feed import _file_header
    from bloonsim.live.loop import LiveLoop, make_search_player, replay_feed
    from bloonsim.match.match import match_info

    t_start = time.time()
    feed, clock, slot = replay_feed(a.trace, speed=a.speed, fast=a.fast, skip_ticks=a.skip_ticks)
    imp = feed.importer
    gd = imp.gd
    cfg = imp.ctx.config
    my_side = imp.ms.sides[slot].map_side
    guard = OfflineGuard.check_trace(a.trace)
    out(guard.line() + " (reported only: a replay never sends input)")
    cal = load_calibration(a.calib, map_name=cfg.map_name, my_side=my_side, hotkeys=a.hotkeys, deselect=a.deselect)
    problems = check_calibration(cal, map_name=cfg.map_name, my_side=my_side)
    for p in problems:
        out(f"calibration: {p}")
    planner = planner_for(cal, gd, imp, slot, toggles_start=a.toggles_start)
    act = build_actuator(feed, planner, DryRunBackend(echo=a.echo), dry_run=True, guard=None,
                         log_path=a.actuation_log, stop_file=None, clock=clock, max_rate_s=a.max_rate or None,
                         max_actions=a.max_actions or None, synchronous=a.fast, verify=False,
                         sleep=(lambda s: None) if a.fast else time.sleep, session=a.session)
    sink = None
    if a.decision_log:
        from bloonsim.live.declog import FileSink

        sink = SessionSink(FileSink(a.decision_log), a.session)
    ov = {"react_stamp_ticks": int(feed.decision_kwargs()["react_stamp_ticks"])}
    lp = make_search_player(gd, slot, match_info(imp.ms, gd, slot), preset_name=a.preset, workers=a.workers,
                            clock=clock, overrides=ov, log_sink=sink, match_id=Path(a.trace).name,
                            think_mode=a.think_mode, spot_margin=SPOT_MARGIN_PX, net=a.net)
    # the fork bases are plain matches (spectator / sandbox / local_slot cleared: state.fork_base). The replay keeps
    # the live enactor (MemoryEnactor over the dry-run ScreenActuator): its purpose is to plan every click of the
    # decided actions on the layout (plan errors = exit 4), which a FakeEnactor would not do
    enactor = MemoryEnactor(act)
    loop = LiveLoop(feed, lp, enactor, clock, realtime=not a.fast, log_path=a.latency_log)
    loop.log.session = a.session
    try:
        summary = loop.run(max_ticks=a.max_ticks)
    finally:
        enactor.close()
        _close_player(lp)
    loop.on_results(enactor.poll())
    summary["enact"] = loop.enact_summary()
    asum = enactor.summary()
    rep = {"session": session_block(a, header=_file_header(a.trace), cfg=cfg, slot=slot, t_start=t_start,
                                    recorder=None, stop="max ticks" if a.max_ticks and int(
                                        summary.get("ticks") or 0) >= a.max_ticks else "end of trace",
                                    actuator=asum),
           "trace": str(a.trace), "map": cfg.map_name, "mode": str(cfg.mode), "player": slot, "fast": a.fast,
           "guard": {"ok": guard.ok, "reason": guard.reason}, "calibration_problems": problems,
           "actions": asum["rows"],
           "planned": asum["rows"] - asum["plan_error_total"] - asum["refused"] - asum["rejected_total"]
           - sum(asum["unsupported"].values())
           - sum(asum["pending"].values()), "pending": asum["pending"],
           "plan_errors": asum["plan_errors"], "plan_error_total": asum["plan_error_total"],
           "plan_error_reasons": asum["plan_error_reasons"], "by_kind": asum["by_kind"], "refused": asum["refused"],
           "rejected": asum["rejected"], "actuator": asum, "loop": summary, "net": lp.player.report().get("net")}
    _write_json(a.summary, rep)
    out(json.dumps({k: rep[k] for k in ("trace", "actions", "planned", "plan_errors", "plan_error_reasons",
                                        "by_kind", "refused", "rejected")}, indent=1, default=str))
    return EXIT_PLAN_ERRORS if asum["plan_error_total"] else EXIT_OK


# ------------------------------------------------------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------------------------------------------------------
def _common(p: Any, *, calib_required: bool = True) -> None:
    p.add_argument("--calib", required=calib_required, default=None,
                   help="calibration JSON (screen.calibrate), or 'synthetic'" + (
                       "" if calib_required else " (required unless --ui)"))
    p.add_argument("--hotkeys", choices=("layout", "on", "off"), default="layout",
                   help="override the layout's use_hotkeys (unconfirmed client behaviour, §7b)")
    p.add_argument("--deselect", choices=("layout", "escape", "click_empty", "none"), default="layout",
                   help="override the layout's deselect option (Escape must not open the pause menu, §7b)")
    p.add_argument("--toggles-start", choices=("off", "on", "unknown"), default="off",
                   help="the send menu's camo / regrow toggles at match start (assumed off, §7b)")
    p.add_argument("--actuation-log", default=None, help="actuation rows (JSON lines, §4.4)")
    p.add_argument("--latency-log", default=None, help="the loop's latency rows (JSON lines)")
    from bloonsim.live.actuate import cap_arg

    p.add_argument("--max-rate", type=cap_arg, default="pro",
                   help="'pro' (default: the 1 s / 5 s caps from the pro p99, live.actuate.pro_rate_caps) or actions "
                        "per second over 5 s that disarm; 0 off")
    p.add_argument("--max-actions", type=cap_arg, default="pro",
                   help="'pro' (default: the pro p99 of inputs per match) or actions per match that disarm; 0 off")


def _session_args(p: Any, *, probe: bool) -> None:
    _common(p, calib_required=False)
    p.add_argument("--ui", action="store_true",
                   help="the enactment overhaul's path: every widget located in the game's UI tree (/btdb_ui): "
                        "UIEnactor in the match (no calibration), Navigator2 for the practice / arena route (the old "
                        "navigator only while the tree is not published); default off")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="the default: print the clicks, send nothing")
    g.add_argument("--armed", action="store_true", help="post real input (offline Training matches only)")
    p.add_argument("--channel", choices=("auto", "ring", "file"), default="auto")
    p.add_argument("--trace", default=None, help="the trace file being recorded (default: the newest)")
    p.add_argument("--trace-dir", default=DEFAULT_TRACE_DIR)
    p.add_argument("--ring-name", default="btdb_live")
    p.add_argument("--wait-s", type=float, default=120.0, help="wait this long for the recorder's match")
    p.add_argument("--stop-file", default=None, help="default <trace dir>/STOP")
    p.add_argument("--allow-mode", action="append", default=None, help="game modes accepted (default Training)")
    p.add_argument("--idle-s", type=float, default=30.0, help="end the run after this long without a frame")
    p.add_argument("--seconds", type=float, default=None, help="end the run after this long")
    p.add_argument("--matches", type=int, default=1, help="matches to play in a row (each guarded again)")
    p.add_argument("--verify-timeout", type=float, default=1.0, help="s after the last input to see the effect")
    p.add_argument("--summary", default=None)
    p.add_argument("--quiet", action="store_true", help="do not print every click / action")
    if probe:
        p.add_argument("--count", type=int, default=10)
        p.add_argument("--actions", default="place,sell,target", help="of place, target, sell (cycle order "
                                                                      "place -> target -> sell)")
        p.add_argument("--interval-s", type=float, default=2.0)
        p.set_defaults(workers=0, preset="default", think_mode=None, decision_log=None, allow_private=False,
                       online=False)
    else:
        p.add_argument("--workers", type=int, default=8)
        p.add_argument("--preset", default="default")
        p.add_argument("--think-mode", choices=("deferred", "inline"), default="deferred")
        p.add_argument("--decision-log", default=None, help="the player's decision / fork log (.jsonl[.gz])")
        p.add_argument("--net", default=None, metavar="WEIGHTS",
                       help="the network plays (decision_core.net_player.NetLivePlayer, the stage 5 checks on) from "
                            "this weights file ('random': random moves); default: the plan bot")
        p.add_argument("--allow-private", action="store_true",
                       help="E5 option b only: also accept a live online private match (asks for a typed line)")
        p.add_argument("--online", action="store_true",
                       help="E10: also accept a live online Arena match, only with the dylib's mode file "
                            "'matchmaking' and the typed line (asks for it)")


def _loadout_arg(s: str) -> tuple[str, ...]:
    import argparse

    from bloonsim.live.practice import parse_loadout

    try:
        return parse_loadout(s)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _live_loadout_arg(s: str) -> tuple[str, ...]:
    """``arena --loadout``: :func:`_loadout_arg` plus [live-no-manual-aim]: a tower of ``loadouts.MANUAL_AIM_TOWERS``
    (the bot cannot aim it live) is refused at the command line, before any lock or launch."""
    import argparse

    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

    towers = _loadout_arg(s)
    banned = [t for t in towers if t in MANUAL_AIM_TOWERS]
    if banned:
        raise argparse.ArgumentTypeError(
            f"loadout {','.join(towers)}: {', '.join(banned)} is a manual-aim tower (loadouts.MANUAL_AIM_TOWERS: "
            f"{', '.join(MANUAL_AIM_TOWERS)}); the live bot plays no manual-aim tower (owner rule 2026-11-03). "
            "Pick other towers or leave --loadout out for the bot's own loadout table")
    return towers


def default_live_loadout() -> tuple[str, ...]:
    """The practice / arena ``--loadout`` default: the bot's one loadout (``league.game.BOT_TOWERS``)."""
    from bloonsim.league.game import BOT_TOWERS

    return BOT_TOWERS


def main(argv: list[str] | None = None, *, opener: Callable[..., Any] | None = None,
         confirm: Callable[[str], str] = input, out: Callable[[str], None] = print,
         window_finder: Callable[[], Any] | None = None, practice_game: Callable[..., Any] | None = None,
         arena_game: Callable[..., Any] | None = None, ui_tree: Callable[..., Any] | None = None) -> int:
    """``ui_tree``: the ``--ui`` tree factory (``names=`` -> a tree; tests pass a fake's; default
    :class:`LazyUITree`)."""
    import argparse

    ap = argparse.ArgumentParser(description="the live bot on the real client (offline, plus E10's one arena match; "
                                             "dry run by default)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    _session_args(sub.add_parser("live", help="E4: the bot plays the current match (dry run unless --armed)"),
                  probe=False)
    pr = sub.add_parser("practice", help="E4: launch the game, enter a Battle School practice match, the bot plays "
                                         "it (dry run unless --armed), leave, quit")
    _session_args(pr, probe=False)
    pr.add_argument("--loadout", type=_loadout_arg, default=None,
                    help="up to three towers picked in the practice lobby (default: the bot's own loadout table, "
                         "loadout.loadouts.choice: the pooled pro row the bot has openings for, rows with a "
                         "manual-aim tower skipped)")
    pr.add_argument("--max-ticks", type=int, default=None, help="end the bot's run after this many engine ticks")
    pr.add_argument("--nav-dir", default=None, help="the navigation's log and shots (default <trace dir>/practice_nav)")
    pr.add_argument("--overlay", action=argparse.BooleanOptionalAction, default=False,
                    help="show the live overlay (python -m bloonsim.live.overlay, over the game window: read-only, "
                         "click-through, on the game's Space) from the launch to the end of the run (default off for practice)")
    ar = sub.add_parser("arena", help="E10: launch the game in matchmaking mode, play ONE live online Battle Arena "
                                      "match in Yellow Stadium (armed, --online), leave, quit")
    _session_args(ar, probe=False)
    ar.set_defaults(trace_dir=None)  # <session dir>/traces unless given
    ar.add_argument("--session-dir", default=None,
                    help="the session's folder (default game_data/live_sessions/arena_<UTC start>/, a new one per "
                         "run); every per-session path not given defaults into it: --trace-dir traces/, --nav-dir "
                         "nav/, --once-file nav/arena_once.json, --summary summary.json, --latency-log lat.jsonl, "
                         "--decision-log dec.jsonl.gz, --actuation-log act.jsonl, the reading reading.md. One match "
                         "per session dir")
    ar.add_argument("--loadout", type=_live_loadout_arg, default=None,
                    help="as practice's (the arena lobby's picker); a manual-aim tower (DartlingGun, MortarTower) is "
                         "refused")
    ar.add_argument("--max-ticks", type=int, default=None, help="end the bot's run after this many engine ticks")
    ar.add_argument("--nav-dir", default=None, help="the navigation's log (default <session dir>/nav)")
    ar.add_argument("--shots-dir", default="screen_calibration/lobby",
                    help="the read-only reference set (the first carousel view nav_arena_7.png); never written by a "
                         "run: its shots go to the nav dir")
    ar.add_argument("--once-file", default=None, help="the attempt record that refuses a second match (default "
                                                      "<nav dir>/arena_once.json)")
    ar.add_argument("--queue-s", type=float, default=120.0, help="matchmaking: wait this long for an opponent")
    ar.add_argument("--arena-room", default=None,
                    help="the arena room to enter (an ARENA_ROOMS data name or the owner's name: 'Ceramic' / "
                         "'Yellow Stadium'; default practice.ARENA_ROOM, Yellow Stadium)")
    ar.add_argument("--accept-ban-risk", default=None, metavar="LINE",
                    help="the typed line 'I accept the ban risk' given non-interactively, for both locks (the "
                         "matchmaking launch and --online); only on the owner's go (2026-11-02: one Yellow Stadium "
                         "match). Default: asked on stdin")
    ar.add_argument("--overlay", action=argparse.BooleanOptionalAction, default=True,
                    help="show the live overlay (python -m bloonsim.live.overlay --session <session dir>, over the game "
                         "window: read-only, click-through, on the game's Space) from the launch to the end of the run; its "
                         "pid is the nav.jsonl 'overlay' row (default on; --no-overlay: none)")
    ar.add_argument("--no-reading", dest="reading", action="store_false",
                    help="do not write the match reading (<session dir>/reading.md, tools/match_reading.py) at "
                         "the end")
    pw = sub.add_parser("powers", help="launch the game, main menu -> POWERS & TOWERS -> the powers page (--explore: "
                                       "its UI trees dumped, nothing tapped but the route), main menu, quit")
    _session_args(pw, probe=False)
    pw.add_argument("--want", nargs="+", default=None,
                    help="the powers wanted equipped (default league.game.BOT_POWERS); read back only for now")
    pw.add_argument("--explore", action="store_true",
                    help="the read-only walk: dump the route's trees to <nav dir>/powers_tree.json")
    pw.add_argument("--equip", action="store_true",
                    help="equip the --want powers into the loadout (navigator2.PowersEquip); exit 0 only when the "
                         "slots read back exactly them")
    pw.add_argument("--nav-dir", required=True, help="the navigation's log (nav.jsonl) and powers_tree.json")
    _session_args(sub.add_parser("probe", help="E1 / E6: place / target / sell latency probe"), probe=True)
    r = sub.add_parser("replay", help="the dry-run chain on a recorded trace (plan errors by kind)")
    r.add_argument("trace")
    _common(r)
    r.add_argument("--fast", action="store_true", help="the trace's tick clock, lockstep")
    r.add_argument("--speed", type=float, default=1.0)
    r.add_argument("--workers", type=int, default=0)
    r.add_argument("--preset", default="default")
    r.add_argument("--think-mode", choices=("deferred", "inline"), default="deferred")
    r.add_argument("--decision-log", default=None)
    r.add_argument("--net", default=None, metavar="WEIGHTS", help="as live's --net")
    r.add_argument("--summary", default=None)
    r.add_argument("--max-ticks", type=int, default=None)
    r.add_argument("--skip-ticks", type=int, default=0)
    r.add_argument("--echo", action="store_true", help="print every planned click")
    r.set_defaults(max_rate=0.0, max_actions=0)
    a = ap.parse_args(argv)
    if a.cmd != "replay" and not a.ui and a.calib is None:
        ap.error("--calib is required (unless --ui)")
    if a.cmd in ("live", "practice", "arena"):  # a real match never thinks on the Python engine
        from bloonsim.fast import compiled_problem

        why = compiled_problem()
        if why:
            out(f"refused: {why}")
            return 2
    a.ui_tree_factory = ui_tree
    a.session = new_session_id()
    a.argv = list(sys.argv[1:] if argv is None else argv)
    out(f"session {a.session}")
    if a.cmd == "replay":
        return cmd_replay(a, out=out)
    if a.cmd == "practice":
        return cmd_practice(a, opener=opener, confirm=confirm, out=out, window_finder=window_finder,
                            practice_game=practice_game)
    if a.cmd == "powers":
        return cmd_powers(a, out=out, practice_game=practice_game)
    if a.cmd == "arena":
        return cmd_arena(a, opener=opener, confirm=confirm, out=out, window_finder=window_finder,
                         arena_game=arena_game)
    return _session(a, probe=a.cmd == "probe", opener=opener, confirm=confirm, out=out, window_finder=window_finder)


if __name__ == "__main__":
    raise SystemExit(main())

"""The navigation's session pieces: the JSONL session log, the stop switch and the guarded input backend.  [IO]

Moved unchanged from ``bloonsim/btv/session.py`` (the Battles TV menu-walking recorder, archived under
``archive/btv_recorder/``; last run in bbeff39a). ``live.practice.real_world`` wraps the in-process input
(``btv.inproc.InProcBackend``) in :class:`GuardedBackend` for the menu / lobby / Quit?-flag clicks of the practice
navigation; :class:`SessionLog` writes ``nav.jsonl`` (``live.practice``, ``tools/take_lobby_shots.py``) and the
headless harvester's log (``bloonsim.btv.__main__``).

* :class:`SessionLog`: JSON lines, one row per event (``kind`` + fields, ``t`` wall time, ``el`` seconds since the
  start), flushed per line.
* :class:`StopSwitch`: the stop file (and Ctrl-C) checked before every event: :class:`StopRequested`.
* :class:`GuardedBackend`: no event at all in phase 0, no click / press inside a denylisted rectangle, clicks paced
  (``min_gap_s`` + jitter), at most ``max_clicks`` clicks (then :class:`Disarmed`), only search-field keys; an
  in-process input failure ends the session (dormant -> :class:`Disarmed`, else :class:`HumanNeeded`).
"""

from __future__ import annotations

import json
import math
import random
import re
import time
from pathlib import Path
from typing import Any, Callable, Sequence

#: keys the session may type (the search field): letters, digits, space, return, backspace, escape
_KEY_OK = re.compile(r"^([a-z0-9]|space|return|backspace|delete|escape|minus|period|underscore)$")


# ------------------------------------------------------------------------------------------------------------------
# errors
# ------------------------------------------------------------------------------------------------------------------
class StopRequested(Exception):
    """The stop file appeared (or Ctrl-C): no further event is posted."""


class ClickRefused(RuntimeError):
    """A click the policy forbids (by name or by rectangle); the session ends (a wrong click is the risk)."""


class Disarmed(RuntimeError):
    """The rate cap was exceeded: the backend refuses every further event."""


class HumanNeeded(RuntimeError):
    """A screen only the user can pass (sign-in, already online, an ad / purchase popup). Exit 4."""


# ------------------------------------------------------------------------------------------------------------------
# log, stop switch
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


# ------------------------------------------------------------------------------------------------------------------
# the guarded input backend
# ------------------------------------------------------------------------------------------------------------------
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

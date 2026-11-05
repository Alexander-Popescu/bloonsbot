"""The live think runner: the decision player's thinks on a background thread (branch ``live-async``;
``docs/live/G3_PLAN_2026-10-21.md`` §3.1; docs/io/LIVE_MEMORY.md §10.4).  [IO]

:class:`ThreadRunner` implements ``decision.thinks.ThinkRunner`` for ``SearchConfig.think_mode="deferred"``: one daemon
thread named ``LiveLoop-think`` runs the submitted thinks' run stages (``fn(stop)``) one at a time from a priority
queue (``thinks.PRIORITY``, then submit order: the field survival scan, the kill scan, threat / event thinks, the
anytime loop, speculation last). One thread (the fork executor has one user); a running think of a lower priority
yields cooperatively to a waiting scan / kill ticket: its stop fires, it returns its partial verdict
(``timing.yielded_for``), so a scan starts within one fork of its submit. A scan think is never late-stopped.
The decider thread only preps a think (``SearchPlayer._prep_X``) and submits it; ``act`` never forks and never waits
for a fork, except in the lockstep replay below.

* ``stop()`` (the finders' ``should_stop``) is true once the ticket is cancelled, or (real time) once the loop clock
  passes ``tick_time(ready_tick + late_stop)``: ``late_stop_ticks`` (30) for a periodic think, ``late_stop_event_ticks``
  (12) for an event / survive / counter think. ``tick_time`` maps an engine tick to the loop clock from the newest
  stamped frame (``LiveLoop`` binds it); a stopped think returns its partial verdict (true fork counts).
* ``ready(now)`` returns the finished tickets with ``ready_tick <= now`` in submit order (each once). With
  ``lockstep`` (the loop's "as fast as possible" replay, ``--fast``) it first blocks until every live ticket with
  ``ready_tick <= now`` has finished and the time stop is off: harness (``thinks.InlineRunner(deferred=True)``) and
  live give the same records (``tests/live/test_decider.py::test_deferred_loop_equals_deferred_harness``).
* An exception of ``fn`` is returned as the result with an ``error`` timing (the player re-raises a
  ``ForkPoolError`` at collection, as it did inline).

The think thread is the only user of the player's fork executor in deferred mode (``SearchPlayer`` raises on
``checkpoint_reserve`` with ``deferred``: the CHECKPOINT query would fork on the decider thread).
"""

from __future__ import annotations

import heapq
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from bloonsim.decision.thinks import (EVENT_KINDS, KINDS, NO_LATE_STOP_KINDS, YIELD_PRIORITY, ThinkTicket,
                                      ThinkTiming)

__all__ = ["ThreadRunner"]


@dataclass(eq=False)
class _Item:
    seq: int
    ticket: ThinkTicket
    fn: Callable[[Any], Any]
    t_submit: float
    state: str = "queued"  # queued | running | done
    cancelled: bool = False
    out: Any = None
    timing: ThinkTiming = field(default_factory=ThinkTiming)


class ThreadRunner:
    """See the module docstring. ``clock``: the loop clock the time stop compares with ``tick_time`` (wall time live,
    the trace's tick clock in a lockstep replay, where the time stop is off anyway); ``tick_time``: engine tick ->
    loop clock (None: no time stop until :class:`~bloonsim.live.loop.LiveLoop` binds one)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 tick_time: Callable[[int], float] | None = None, *, lockstep: bool = False,
                 late_stop_ticks: int = 30, late_stop_event_ticks: int = 12, name: str = "LiveLoop-think") -> None:
        self.clock = clock
        self.tick_time = tick_time
        self.lockstep = bool(lockstep)
        self.late_stop_ticks = int(late_stop_ticks)
        self.late_stop_event_ticks = int(late_stop_event_ticks)
        self.name = name
        self._cv = threading.Condition()
        self._heap: list[tuple[int, int, _Item]] = []
        self._items: dict[int, _Item] = {}  # live items (not cancelled, not yet returned by ready)
        self._seq = 0
        self._thread: threading.Thread | None = None
        self._closed = False
        self.ran = 0  # run stages started (reporting)
        self.stopped = 0  # of which their stop fired
        self.yielded = 0  # of which they yielded to a waiting scan / kill ticket

    # ---- the protocol ----
    def submit(self, ticket: ThinkTicket, fn: Callable[[Any], Any]) -> None:
        with self._cv:
            if self._closed:
                raise RuntimeError("ThreadRunner is closed")
            self._seq += 1
            it = _Item(self._seq, ticket, fn, time.perf_counter())
            self._items[it.seq] = it
            heapq.heappush(self._heap, (int(ticket.priority), it.seq, it))
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name=self.name, daemon=True)
                self._thread.start()
            self._cv.notify_all()

    def ready(self, now_tick: int) -> list[tuple[ThinkTicket, Any, ThinkTiming]]:
        now = int(now_tick)
        with self._cv:
            if self.lockstep:
                while not self._closed and any(it.state != "done" and it.ticket.ready_tick <= now
                                               for it in self._items.values()):
                    self._cv.wait(timeout=0.5)
            out = [it for it in sorted(self._items.values(), key=lambda i: i.seq)
                   if it.state == "done" and it.ticket.ready_tick <= now]
            for it in out:
                del self._items[it.seq]
        return [(it.ticket, it.out, it.timing) for it in out]

    def cancel(self, kinds: set[str]) -> list[ThinkTicket]:
        with self._cv:
            gone = [it for it in sorted(self._items.values(), key=lambda i: i.seq) if it.ticket.kind in kinds]
            for it in gone:
                it.cancelled = True  # queued: skipped by the worker; running: its stop fires; done: never returned
                del self._items[it.seq]
            self._cv.notify_all()
        return [it.ticket for it in gone]

    def busy(self, kinds: set[str] | None = None) -> bool:
        with self._cv:
            return any(it.state != "done" and (kinds is None or it.ticket.kind in kinds)
                       for it in self._items.values())

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self.cancel(set(KINDS))
            self._cv.notify_all()
            th = self._thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=10.0)
        self._thread = None

    # ---- the think thread ----
    def _waiting_over(self, it: _Item) -> _Item | None:
        """The queued ticket ``it`` yields to: priority <= ``YIELD_PRIORITY`` and above ``it``'s (the scan, then
        the kill scan); None when there is none."""
        p = int(it.ticket.priority)
        if getattr(it.ticket, "hold", False):  # [kill.no_yield] a kill think holding an affordable kill
            return None
        with self._cv:
            best = None
            for q, _s, other in self._heap:
                if other.cancelled or other.state != "queued" or q > YIELD_PRIORITY or q >= p:
                    continue
                if best is None or (q, other.seq) < (int(best.ticket.priority), best.seq):
                    best = other
            return best

    def _stop_for(self, it: _Item) -> Callable[[], bool]:
        """``stop()``: cancelled; or (real time) a higher-priority scan / kill ticket waits (cooperative yield, the
        partial verdict; ``timing.yielded_for``); or the late stop, never for ``NO_LATE_STOP_KINDS`` (the field
        survival scan runs only on a failing forecast and always delivers). Lockstep: cancel only."""
        late = self.late_stop_event_ticks if it.ticket.kind in EVENT_KINDS or getattr(it.ticket, "event", False) \
            else self.late_stop_ticks
        limit = int(it.ticket.ready_tick) + int(late)
        no_late = it.ticket.kind in NO_LATE_STOP_KINDS

        def stop() -> bool:
            if it.cancelled or it.timing.yielded_for is not None:
                fired = True
            elif self.lockstep:
                fired = False  # the replay waits for every think due: no wall time enters a verdict
            else:
                other = self._waiting_over(it)
                if other is not None:
                    it.timing.yielded_for = other.ticket.kind
                    self.yielded += 1
                    fired = True
                elif no_late:
                    fired = False
                else:
                    tt = self.tick_time
                    fired = tt is not None and self.clock() >= tt(limit)
            if fired:
                it.timing.stopped = True
            return fired

        return stop

    def _work(self) -> None:
        while True:
            with self._cv:
                while not self._heap and not self._closed:
                    self._cv.wait()
                if self._closed and not self._heap:
                    return
                if not self._heap:
                    continue
                _p, _s, it = heapq.heappop(self._heap)
                if it.cancelled:
                    continue
                it.state = "running"
            t0 = time.perf_counter()
            it.timing.wait_ms = round(1000.0 * (t0 - it.t_submit), 3)
            self.ran += 1
            try:
                out = it.fn(self._stop_for(it))
            except BaseException as e:  # noqa: BLE001 - handed to the player at collection
                out = e
                it.timing.error = f"{type(e).__name__}: {e}"
            it.timing.run_ms = round(1000.0 * (time.perf_counter() - t0), 3)
            with self._cv:
                it.out = out
                it.state = "done"
                if it.timing.stopped:
                    self.stopped += 1
                self._cv.notify_all()

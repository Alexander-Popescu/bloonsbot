"""Live loop plumbing: timestamped observations, a freshness log, the reaction-delay hook, the 10 Hz loop.  [IO]

The estimator loop (capture -> perceive -> Observation, about 10 Hz) must never wait for the mouse. So:

* ``ThreadedCapture`` grabs frames on its own thread (capture overlaps perception, as a screen keeps drawing).
* ``ObservationPipeline.step()`` takes the newest frame, runs the estimator and returns a ``StampedObservation``:
  the Estimate plus monotonic timestamps of capture start / end, dequeue, perception end and Observation end.
  Every step goes into a ``FreshnessLog`` (rolling window, optional JSON-lines file, ``logging``), which
  summarises the end-to-end latency and turns it into ``reaction_delay_ticks`` for the decision layer (the hook
  below).
* ``actuator.AsyncExecutor`` takes actions on a queue (``submit`` never blocks) and runs them on its own thread;
  it verifies them against the *next* frames this loop publishes through ``observe()`` (a frame counts only when
  its capture started after the last input of the action). It never captures, reads or touches the estimator:
  finished tickets come back from ``observe()`` and ``LiveLoop`` books the successful ones into the estimator on
  the loop thread.
* Per action: click -> first captured frame showing the effect ("click-to-screen") and click -> verified
  Observation (``AsyncExecutor.latency_summary()``).

Reaction-delay hook: the decision layer's simulated reaction delay (``match.runner.PlayerSlot.reaction_delay_ticks``,
``match.pool``, ``players.bot_adapter``'s ``opponent_reaction_delay_ticks``) is meant to equal what the live bot
really has: frame age at decision time + decision time + input latency. ``FreshnessLog.reaction_delay_ticks()``
computes it from the measurement; ``slot_kwargs()`` gives ``{"reaction_delay_ticks": n}`` for
``PlayerSlot(player, **log.slot_kwargs())`` / ``dataclasses.replace(slot, **...)``, and ``subscribe(fn)`` calls
``fn(n)`` whenever the value changes. This module imports nothing from the decision code: it is a hook, not a
dependency.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Sequence

import numpy as np

from bloonsim.screen.actuator import ActionTicket, AsyncExecutor

log = logging.getLogger("bloonsim.screen.live")

TICKS_PER_SECOND = 60


# ---------------------------------------------------------------------------------------------------------------
# timestamped observations
# ---------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class StampedObservation:
    """One estimator step. Times are ``time.monotonic()`` seconds (or the pipeline's clock); ``game_t`` is the time
    the estimator was given (seconds since the loop started)."""

    seq: int
    estimate: Any
    t_capture_start: float
    t_capture_end: float
    t_perceived: float
    t_built: float
    game_t: float
    t_dequeued: float | None = None  # when the loop took the frame (a ThreadedCapture frame may wait for it)

    @property
    def observation(self) -> Any:
        return self.estimate.observation

    @property
    def latency_s(self) -> float:
        """End to end: capture start -> Observation ready (how old the newest information is when the decision
        layer gets it)."""
        return self.t_built - self.t_capture_start

    def stages_ms(self) -> dict[str, float]:
        tq = self.t_capture_end if self.t_dequeued is None else self.t_dequeued
        return {"capture": 1000 * (self.t_capture_end - self.t_capture_start),
                "wait": 1000 * (tq - self.t_capture_end),
                "perceive": 1000 * (self.t_perceived - tq),
                "build": 1000 * (self.t_built - self.t_perceived),
                "total": 1000 * self.latency_s}

    def age_s(self, now: float) -> float:
        return now - self.t_capture_start


def reaction_delay_ticks(latency_s: float, *, decide_s: float = 0.0, actuate_s: float = 0.0,
                         tps: int = TICKS_PER_SECOND) -> int:
    """Simulated reaction delay that matches a live bot: information age + decision + input, in game ticks
    (rounded up)."""
    return max(0, int(math.ceil((latency_s + decide_s + actuate_s) * tps - 1e-9)))


@dataclass
class FreshnessLog:
    """Rolling record of observation latency; the source of the decision layer's ``reaction_delay_ticks``.

    ``quantile``: which latency the delay is built from (0.9: a slightly pessimistic bot). ``decide_s`` /
    ``actuate_s``: the other two parts of the reaction (decision time; input -> game, e.g. the measured
    click-to-screen latency minus the capture period)."""

    window: int = 600
    path: str | None = None  # JSON lines, one per step
    quantile: float = 0.9
    decide_s: float = 0.0
    actuate_s: float = 0.0
    every: int = 50  # log a summary line every this many steps
    rows: deque = field(default_factory=deque)
    n: int = 0
    _subs: list = field(default_factory=list)
    _last_ticks: int | None = None
    _fh: Any = None

    def record(self, s: StampedObservation) -> None:
        st = s.stages_ms()
        self.rows.append(st)
        while len(self.rows) > self.window:
            self.rows.popleft()
        self.n += 1
        if self.path is not None:
            if self._fh is None:
                self._fh = open(self.path, "a", encoding="utf-8")
            self._fh.write(json.dumps({"seq": s.seq, "t": round(s.t_capture_start, 4), "game_t": round(s.game_t, 3),
                                       **{k: round(v, 2) for k, v in st.items()}}) + "\n")
            self._fh.flush()
        if self.every and self.n % self.every == 0:
            sm = self.summary()
            log.info("observation latency ms: mean %.1f p50 %.1f p90 %.1f max %.1f -> reaction_delay_ticks %d",
                     sm["total"]["mean"], sm["total"]["p50"], sm["total"]["p90"], sm["total"]["max"],
                     self.reaction_delay_ticks())
        t = self.reaction_delay_ticks()
        if t != self._last_ticks:
            self._last_ticks = t
            for fn in list(self._subs):
                fn(t)

    def summary(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        if not self.rows:
            return out
        for k in self.rows[0]:
            v = np.array([r[k] for r in self.rows])
            out[k] = {"mean": round(float(v.mean()), 2), "p50": round(float(np.percentile(v, 50)), 2),
                      "p90": round(float(np.percentile(v, 90)), 2), "p95": round(float(np.percentile(v, 95)), 2),
                      "max": round(float(v.max()), 2)}
        out["n"] = {"steps": float(len(self.rows))}
        return out

    def latency_s(self, q: float | None = None) -> float:
        if not self.rows:
            return 0.0
        return float(np.percentile([r["total"] for r in self.rows], 100 * (self.quantile if q is None else q))) / 1000

    # ---- the hook ----
    def reaction_delay_ticks(self, tps: int = TICKS_PER_SECOND) -> int:
        return reaction_delay_ticks(self.latency_s(), decide_s=self.decide_s, actuate_s=self.actuate_s, tps=tps)

    def slot_kwargs(self) -> dict[str, int]:
        return {"reaction_delay_ticks": self.reaction_delay_ticks()}

    def subscribe(self, fn: Callable[[int], None]) -> None:
        self._subs.append(fn)

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


class ThreadedCapture:
    """Captures on its own thread (at most ``hz`` frames per second) so capture overlaps perception, like a screen
    that keeps producing frames. ``grab_stamped()`` returns the newest frame not handed out yet with its capture
    start / end times, waiting for one if needed. Read-only: it only calls ``capture.grab()``."""

    def __init__(self, capture: Any, *, hz: float = 30.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.capture = capture
        self.period = 1.0 / hz if hz > 0 else 0.0
        self.clock = clock
        self._cv = threading.Condition()
        self._item: tuple | None = None
        self._n = 0
        self._taken = 0
        self._stop = False
        self.grabbed = 0
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="ThreadedCapture", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            t_a = self.clock()
            try:
                frame, win = self.capture.grab()
            except BaseException as exc:  # surfaced to the consumer
                with self._cv:
                    self.error = exc
                    self._cv.notify_all()
                return
            t_b = self.clock()
            with self._cv:
                self._n += 1
                self.grabbed += 1
                self._item = (frame, win, t_a, t_b, self._n)
                self._cv.notify_all()
            rest = self.period - (self.clock() - t_a)
            if rest > 0:
                time.sleep(rest)

    def grab_stamped(self, timeout: float = 5.0) -> tuple[Any, Any, float, float]:
        deadline = self.clock() + timeout
        with self._cv:
            while self._item is None or self._item[4] == self._taken:
                if self.error is not None:
                    raise RuntimeError("capture thread failed") from self.error
                rest = deadline - self.clock()
                if rest <= 0:
                    raise TimeoutError("no new frame")
                self._cv.wait(rest)
            frame, win, t_a, t_b, n = self._item
            self._taken = n
        return frame, win, t_a, t_b

    def grab(self) -> tuple[Any, Any]:
        frame, win, _a, _b = self.grab_stamped()
        return frame, win

    def close(self) -> None:
        self._stop = True
        self._thread.join(2.0)


class ObservationPipeline:
    """capture -> perceive -> Observation, timestamped. ``capture.grab() -> (frame, window)`` (or a
    ``ThreadedCapture``, whose own capture timestamps are used); ``estimator`` a ``StateEstimator``;
    ``game_time()`` the time to give the estimator (default: seconds since construction)."""

    def __init__(self, capture: Any, estimator: Any, *, clock: Callable[[], float] = time.monotonic,
                 game_time: Callable[[], float] | None = None, freshness: FreshnessLog | None = None,
                 full_every: int = 1, realtime: bool = True) -> None:
        self.capture = capture
        self.realtime = realtime
        self.estimator = estimator
        self.clock = clock
        self.t0 = clock()
        self.game_time = game_time or (lambda: self.clock() - self.t0)
        self.freshness = freshness if freshness is not None else FreshnessLog()
        self.full_every = full_every
        self.seq = 0
        self.last: StampedObservation | None = None

    def step(self) -> StampedObservation:
        c = self.clock
        if hasattr(self.capture, "grab_stamped"):
            frame, _win, t_a, t_b = self.capture.grab_stamped()
        else:
            t_a = c()
            frame, _win = self.capture.grab()
            t_b = c()
        t_q = c()
        # the game time the frame shows: game_time() now, minus the wall time since its capture started (the game
        # runs on the wall clock); ``realtime=False`` for a game whose clock only moves when told to
        gt = self.game_time() - (max(0.0, c() - t_a) if self.realtime else 0.0)
        e = self.estimator.update(frame, gt, full=bool(self.full_every) and self.seq % self.full_every == 0)
        t_d = c()
        # the estimator builds the Observation at the end of update(): perception = its stage timings (the "bloons"
        # stage spans the HUD read that runs beside the detection), build = the rest (tracking, economy, Observation)
        tm = e.timings_ms or {}
        wall = [k for k in ("canon", "bloons", "towers") if k in tm]
        perceive_s = sum(tm[k] for k in wall) / 1000 if wall else (t_d - t_q)
        t_p = min(t_d, t_q + perceive_s)
        self.seq += 1
        s = StampedObservation(self.seq, e, t_a, t_b, t_p, t_d, gt, t_q)
        self.freshness.record(s)
        self.last = s
        return s


# ---------------------------------------------------------------------------------------------------------------
# the loop
# ---------------------------------------------------------------------------------------------------------------
@dataclass
class LoopStats:
    frames: int = 0
    wall_s: float = 0.0
    step_ms: list = field(default_factory=list)  # capture + perceive + build per frame
    actuator_ms: list = field(default_factory=list)  # time the loop spent in submit / observe / booking
    periods_ms: list = field(default_factory=list)

    @property
    def hz(self) -> float:
        return self.frames / self.wall_s if self.wall_s > 0 else 0.0

    def summary(self) -> dict[str, Any]:
        def q(v: list, p: float) -> float:
            return round(float(np.percentile(v, p)), 2) if v else 0.0

        return {"frames": self.frames, "hz": round(self.hz, 2), "step_ms_mean": round(float(np.mean(self.step_ms)), 1)
                if self.step_ms else 0.0, "step_ms_p95": q(self.step_ms, 95),
                "period_ms_p95": q(self.periods_ms, 95), "actuator_ms_max": q(self.actuator_ms, 100),
                "actuator_ms_mean": round(float(np.mean(self.actuator_ms)), 3) if self.actuator_ms else 0.0}


class LiveLoop:
    """The estimator loop at ``hz``: pipeline step, publish to the executor, book finished actions into the
    estimator (on this thread), hand the stamped observation to ``decide(s) -> actions`` (optional)."""

    def __init__(self, pipeline: ObservationPipeline, executor: AsyncExecutor | None = None, *, hz: float = 10.0,
                 decide: Callable[[StampedObservation], Sequence[Any]] | None = None,
                 on_frame: Callable[[StampedObservation], None] | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.pipeline = pipeline
        self.executor = executor
        self.hz = hz
        self.decide = decide
        self.on_frame = on_frame
        self.sleep = sleep
        self.stats = LoopStats()
        self.booked: list[ActionTicket] = []

    def tick(self) -> StampedObservation:
        s = self.pipeline.step()
        c = self.pipeline.clock
        a0 = c()
        if self.executor is not None:
            for t in self.executor.observe(s):
                if t.ok and self.pipeline.estimator is not None and hasattr(self.pipeline.estimator, "note_action"):
                    tid = self.pipeline.estimator.note_action(t.action, s.game_t)
                    t.result = replace(t.result, tower_id=tid)
                self.booked.append(t)
            if self.decide is not None:
                for act in self.decide(s) or ():
                    self.executor.submit(act)
        self.stats.actuator_ms.append(1000 * (c() - a0))
        self.stats.step_ms.append(1000 * s.latency_s)
        if self.on_frame is not None:
            self.on_frame(s)
        return s

    def run(self, seconds: float | None = None, frames: int | None = None,
            until: Callable[[], bool] | None = None) -> LoopStats:
        c = self.pipeline.clock
        period = 1.0 / self.hz
        t_start = c()
        nxt = t_start
        last = None
        while True:
            now = c()
            if seconds is not None and now - t_start >= seconds:
                break
            if frames is not None and self.stats.frames >= frames:
                break
            if until is not None and until():
                break
            if last is not None:
                self.stats.periods_ms.append(1000 * (now - last))
            last = now
            self.tick()
            self.stats.frames += 1
            nxt += period
            rest = nxt - c()
            if rest > 0:
                self.sleep(rest)
            else:
                nxt = c()  # running late: no catch-up burst
        self.stats.wall_s = c() - t_start
        return self.stats

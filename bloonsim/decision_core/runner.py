"""The lab runner (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.1 / §2.5, T7): one object that owns the table
store, the lab scheduler, both labs and the economy enumeration, so a caller (the replay tool; the table player,
``decision_core.player``, T9) hands it each state and reads the tables back.

``on_state(state, me, tick, belief)``: publishes the ECO pair (``economy.eco_table.eco_rows``), enumerates our
economy moves (``economy.moves.enumerate_economy_moves``; kept as :attr:`LabRunner.economy_moves`), refreshes the
OffenceLab (the RUSH table) and the DefenceLab (THREAT and ANSWER; the economy moves our cash affords are appended to
its answers, ``DefenceLab.refresh(extra_answers=)``, so each is forked against the threats and its P1 is exact) and
returns the
latest ``TableSet``. The labs' forks run when the scheduler steps: :meth:`run_until_idle` (offline; the live loop
starts the scheduler's thread instead, ``scheduler.start()``). :meth:`context` is the ``CoreContext`` a core decides
with. :meth:`stats` gives the scheduler's counters, both labs' refresh summaries and the timings.

Executors: ``executor`` (an ``InProcessExecutor`` by default; ``workers=N`` opens a ``fork.pool.ForkPool`` of N
workers that :meth:`close` closes; ``workers="all"``: ``os.cpu_count()``; ``reserve_core_workers``: the pool's
reserve, default the pool's, 0 for the table player whose core forks nothing).

**Incremental mode** (``incremental=True``, T9: the table player, live and headless). ``on_state`` never waits for
the labs and does not restart them on every state: it publishes the ECO pair and enumerates the economy moves (every
call), then decides which lab to re-base (:meth:`_due`) and only *queues* that re-base (the enumeration of a RUSH
table alone is ~150 ms at r13): the labs' thread (:meth:`start`, live) or :meth:`step` (headless, inside the
decision's lab budget) applies it (:meth:`apply_pending`, the newest state per lab). A lab is re-based:

* the OffenceLab (``OffenceLab.refresh``: re-enumerates the specs, marks the rows whose deps changed dirty, the
  rest keep their rows and are resubmitted at their stale priority) on a *major* change (the round, his board, his
  lives in steps of :data:`LIVES_STEP`, the belief's support), on a *minor* one (his cash in $50 steps, our L0
  cash in $100 steps, his exact lives) once ``min_rebase_ticks`` passed since its last base, and at least every
  ``rebase_ticks``;
* the DefenceLab (``DefenceLab.refresh``: a new generation, its hold first; the previous generation's queued answers
  are dropped) on a major change (the round, our board, our lives in steps of :data:`LIVES_STEP`, his board), on a
  minor one (his cash in $250 steps, the affordable economy moves, our exact lives) only once the current
  generation has finished, on a new send of his against us (``rebase_on_send_min_ticks`` after its last base, the
  generation finished or not), and at least every ``rebase_ticks``. A generation restarted every second never finishes
  its answers, which is why the minor changes wait for the generation. No re-base at all (a forced one stays
  queued) while the current generation's hold row has not landed, unless our lives fall (``on_state(lives_falling=)``)
  and the generation is older than ``max_staleness_ticks``: a re-base after each action of ours discarded the
  unfinished hold every time and no hold row was left (park 2026-11-12); :attr:`abandoned` counts the generations
  replaced before their hold row landed (:attr:`abandoned_falling`: under that exception). :meth:`invalidate` is
  idempotent per acted tick.

The forks run when the scheduler steps: the labs' thread, :meth:`step`, or :meth:`run_until_idle` (the offline tools,
which re-base both labs synchronously on every state, ``incremental=False``, the default). :attr:`last` says which
lab was re-based and why; :meth:`pending` what is queued.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from bloonsim.decision_core.interface import CoreContext

#: incremental mode: a lab is re-based at least this often (ticks since its base; below the core's 600-tick
#: staleness so the hold row of a quiet board never ages out)
REBASE_TICKS = 300
#: incremental mode: a new send of his against us (his purchase counter ``stats["sends"]`` grew, else a wave in
#: flight / in our queue not there at the last base; a wave leaving the queue is none) re-bases the DefenceLab once
#: this many ticks passed since its last base (0: on every new send; a large value: no send trigger, the round /
#: board / lives / ``rebase_ticks`` triggers only). On a quiet board his rush was otherwise read only at the 300-tick
#: re-base (DUDOLCK/0@12374, fixes 1+2: hold row t13328 read until t13610, the rush first read at t13670, dead)
REBASE_ON_SEND_MIN_TICKS = 30
#: incremental mode: a minor input change re-bases the OffenceLab at most this often
MIN_REBASE_TICKS = 60
#: incremental mode: lives in steps of this many are a major change (each life lost is a minor one: a leaking
#: round re-based the DefenceLab on every decision and its answers never finished, park 2026-11-07)
LIVES_STEP = 10
#: incremental mode: a DefenceLab generation older than this (ticks) may be replaced before its hold row has landed,
#: and only while our lives fall (the core's staleness limit)
MAX_STALENESS_TICKS = 600
#: :meth:`LabRunner.step`: the longest a step runs past its budget to finish the current generation's hold job (s)
HOLD_WAIT_CAP_S = 30.0


class LabRunner:
    """The labs behind one decision core (module docstring). ``belief_fn(state, me, tick)`` -> his belief (an
    ``opponent.belief.Belief``) when ``on_state`` gets none; ``loadout``: our towers; ``p_floor``: P1's floor (the
    DefenceLab's ``passes_p1``); ``offence_kw`` / ``defence_kw``: extra OffenceLab / DefenceLab arguments (e.g.
    ``latency_draws``, ``max_rows``, ``horizons``); ``calibration``: both labs' (default the packaged table)."""

    def __init__(self, gd: Any, *, executor: Any = None, workers: int | str | None = None,
                 belief_fn: Callable[..., Any] | None = None, loadout: Sequence[str] = (), p_floor: float = 0.02,
                 calibration: Any = None, offence_kw: Mapping[str, Any] | None = None,
                 defence_kw: Mapping[str, Any] | None = None, scheduler_kw: Mapping[str, Any] | None = None,
                 economy: bool = True, incremental: bool = False, rebase_ticks: int = REBASE_TICKS,
                 min_rebase_ticks: int = MIN_REBASE_TICKS, reserve_core_workers: int | None = None,
                 max_staleness_ticks: int = MAX_STALENESS_TICKS, hold_wait_cap_s: float = HOLD_WAIT_CAP_S,
                 rebase_on_send_min_ticks: int = REBASE_ON_SEND_MIN_TICKS) -> None:
        from bloonsim.lab.defence import DefenceLab
        from bloonsim.lab.offence import OffenceLab
        from bloonsim.lab.scheduler import LabScheduler
        from bloonsim.lab.store import TableStore

        self.gd = gd
        self._own_pool = None
        if executor is None:
            if workers:
                from bloonsim.fork.pool import ForkPool

                executor = self._own_pool = ForkPool(gd, workers, reserve_core_workers=reserve_core_workers)
            else:
                from bloonsim.fork.pool import InProcessExecutor

                executor = InProcessExecutor(strict=False)
        if calibration is None:
            from bloonsim.search.calibration import Calibration

            calibration = Calibration.load()
        self.executor = executor
        self.loadout = tuple(str(t) for t in loadout)
        self.p_floor = float(p_floor)
        self.belief_fn = belief_fn
        self.economy = bool(economy)
        self.store = TableStore()
        self.scheduler = LabScheduler(executor, self.store, **dict(scheduler_kw or {}))
        self._belief: Any = None
        self.offence = OffenceLab(gd, self.store, self.scheduler, belief_fn=self._offence_belief,
                                  calibration=calibration, **dict(offence_kw or {}))
        self.defence = DefenceLab(gd, self.store, self.scheduler, belief_fn=lambda: self._belief,
                                  calibration=calibration, p_floor=self.p_floor, **dict(defence_kw or {}))
        self.economy_moves: list[Any] = []
        self.economy_notes: list[str] = []
        self.timings: dict[str, float] = {}
        self.last: dict[str, Any] = {}
        self.tick: int | None = None
        self.me: int | None = None
        self.state: Any = None
        self._warmed = False
        self.incremental = bool(incremental)
        self.rebase_ticks = max(1, int(rebase_ticks))
        self.min_rebase_ticks = max(0, int(min_rebase_ticks))
        #: a new send of his against us re-bases the DefenceLab this many ticks after its last base at the earliest
        #: (:data:`REBASE_ON_SEND_MIN_TICKS`)
        self.rebase_on_send_min_ticks = max(0, int(rebase_on_send_min_ticks))
        #: his sends against us at the DefenceLab's last base (``_his_sends``)
        self._sends_base: tuple[int | None, frozenset] | None = None
        #: (type, x, y) placements the game refused this match (the player's ``_bad_spots``): the answers and the
        #: farm spot skip them
        self.bad_spots: tuple = ()
        #: (first tick, bloonset) of his waves seen on our track (the player's ``_his_sends``): the DefenceLab replays
        #: the last ``his_stream_window_ticks`` of them in its forks (``DefenceLab.refresh(his_sends=)``)
        self.his_sends: tuple = ()
        #: incremental mode: per lab (major signature, minor signature, base tick) of its last re-base
        self._bases: dict[str, tuple[Any, Any, int]] = {}
        self._forced: set[str] = set()
        #: M8 round 5 item 3: the player follows a line that still matches the live position (no trigger): the
        #: DefenceLab is re-based only when forced or when a board or our lives step changes, never for the round
        #: alone, its age or a minor input (his cash, the affordable moves), so the reader reads the root to its end
        self.follow_quiet = False
        self.rebases = {"offence": 0, "defence": 0}
        self.states = 0
        #: incremental mode: lab -> the re-base ``on_state`` queued (applied by the lab thread / :meth:`step`)
        self._pending: dict[str, tuple] = {}
        self._applying: set[str] = set()
        self._pending_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.period_s = 0.01
        self.errors = 0
        self.last_error = ""
        #: incremental mode: a generation older than this (ticks) may be replaced before its hold row lands, and
        #: only while our lives fall
        self.max_staleness_ticks = int(max_staleness_ticks)
        #: :meth:`step`: the longest it runs past its budget to finish the current generation's hold job (s)
        self.hold_wait_cap_s = float(hold_wait_cap_s)
        #: the acted tick :meth:`invalidate` last forced a re-base for (once per action)
        self._invalidated_for: int | None = None
        #: our lives fall (the player's window; ``on_state(lives_falling=)``)
        self.lives_falling = False
        #: DefenceLab generations replaced before their hold row landed: outside / under the falling-lives exception
        self.abandoned = 0
        self.abandoned_falling = 0
        #: defence re-bases put off because the current generation's hold row had not landed
        self.deferred = 0
        #: :meth:`step`: seconds a step ran past its budget to finish a hold job, taken from the next steps' budget
        self.step_debt_s = 0.0
        #: B2: a new state (one decision) whose DefenceLab promotion (``DefenceLab.on_decision``) is still to run;
        #: :meth:`apply_pending` runs it once, after the re-bases, with that state's cash
        self._decision_cash: float | None = None

    def _offence_belief(self, state: Any, me: int, tick: int) -> Any:
        if self._belief is None:
            from bloonsim.opponent.belief import Belief
            from bloonsim.opponent.types import load_types

            self._belief = Belief(tuple(load_types()))
        return self._belief

    def warm(self, state: Any) -> None:
        """Warm the own pool's workers on ``state`` once (a cold pool is slower, not wrong)."""
        if self._own_pool is not None and not self._warmed:
            try:
                self._own_pool.warm(state)
            except Exception:  # noqa: BLE001 - a cold pool is slower, not wrong
                pass
            self._warmed = True

    # ---- one state ----
    def on_state(self, state: Any, me: int, tick: int, belief: Any = None, *,
                 lives_falling: bool | None = None) -> Any:
        """Publish the ECO pair, enumerate the economy moves, refresh both labs on ``state`` (incremental mode: queue
        the re-base of the labs whose inputs changed, module docstring); returns the latest ``TableSet`` (the labs'
        rows land as the scheduler runs). ``lives_falling``: our lives fell recently (the player's window; None:
        as last given)."""
        from bloonsim.economy.eco_table import eco_rows

        me, tick = int(me), int(tick)
        t0 = time.perf_counter()
        if lives_falling is not None:
            self.lives_falling = bool(lives_falling)
        if belief is None and self.belief_fn is not None:
            belief = self.belief_fn(state, me, tick)
        self._belief = belief
        self.tick, self.me, self.state = tick, me, state
        self.warm(state)
        if hasattr(self.scheduler, "set_tick"):
            self.scheduler.set_tick(tick)
        eco = tuple(eco_rows(state, self.gd, me=me))
        t_eco = time.perf_counter()
        rnd = int(state.round.current or state.sides[me].round.round or 1)
        notes: list[str] = []
        moves: list[Any] = []
        if self.economy:
            from bloonsim.economy.moves import enumerate_economy_moves

            try:
                moves = enumerate_economy_moves(state, me, self.gd, eco[0], loadout=self.loadout, round=rnd,
                                                notes=notes, bad_spots=self.bad_spots)
            except Exception as e:  # noqa: BLE001 - no economy moves this state (noted)
                notes.append(f"economy moves: {type(e).__name__}: {e}")
        self.economy_moves, self.economy_notes = moves, notes
        t_moves = time.perf_counter()
        self.states += 1

        def mut(d: Any) -> None:
            d.eco = eco
            d.meta["economy"] = {"tick": tick, "moves": [m.key for m in moves], "notes": notes[:10]}

        self.store.publish(mut, tick=tick)
        cash = float(state.players[me].cash)
        with self._pending_lock:
            self._decision_cash = cash
        affordable = [m for m in moves if m.net_cash <= cash + 1e-6]
        if self.incremental:
            why_off = self._due("offence", *self._offence_sigs(state, me, rnd, eco, belief), tick)
            dsig = self._defence_sigs(state, me, rnd, eco, affordable)
            if self._defence_waits(tick):
                # the current generation's hold row has not landed: it runs to its end before any re-base replaces
                # the generation (a re-base on every decision after each action of ours, each discarding the
                # unfinished hold, left no hold row at all, park 2026-11-12 t19018); a forced re-base stays queued
                why_def = ""
                if self._due("defence", *dsig, tick, minor_waits=True, peek=True):
                    self.deferred += 1
            else:
                why_def = self._due("defence", *dsig, tick, minor_waits=not self._defence_done())
                if not why_def and self._new_send(state, me, tick):
                    why_def = "send"
                    self._bases["defence"] = (dsig[0], dsig[1], int(tick))
            if why_def:
                self._sends_base = self._his_sends(state, me)
            with self._pending_lock:
                if why_off:
                    self._pending["offence"] = (why_off, state, me, tick, eco, rnd)
                if why_def:
                    self._pending["defence"] = (why_def, state, me, tick, eco, tuple(affordable), self.bad_spots,
                                                tuple(self.his_sends))
            t_end = time.perf_counter()
            self.timings = dict(self.timings, eco_s=round(t_eco - t0, 4), moves_s=round(t_moves - t_eco, 4),
                                on_state_s=round(t_end - t0, 4), queued_rebase=[x for x in (
                                    why_off and f"offence:{why_off}", why_def and f"defence:{why_def}") if x])
            self.last = dict(self.last, economy=len(moves))
            if why_off or why_def:
                self._t_state = t0
            return self.store.latest()
        off = self.offence.refresh(state, me, tick, eco, round=rnd)
        self.rebases["offence"] += 1
        t_off = time.perf_counter()
        dfn = self.defence.refresh(state, me, tick, eco, loadout=self.loadout,
                                   extra_answers=[m.as_answer() for m in affordable], bad_spots=self.bad_spots,
                                   his_sends=tuple(self.his_sends))
        self.rebases["defence"] += 1
        t_def = time.perf_counter()
        self.timings = {"eco_s": round(t_eco - t0, 4), "moves_s": round(t_moves - t_eco, 4),
                        "offence_submit_s": round(t_off - t_moves, 4), "defence_submit_s": round(t_def - t_off, 4),
                        "on_state_s": round(t_def - t0, 4)}
        self.last = {"offence": off, "defence": {k: v for k, v in dfn.items() if k != "horizons"},
                     "economy": len(moves)}
        self._t_state = t0
        return self.store.latest()

    def pending(self) -> tuple[str, ...]:
        """The labs with a re-base queued by ``on_state`` and not yet applied (incremental mode)."""
        with self._pending_lock:
            return tuple(sorted(set(self._pending) | self._applying))

    def apply_pending(self) -> dict[str, Any]:
        """Apply the queued re-bases (incremental mode; the lab thread or :meth:`step` calls it, never the
        decision): ``OffenceLab.refresh`` / ``DefenceLab.refresh`` on the newest state each was queued with. Returns
        what was applied with each lab's refresh summary (also in :attr:`last`)."""
        with self._pending_lock:
            todo, self._pending = self._pending, {}
            self._applying = set(todo)
            dcash, self._decision_cash = self._decision_cash, None
        try:
            return self._apply(todo)
        finally:
            with self._pending_lock:
                self._applying = set()
            if dcash is not None:
                on_dec = getattr(self.defence, "on_decision", None)
                if callable(on_dec):
                    try:
                        on_dec(dcash)  # B2: this decision's answer rows ahead of the offence lab
                    except Exception as e:  # noqa: BLE001 - a promotion failure never stops the labs
                        self.errors += 1
                        self.last_error = f"defence.on_decision: {type(e).__name__}: {e}"

    def _apply(self, todo: Mapping[str, tuple]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        t0 = time.perf_counter()
        if "offence" in todo:
            why, state, me, tick, eco, rnd = todo["offence"]
            off = dict(self.offence.refresh(state, me, tick, eco, round=rnd), rebased=why)
            self.rebases["offence"] += 1
            out["offence"] = off
            self.last = dict(self.last, offence=off)
        t_off = time.perf_counter()
        if "defence" in todo:
            why, state, me, tick, eco, affordable, bad, his_sends = todo["defence"]
            if self._defence_hold_open()[0]:  # this re-base replaces a generation whose hold row never landed
                if self.lives_falling:
                    self.abandoned_falling += 1
                else:
                    self.abandoned += 1
            dfn = self.defence.refresh(state, me, tick, eco, loadout=self.loadout,
                                       extra_answers=[m.as_answer() for m in affordable], bad_spots=bad,
                                       his_sends=his_sends)
            self.rebases["defence"] += 1
            out["defence"] = {k: v for k, v in dict(dfn, rebased=why).items() if k != "horizons"}
            self.last = dict(self.last, defence=out["defence"])
        if todo:  # a new dict (the decision thread copies it while this one runs)
            self.timings = dict(self.timings, offence_rebase_s=round(t_off - t0, 4),
                                defence_rebase_s=round(time.perf_counter() - t_off, 4))
        return out

    # ---- incremental mode: when a lab is re-based ----
    def _due(self, lab: str, major: Any, minor: Any, tick: int, *, minor_waits: bool = False,
             peek: bool = False) -> str:
        """Why ``lab`` is re-based on this state ("" = it is not): ``forced`` (:meth:`invalidate`), ``first``,
        ``major`` (its major signature
        changed), ``minor`` (the minor one changed, ``min_rebase_ticks`` after the last base, unless
        ``minor_waits``), ``age`` (``rebase_ticks`` since the last base). Records the new base (``peek``: only
        says why, records nothing and keeps a forced re-base queued)."""
        prev = self._bases.get(lab)
        why = ""
        if lab in self._forced:
            if not peek:
                self._forced.discard(lab)
            why = "forced"
        elif prev is None:
            why = "first"
        elif lab == "defence" and self.follow_quiet:
            # M8 round 5 item 3: following quietly: the boards and our lives step (the major signature less the
            # round) re-base; the round alone, the age and the minor inputs do not
            if tuple(major)[1:] != tuple(prev[0])[1:]:
                why = "major"
            if why and not peek:
                self._bases[lab] = (major, minor, int(tick))
            return why
        elif major != prev[0]:
            why = "major"
        elif int(tick) - int(prev[2]) >= self.rebase_ticks:
            why = "age"
        elif minor != prev[1] and not minor_waits and int(tick) - int(prev[2]) >= self.min_rebase_ticks:
            why = "minor"
        if why and not peek:
            self._bases[lab] = (major, minor, int(tick))
        return why

    def invalidate(self, labs: Sequence[str] = ("offence", "defence"), *, acted: int | None = None) -> bool:
        """Re-base ``labs`` on the next state whatever changed (``forced``): the table player calls it after it
        acted, so the next decision reads rows that know the action (its own cash and board). ``acted``: the tick of
        the action this re-base is for; a re-base already requested for that tick is not requested again (it is
        pending, or it ran and its generation's hold row is on its way: the DefenceLab is not re-based while a hold
        row is open, :meth:`on_state`). True when a re-base was requested."""
        if acted is not None:
            if self._invalidated_for == int(acted):
                return False
            self._invalidated_for = int(acted)
        self._forced |= set(labs)
        return True

    def _defence_hold_open(self) -> tuple[bool, int | None]:
        """(the current DefenceLab generation's hold row has not landed and its job is queued or running, the
        generation's base tick)."""
        d = self.defence
        lock = getattr(d, "_lock", None)
        g = getattr(d, "_g", None)
        if lock is not None:
            with lock:
                g = d._g
        if g is None or getattr(g, "hold", None) is not None:
            return False, None if g is None else int(g.tick)
        has = getattr(self.scheduler, "has_job", None)
        if callable(has) and not has("answer", "hold"):
            return False, int(g.tick)  # its job is gone (a failed fork): nothing to wait for
        return True, int(g.tick)

    def _defence_waits(self, tick: int) -> bool:
        """No DefenceLab re-base on this state: the current generation's hold row has not landed, unless our lives
        fall and the generation is older than ``max_staleness_ticks``."""
        open_, gt = self._defence_hold_open()
        if not open_:
            return False
        return not (self.lives_falling and gt is not None and int(tick) - int(gt) > self.max_staleness_ticks)

    @staticmethod
    def _support(belief: Any) -> tuple:
        try:
            return tuple(sorted(str(n) for n, _w in belief.support()))
        except Exception:  # noqa: BLE001 - no belief / a stand-in
            return ()

    def _offence_sigs(self, state: Any, me: int, rnd: int, eco: Any, belief: Any) -> tuple[tuple, tuple]:
        from bloonsim.lab.answers import board_signature

        him = 1 - int(me)
        hp = state.players[him]
        major = (int(rnd), board_signature(state, him), int(hp.lives) // LIVES_STEP, self._support(belief))
        minor = (int(math.floor(float(hp.cash) / 50.0)), int(math.floor(float(state.players[me].cash) / 100.0)),
                 int(hp.lives))
        return major, minor

    def _defence_sigs(self, state: Any, me: int, rnd: int, eco: Any, affordable: Sequence[Any]) -> tuple[tuple, tuple]:
        from bloonsim.lab.answers import board_signature

        him = 1 - int(me)
        lives = int(state.players[me].lives)
        major = (int(rnd), board_signature(state, int(me)), lives // LIVES_STEP, board_signature(state, him))
        minor = (int(math.floor(float(state.players[him].cash) / 250.0)), tuple(sorted(m.key for m in affordable)),
                 lives)
        return major, minor

    @staticmethod
    def _his_sends(state: Any, me: int) -> tuple[int | None, frozenset]:
        """His sends against us (``decision_core.his_sends.his_sends``, the one reading the core's farm-sale gate
        uses too): (his purchase counter, None when the state keeps none; the waves in flight toward our field and in
        our send queue, as (in flight, id) keys)."""
        from bloonsim.decision_core.his_sends import his_sends

        s = his_sends(state, me)
        return s.counter, s.keys

    def _new_send(self, state: Any, me: int, tick: int) -> bool:
        """A send of his against us is new since the DefenceLab's last base (his purchase counter grew; without one,
        a wave in flight / in our queue that was not there, a wave that went from flight to the queue excepted) and
        ``rebase_on_send_min_ticks`` passed since that base."""
        base, prev = self._bases.get("defence"), self._sends_base
        if base is None or prev is None or int(tick) - int(base[2]) < self.rebase_on_send_min_ticks:
            return False
        n, keys = self._his_sends(state, me)
        if n is not None and prev[0] is not None:
            return n > prev[0]
        flying = sum(1 for k in prev[1] if k[0] == 1)
        new_q = [k for k in keys - prev[1] if k[0] == 0]
        new_f = [k for k in keys - prev[1] if k[0] == 1]
        return bool(new_f) or len(new_q) > flying

    def _defence_done(self) -> bool:
        try:
            return bool(self.defence.stats().get("done"))
        except Exception:  # noqa: BLE001
            return True

    # ---- stepping ----
    def start(self, period_s: float | None = None) -> None:
        """The labs' background thread (the live loop): every ``period_s`` it applies the queued re-bases
        (:meth:`apply_pending`) and steps the scheduler (``run_once``) on the pool's lab lane; an exception in a step
        is counted (:attr:`errors`) and the thread goes on."""
        if period_s is not None:
            self.period_s = float(period_s)
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="lab-runner", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        # in process one job per step (its forks run in the collect): a whole queue in one step would starve the
        # hold row behind every queued rush row
        pooled = bool(getattr(self.scheduler.executor, "workers", 0))
        while not self._stop.is_set():
            try:
                self.apply_pending()
                self.scheduler.run_once(None if pooled else 1)
            except Exception as ex:  # noqa: BLE001 - never leave the game: log and go on
                self.errors += 1
                self.last_error = f"{type(ex).__name__}: {ex}"[:300]
            self._stop.wait(max(0.0, self.period_s))

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> bool:
        """Stop the labs' thread (the step in progress finishes). True when it has ended."""
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout)
            if t.is_alive():
                return False
        self._thread = None
        return True

    def step(self, budget_s: float, *, sleep_s: float = 0.002) -> dict[str, Any]:
        """Apply the queued re-bases, then step the scheduler for the rest of ``budget_s`` seconds or until it is
        idle (the headless table player: the match waits while the labs run). In process one job per step, so a
        budget is not overrun by a whole queue (one job can still overrun it: its forks run in the collect).

        The current DefenceLab generation's hold job is finished inside the step that finds it open, past the
        budget if need be (at most ``hold_wait_cap_s``): a budget smaller than the re-base plus the hold job
        never finished a hold row (park 2026-11-12, in process at 1 s). The time past the budget is a debt taken
        from the next steps' budgets (``step_debt_s``), so the labs' time over the game is unchanged.
        Returns (``steps``, ``wall_s``, ``idle``, ``rows``: rows written, ``rebased``: the labs re-based,
        ``hold_wait_s``: the time past the budget spent on the hold, ``debt_s``: the debt left)."""
        t0 = time.perf_counter()
        rebased = sorted(self.apply_pending())
        sch = self.scheduler
        pooled = bool(getattr(sch.executor, "workers", 0))
        eff = float(budget_s) - float(self.step_debt_s)
        steps = rows = 0
        idle = False
        t_over: float | None = None  # when the budget ran out with the hold job still open
        while True:
            out = sch.run_once(None if pooled else 1)
            steps += 1
            rows += int(out.get("written", 0))
            st = sch.stats()
            if st["queued"] == 0 and st["running"] == 0:
                idle = True
                break
            el = time.perf_counter() - t0
            if el >= eff:
                if self._defence_hold_open()[0] and el < max(0.0, eff) + self.hold_wait_cap_s:
                    if t_over is None:
                        t_over = max(0.0, el)
                else:
                    break
            if pooled:
                time.sleep(float(sleep_s))
        wall = time.perf_counter() - t0
        hold_wait = 0.0 if t_over is None else max(0.0, wall - t_over)
        self.step_debt_s = max(0.0, -eff) + hold_wait
        self.timings["step_s"] = round(wall, 4)
        return {"steps": steps, "wall_s": round(wall, 4), "idle": idle, "rows": rows, "rebased": rebased,
                "hold_wait_s": round(hold_wait, 4), "debt_s": round(self.step_debt_s, 4)}

    def run_until_idle(self, *, timeout_s: float = 600.0, sleep_s: float = 0.002) -> dict[str, Any]:
        """Step the scheduler until nothing is queued or running (offline; the DefenceLab submits its answers when
        its hold lands, so the loop runs until both labs are done). Returns :meth:`stats`."""
        t0 = time.perf_counter()
        sch = self.scheduler
        pooled = bool(getattr(sch.executor, "workers", 0))
        while time.perf_counter() - t0 < float(timeout_s):
            sch.run_once()
            st = sch.stats()
            if st["queued"] == 0 and st["running"] == 0:
                break
            if pooled:
                time.sleep(float(sleep_s))
        self.timings["idle_s"] = round(time.perf_counter() - t0, 4)
        if getattr(self, "_t_state", None) is not None:
            self.timings["refresh_wall_s"] = round(time.perf_counter() - self._t_state, 4)
        return self.stats()

    def latest(self) -> Any:
        return self.store.latest()

    def context(self, *, seq: int = 0, cash: float | None = None) -> CoreContext:
        """The ``CoreContext`` of the last state (its economy moves)."""
        return CoreContext(gd=self.gd, economy_moves=tuple(self.economy_moves), cash=cash, seq=int(seq))

    def stats(self) -> dict[str, Any]:
        snap = self.store.latest()
        return {"scheduler": self.scheduler.stats(), "defence": self.defence.stats(),
                "offence": {"refreshes": self.offence.refreshes, "specs": len(self.offence.keys)},
                "rows": {t: len(snap.rows(t)) for t in ("rush", "threat", "answer")},
                "economy_moves": len(self.economy_moves), "timings": dict(self.timings),
                **({"rebases": dict(self.rebases), "states": int(self.states), "pending": list(self.pending()),
                    "thread_errors": int(self.errors), "thread_last_error": self.last_error,
                    # round 10: fork workers lost to a crash (each replaced; the fork's base and job on disk)
                    "workers_lost": [{k: v for k, v in x.items() if k in ("why", "file", "lane")}
                                     for x in list(getattr(self.executor, "lost", ()) or ())[-4:]],
                    "abandoned_generations": int(self.abandoned), "abandoned_falling": int(self.abandoned_falling),
                    "defence_rebase_deferred": int(self.deferred), "step_debt_s": round(self.step_debt_s, 4)}
                   if self.incremental else {}),
                "store": {"version": int(snap.version), "publishes": int(self.store.publishes)}}

    def close(self) -> None:
        try:
            self.stop()
            self.scheduler.close()
        finally:
            if self._own_pool is not None:
                self._own_pool.close()
                self._own_pool = None

    def __enter__(self) -> "LabRunner":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


__all__ = ["LabRunner"]

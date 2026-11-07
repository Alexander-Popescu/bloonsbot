"""The lab runner (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.1 / §2.5, T7): one object that owns the table
store, the lab scheduler, both labs and the economy enumeration, so a caller (the replay tool now, the live loop in
T9) hands it each state and reads the tables back.

``on_state(state, me, tick, belief)``: publishes the ECO pair (``economy.eco_table.eco_rows``), enumerates our
economy moves (``economy.moves.enumerate_economy_moves``; kept as :attr:`LabRunner.economy_moves`), refreshes the
OffenceLab (the RUSH table) and the DefenceLab (THREAT and ANSWER; the economy moves our cash affords are appended to
its answers, ``DefenceLab.refresh(extra_answers=)``, so each is forked against the threats and its P1 is exact) and
returns the
latest ``TableSet``. The labs' forks run when the scheduler steps: :meth:`run_until_idle` (offline; the live loop
starts the scheduler's thread instead, ``scheduler.start()``). :meth:`context` is the ``CoreContext`` a core decides
with. :meth:`stats` gives the scheduler's counters, both labs' refresh summaries and the timings.

Executors: ``executor`` (an ``InProcessExecutor`` by default; ``workers=N`` opens a ``fork.pool.ForkPool`` of N
workers that :meth:`close` closes).
"""

from __future__ import annotations

import time
from typing import Any, Callable, Mapping, Sequence

from bloonsim.decision_core.interface import CoreContext


class LabRunner:
    """The labs behind one decision core (module docstring). ``belief_fn(state, me, tick)`` -> his belief (an
    ``opponent.belief.Belief``) when ``on_state`` gets none; ``loadout``: our towers; ``p_floor``: P1's floor (the
    DefenceLab's ``passes_p1``); ``offence_kw`` / ``defence_kw``: extra OffenceLab / DefenceLab arguments (e.g.
    ``latency_draws``, ``max_rows``, ``horizons``); ``calibration``: both labs' (default the packaged table)."""

    def __init__(self, gd: Any, *, executor: Any = None, workers: int | str | None = None,
                 belief_fn: Callable[..., Any] | None = None, loadout: Sequence[str] = (), p_floor: float = 0.02,
                 calibration: Any = None, offence_kw: Mapping[str, Any] | None = None,
                 defence_kw: Mapping[str, Any] | None = None, scheduler_kw: Mapping[str, Any] | None = None,
                 economy: bool = True) -> None:
        from bloonsim.lab.defence import DefenceLab
        from bloonsim.lab.offence import OffenceLab
        from bloonsim.lab.scheduler import LabScheduler
        from bloonsim.lab.store import TableStore

        self.gd = gd
        self._own_pool = None
        if executor is None:
            if workers:
                from bloonsim.fork.pool import ForkPool

                executor = self._own_pool = ForkPool(gd, workers)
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

    def _offence_belief(self, state: Any, me: int, tick: int) -> Any:
        if self._belief is None:
            from bloonsim.opponent.belief import Belief
            from bloonsim.opponent.types import load_types

            self._belief = Belief(tuple(load_types()))
        return self._belief

    # ---- one state ----
    def on_state(self, state: Any, me: int, tick: int, belief: Any = None) -> Any:
        """Publish the ECO pair, enumerate the economy moves, refresh both labs on ``state``; returns the latest
        ``TableSet`` (the labs' rows land as the scheduler runs)."""
        from bloonsim.economy.eco_table import eco_rows

        me, tick = int(me), int(tick)
        t0 = time.perf_counter()
        if belief is None and self.belief_fn is not None:
            belief = self.belief_fn(state, me, tick)
        self._belief = belief
        self.tick, self.me, self.state = tick, me, state
        if self._own_pool is not None and not self._warmed:
            try:
                self._own_pool.warm(state)
            except Exception:  # noqa: BLE001 - a cold pool is slower, not wrong
                pass
            self._warmed = True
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
                                                notes=notes)
            except Exception as e:  # noqa: BLE001 - no economy moves this state (noted)
                notes.append(f"economy moves: {type(e).__name__}: {e}")
        self.economy_moves, self.economy_notes = moves, notes
        t_moves = time.perf_counter()

        def mut(d: Any) -> None:
            d.eco = eco
            d.meta["economy"] = {"tick": tick, "moves": [m.key for m in moves], "notes": notes[:10]}

        self.store.publish(mut, tick=tick)
        off = self.offence.refresh(state, me, tick, eco, round=rnd)
        t_off = time.perf_counter()
        cash = float(state.players[me].cash)
        dfn = self.defence.refresh(state, me, tick, eco, loadout=self.loadout,
                                   extra_answers=[m.as_answer() for m in moves if m.net_cash <= cash + 1e-6])
        t_def = time.perf_counter()
        self.timings = {"eco_s": round(t_eco - t0, 4), "moves_s": round(t_moves - t_eco, 4),
                        "offence_submit_s": round(t_off - t_moves, 4), "defence_submit_s": round(t_def - t_off, 4),
                        "on_state_s": round(t_def - t0, 4)}
        self.last = {"offence": off, "defence": {k: v for k, v in dfn.items() if k != "horizons"},
                     "economy": len(moves)}
        self._t_state = t0
        return self.store.latest()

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
                "store": {"version": int(snap.version), "publishes": int(self.store.publishes)}}

    def close(self) -> None:
        try:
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

"""Running fork rollouts: inline, or on a persistent fork-start worker pool.

A :class:`Rollout` is an ``analysis._core.ForkJob`` plus the decision layer's extra fork edits (cash for the
defender to buy a candidate defence, a lives multiplier for the kill margin). Results are pure functions of
``(state, rollout)``, so the inline and the pool executor return identical results; only the wall time differs.

* :class:`InlineExecutor`: runs in the calling process (tournaments run many matches in parallel instead).
* :class:`PoolExecutor`: a persistent ``ProcessPoolExecutor`` (fork start method: workers inherit ``GameData``
  copy-on-write; created once, reused for every think). Each batch pickles the state once; workers keep the last
  state by key so a batch unpickles it once per worker.
"""

from __future__ import annotations

import math
import pickle
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.analysis._core import ForkJob, ForkResult, prepare_fork, run_fork

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class Rollout:
    job: ForkJob
    #: extra cash per player, applied to the fork (e.g. the defender's candidate purchase)
    cash: tuple[tuple[int, float], ...] = ()
    #: lives multiplier per player (kill margin: the defender has (1 + margin) x lives)
    lives_scale: tuple[tuple[int, float], ...] = ()
    #: fields whose towers are removed in the fork (the field not under test: 2-3x faster forks; its natural
    #: bloons then leak instead of being popped, which can delay the next round start by a few seconds)
    strip: tuple[int, ...] = ()
    tag: str = ""


def run_rollout(state: "MatchState", gd: "GameData", r: Rollout) -> ForkResult:
    job = r.job
    a, d = job.attacker, job.defender
    keep = []
    if job.keep_attacker_alive:
        keep.append(a)
    if job.keep_defender_alive:
        keep.append(d)
    bonus: dict[int, float] = {}
    if job.sends and job.attacker_cash_bonus:
        bonus[a] = float(job.attacker_cash_bonus)
    for p, c in r.cash:
        bonus[p] = bonus.get(p, 0.0) + float(c)
    ms = prepare_fork(state, keep_alive=keep, cash_bonus=bonus)
    for p, s in r.lives_scale:
        pl = ms.players[p]
        if not pl.game_over:
            pl.lives = max(1, int(math.ceil(pl.lives * float(s))))
    if r.strip:
        from bloonsim.engine import towers as etowers
        from bloonsim.engine.phases import StepContext

        ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
        for p in r.strip:
            side = ms.sides[p]
            for tid in [t.id for t in side.towers.values() if t.kind == "tower"]:
                if tid in side.towers:
                    etowers.remove_tower(side, ctx, tid)
    return run_fork(ms, gd, job, prepared=True)


@dataclass(slots=True)
class BatchInfo:
    jobs: int = 0
    ticks: int = 0
    max_ticks: int = 0
    cpu_s: float = 0.0
    wall_s: float = 0.0


@dataclass(slots=True)
class ExecStats:
    batches: int = 0
    jobs: int = 0
    ticks: int = 0
    cpu_s: float = 0.0
    wall_s: float = 0.0
    history: list[BatchInfo] = field(default_factory=list)

    def add(self, b: BatchInfo) -> None:
        self.batches += 1
        self.jobs += b.jobs
        self.ticks += b.ticks
        self.cpu_s += b.cpu_s
        self.wall_s += b.wall_s
        if len(self.history) < 4096:
            self.history.append(b)


class InlineExecutor:
    """Runs rollouts sequentially in this process."""

    workers = 1

    def __init__(self) -> None:
        self.stats = ExecStats()

    def run(self, state: "MatchState", gd: "GameData", rollouts: Sequence[Rollout]) -> list[ForkResult]:
        t0 = time.perf_counter()
        out = [run_rollout(state, gd, r) for r in rollouts]
        b = _info(out, time.perf_counter() - t0)
        self.stats.add(b)
        return out

    def close(self) -> None:
        pass


def _info(results: Sequence[ForkResult], wall: float) -> BatchInfo:
    ticks = [r.ticks_run for r in results]
    return BatchInfo(jobs=len(results), ticks=sum(ticks), max_ticks=max(ticks, default=0),
                     cpu_s=sum(r.wall_s for r in results), wall_s=wall)


# ------------------------------------------------------------------------------------------------------------------
# persistent pool
# ------------------------------------------------------------------------------------------------------------------

_W: dict[str, Any] = {}


def _worker_init() -> None:
    _W.setdefault("key", None)


def _worker_run(item: tuple[int, bytes | None, Rollout]) -> ForkResult:
    key, blob, r = item
    if _W.get("key") != key:
        if blob is None:
            raise RuntimeError("worker has no state for this batch")
        _W["state"] = pickle.loads(blob)
        _W["key"] = key
    return run_rollout(_W["state"], _W["gd"], r)


class PoolExecutor:
    """A persistent fork-start process pool. Create it after ``GameData`` is loaded (workers inherit it)."""

    def __init__(self, gd: "GameData", workers: int | None = None) -> None:
        import multiprocessing as mp
        import os
        from concurrent.futures import ProcessPoolExecutor

        self.workers = max(1, workers or (os.cpu_count() or 2) - 1)
        _W["gd"] = gd
        self._ex = ProcessPoolExecutor(max_workers=self.workers, mp_context=mp.get_context("fork"),
                                       initializer=_worker_init)
        self._key = 0
        self.stats = ExecStats()
        # warm up: fork every worker now, not on the first think
        list(self._ex.map(_noop, range(self.workers)))

    def run(self, state: "MatchState", gd: "GameData", rollouts: Sequence[Rollout]) -> list[ForkResult]:
        t0 = time.perf_counter()
        self._key += 1
        blob = pickle.dumps(state, pickle.HIGHEST_PROTOCOL)
        items = [(self._key, blob, r) for r in rollouts]
        out = list(self._ex.map(_worker_run, items))
        b = _info(out, time.perf_counter() - t0)
        self.stats.add(b)
        return out

    def close(self) -> None:
        self._ex.shutdown(wait=True, cancel_futures=True)


def _noop(_: int) -> int:
    return 0

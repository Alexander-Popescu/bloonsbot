"""Shared machinery of the analysis layer: forks, the driver loop, the fork pool and the memo cache.

Design (decided before this package was written; see ``bloonsim/analysis/__init__.py``):

* **Whole-state fork.** Round-start timing depends on both fields (host and guest completion), so a fork always
  clones the complete ``MatchState`` (``snapshot.clone_state``), never one field.
* **Attacker kept alive.** In a fork the sending player's lives are raised to :data:`KEEP_ALIVE_LIVES`, so a leak
  on *their* field cannot end the match before ours is decided. This has no effect on the defending field.
* **Real sends.** A rush enters as ``SendBloons`` actions of the attacker, through the engine's 5-slot queue and
  the network delay. The attacker gets :data:`CASH_BONUS` extra cash in the fork; affordability is the send
  catalogue's job (``analysis.sends``), not the fork's.
* **Own driver loop.** :func:`run_fork` steps the match itself, so it can stop as soon as the result is decided,
  respect a horizon, and resubmit sends whenever the queue frees a slot.

Nothing here mutates the caller's state: every run works on a clone.
"""

from __future__ import annotations

import dataclasses
import os
import pickle
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Hashable, Iterable, Sequence

from bloonsim.constants import DT, SEND_QUEUE_SIZE
from bloonsim.match.match import KEEP_ALIVE_LIVES  # noqa: F401  (lives of a kept-alive player in a fork)

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.match import Match
    from bloonsim.match.state import MatchState

#: Extra cash given to the attacker in a fork (the catalogue decides affordability).
CASH_BONUS = 1.0e9

TOWER_BOOST = "TowerPower_Boost"
BLOON_BOOST = "BloonPower_Boost"


# ------------------------------------------------------------------------------------------------------------------
# small helpers
# ------------------------------------------------------------------------------------------------------------------

def get_gd(gd: "GameData | None" = None) -> "GameData":
    if gd is not None:
        return gd
    from bloonsim.data.gamedata import load_game_data

    return load_game_data()


def as_state(state: "MatchState | Match") -> "MatchState":
    """Accept a ``Match`` or a ``MatchState``."""
    from bloonsim.match.state import MatchState

    if isinstance(state, MatchState):
        return state
    inner = getattr(state, "state", None)
    if isinstance(inner, MatchState):
        return inner
    raise TypeError(f"expected a MatchState or Match, got {type(state).__qualname__}")


def secs_to_ticks(seconds: float) -> int:
    """Whole ticks covering ``seconds`` (rounded to the nearest tick)."""
    return max(0, int(round(float(seconds) / float(DT))))


def ticks_to_secs(ticks: int) -> float:
    return float(ticks) * float(DT)


# ------------------------------------------------------------------------------------------------------------------
# memo cache (keyed by state digest)
# ------------------------------------------------------------------------------------------------------------------

class LRU:
    """A small LRU dict (process-local)."""

    def __init__(self, size: int = 4096) -> None:
        self.size = size
        self._d: OrderedDict[Hashable, Any] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def get(self, key: Hashable) -> Any:
        v = self._d.get(key)
        if v is None:
            self.misses += 1
            return None
        self._d.move_to_end(key)
        self.hits += 1
        return v

    def put(self, key: Hashable, value: Any) -> None:
        self._d[key] = value
        self._d.move_to_end(key)
        while len(self._d) > self.size:
            self._d.popitem(last=False)

    def clear(self) -> None:
        self._d.clear()
        self.hits = self.misses = 0

    def __len__(self) -> int:
        return len(self._d)


#: process-wide memo of fork results: (state digest, job key) -> ForkResult
RESULTS = LRU(8192)

#: [dec-overhead] the exact fast paths of the per-decision Python (the lattice memo and caches, the dispatch
#: bisection, the payout / power-tracker trajectory tables: ``rush.lattice``, ``analysis.eco``, ``opponent.interval_belief``)
#: on; False = the reference computations they replace. Every fast path returns what its reference returns; the
#: verdict-identity check runs the bench tools both ways (``BLOONSIM_REFERENCE_PATHS=1`` in the environment, read at
#: import, or this flag set at run time).
FAST_PATHS: bool = os.environ.get("BLOONSIM_REFERENCE_PATHS", "") != "1"


def state_key(state: "MatchState") -> str:
    """Memo key of a state: ``snapshot.state_digest`` over everything except the event log (history does not
    change the future). Recomputed on every query (0.5-10 ms), so in-place edits of a state are never served
    stale results."""
    from bloonsim.match.snapshot import state_digest

    return state_digest(state, events=False)


def clear_caches() -> None:
    RESULTS.clear()
    from bloonsim.analysis import eco

    eco._INFLOW_CACHE.clear()


# ------------------------------------------------------------------------------------------------------------------
# fork preparation
# ------------------------------------------------------------------------------------------------------------------

def prepare_fork(state: "MatchState", *, keep_alive: Iterable[int] = (), cash_bonus: dict[int, float] | None = None,
                 clear_limits: bool = True, clear_events: bool = True) -> "MatchState":
    """Clone the whole match state and apply the fork conventions.

    * ``keep_alive``: players whose lives are raised to :data:`KEEP_ALIVE_LIVES` (their game cannot end).
    * ``cash_bonus``: extra cash per player.
    * ``clear_limits``: drop ``max_round``/``max_ticks`` training limits from the config and a "limit" result (a
      fork must not stop on a limit that the real match will not have). A match that really ended (lives) raises
      ValueError.
    * ``clear_events``: start the fork with an empty event log (``clone_state(drop_events=True)``).
    """
    from bloonsim.match.match import apply_fork_options
    from bloonsim.match.snapshot import clone_state

    if state.result is not None and state.result.reason != "limit":
        raise ValueError(f"the match is over ({state.result.reason}, winner {state.result.winner}); "
                         "nothing to analyse")
    ms = clone_state(state, drop_events=clear_events)
    apply_fork_options(ms, keep_alive=keep_alive, cash_bonus=cash_bonus)
    if clear_limits:
        if ms.config.max_round is not None or ms.config.max_ticks is not None:
            ms.config = dataclasses.replace(ms.config, max_round=None, max_ticks=None)
        if ms.result is not None:  # a training limit, not a real end: the fork plays on
            ms.result = None
    return ms


# ------------------------------------------------------------------------------------------------------------------
# the fork job and its result
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class SendOrder:
    """One send of a rush: bloonset plus modifiers."""

    bloonset: str
    camo: bool = False
    regrow: bool = False

    @property
    def key(self) -> str:
        return self.bloonset + ("+c" if self.camo else "") + ("+r" if self.regrow else "")


@dataclass(frozen=True, slots=True)
class ForkJob:
    """What one fork simulates. Plain data (picklable, hashable) so it can go to a pool worker and key the memo.

    * ``defender``: the field under test; ``attacker = 1 - defender`` sends ``sends`` (in order) from
      ``start_tick_offset`` ticks after the fork point, refilling the queue as it frees.
    * ``boost_offset``: ticks after the fork point at which the attacker fires Bloon Boost (None = no boost).
    * ``timed``: extra ``(tick offset, player, action)`` (e.g. our own reactions or a defence purchase).
    * ``react_tower_boost``: the defender fires Tower Boost when the first rush bloon spawns on its field (if the
      power is ready then).
    * ``horizon_ticks``: maximum ticks simulated.
    * ``stop``: "first_leak" (decided at the first leak beyond ``tolerance``, or when the rush is cleared),
      "death" (run until a player dies or the rush is cleared), "horizon" (run the full horizon unless a player
      dies; the race metric of ``analysis.selective_pop``). A death always ends the run. "cleared" is the "rush
      gone" stop: every send bought and spawned, nothing queued or in flight, no sent bloon (or child) alive on the
      defender's field (checked every 8 ticks). ``ForkResult.resolved`` reports whether a run ended with its answer
      known.
    * ``keep_attacker_alive``/``keep_defender_alive``/``attacker_cash_bonus``: fork conventions.
    * ``exclude_types``/``exclude_mode``: selective-popping experiments (``analysis.selective_pop``).
    * ``tag``: caller's label (not part of the memo key).
    """

    defender: int
    sends: tuple[SendOrder, ...] = ()
    start_tick_offset: int = 0
    #: per-send earliest purchase tick (offsets from the fork point); empty = all at ``start_tick_offset``
    not_before: tuple[int, ...] = ()
    boost_offset: int | None = None
    timed: tuple[tuple[int, int, Any], ...] = ()
    react_tower_boost: bool = False
    horizon_ticks: int = 3600
    stop: str = "first_leak"
    tolerance: int = 0
    keep_attacker_alive: bool = True
    keep_defender_alive: bool = False
    attacker_cash_bonus: float = CASH_BONUS
    exclude_types: tuple[str, ...] = ()
    exclude_mode: str = "target"
    tag: str = field(default="", compare=False)

    @property
    def attacker(self) -> int:
        return 1 - self.defender

    def memo_key(self) -> tuple:
        return (self.defender, tuple(s.key for s in self.sends), self.start_tick_offset, self.not_before,
                self.boost_offset,
                tuple((t, p, repr(a)) for t, p, a in self.timed), self.react_tower_boost, self.horizon_ticks,
                self.stop, self.tolerance, self.keep_attacker_alive, self.keep_defender_alive,
                self.attacker_cash_bonus, self.exclude_types, self.exclude_mode)


@dataclass(slots=True)
class ForkResult:
    """Outcome of one fork run (both players' view, from the fork point)."""

    lives_lost: tuple[int, int]
    first_leak_tick: tuple[int | None, int | None]  # absolute ticks
    dead: tuple[bool, bool]
    death_tick: tuple[int | None, int | None]
    end_tick: int
    start_tick: int
    decided: bool  # the stop condition was reached before the horizon
    reason: str  # "leak" | "death" | "cleared" | "horizon" | "match_over"
    sends_bought: int
    sends_rejected: int
    rejected_reasons: tuple[str, ...]
    lives_end: tuple[int, int]
    wall_s: float
    winner: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    #: the answer is known at the end of the run: the stop condition was reached (``decided``: leak, death,
    #: cleared, match over) or, at the horizon, every send was bought and no rush bloon (or child) is queued, in
    #: flight or alive on the defender's field. False = the horizon cut the rush short: lives lost so far are a
    #: lower bound, not a hold (``search.moves`` treats an unresolved threat as failing). A job without sends
    #: is resolved by definition (there is no rush to wait for).
    resolved: bool = True

    @property
    def ticks_run(self) -> int:
        return self.end_tick - self.start_tick


# ------------------------------------------------------------------------------------------------------------------
# selective popping (see analysis.selective_pop): the engine hook SideState.target/damage_exclude_types
# ------------------------------------------------------------------------------------------------------------------

def set_exclusion(ms: "MatchState", gd: "GameData", side_index: int, types: Sequence[str], mode: str) -> None:
    """On field ``side_index`` of a (private, forked) state, towers ignore bloon types ``types``:

    * ``mode="target"``: weapons never *choose* those bloons as a target (``SideState.target_exclude_types``,
      read by ``targeting.apply_filter``). Projectiles, AoE and DoT can still damage them.
    * ``mode="immune"``: those bloons take no damage at all on that field (``SideState.damage_exclude_types``,
      read by ``damage.apply_damage``).
    """
    if mode not in ("target", "immune"):
        raise ValueError(f"exclude_mode must be 'target' or 'immune', got {mode!r}")
    unknown = [t for t in types if t not in gd.bloons]
    if unknown:
        raise ValueError(f"unknown bloon types {unknown!r}")
    tps = tuple(sorted(set(types), key=gd.bloon_order.index))
    side = ms.sides[side_index]
    if mode == "target":
        side.target_exclude_types = tps
    else:
        side.damage_exclude_types = tps


# ------------------------------------------------------------------------------------------------------------------
# the driver loop
# ------------------------------------------------------------------------------------------------------------------

def _sent_alive(side: Any) -> bool:
    b = side.bloons
    n = int(b.n)
    if n == 0:
        return False
    return bool((b.sent[:n] & b.alive[:n]).any())


class _MatchDriver:
    """[perf] The accessors of ``bloonsim.fast.Rollout`` over a plain Python ``Match`` (the reference fork path)."""

    __slots__ = ("m", "ms", "_res_i")

    def __init__(self, m: "Match") -> None:
        self.m = m
        self.ms = m.state
        self._res_i = len(m.state.action_results)

    @property
    def state(self) -> "MatchState":
        return self.ms

    @property
    def tick(self) -> int:
        return self.ms.tick

    @property
    def round(self) -> int:
        return self.ms.round.current

    @property
    def result(self) -> Any:
        return self.ms.result

    def submit(self, p: int, act: Any) -> Any:
        return self.m.submit(p, [act])[0]

    def step(self, n: int = 1) -> int:
        t = self.ms.tick
        self.m.step(n)
        return self.ms.tick - t

    def lives(self, p: int) -> int:
        return self.ms.players[p].lives

    def game_over(self, p: int) -> bool:
        return self.ms.players[p].game_over

    def queued_against(self, sender: int) -> int:
        from bloonsim.match.sends import queued_against

        return queued_against(self.ms, sender, self.m.gd)

    def queue_len(self, side: int) -> int:
        return len(self.ms.sides[side].spawner.send_queue)

    def inflight_sends(self, sender: int) -> int:
        from bloonsim.match import network

        return len(network.in_flight(self.ms, "sent_wave", sender))

    def sent_alive(self, side: int) -> bool:
        return _sent_alive(self.ms.sides[side])

    def poll_results(self) -> list[tuple[int, bool, str | None]]:
        ar = self.ms.action_results
        out = [(r.seq, r.accepted, r.reason.value if r.reason is not None else None) for r in ar[self._res_i:]]
        self._res_i = len(ar)
        return out


def use_fast_forks(match_options: dict[str, Any] | None = None) -> bool:
    """[perf] Whether forks run on ``bloonsim.fast.Rollout`` (the full-tick C++ engine while the fork state is
    supported, the Python engine otherwise; identical results): the extension is built, no phase overrides, and
    ``BLOONSIM_ANALYSIS_FAST`` is not ``0``."""
    if os.environ.get("BLOONSIM_ANALYSIS_FAST", "1").strip() == "0":
        return False
    if match_options and match_options.get("phase_overrides"):
        return False
    from bloonsim import fast

    return fast.available()


def run_fork(state: "MatchState", gd: "GameData", job: ForkJob, *, match_options: dict[str, Any] | None = None,
             prepared: bool = False) -> ForkResult:
    """Run one fork of ``state`` (the caller's state is never modified unless ``prepared`` says it is already a
    private clone). [perf] Runs on ``bloonsim.fast.Rollout`` when :func:`use_fast_forks` (same results)."""
    from bloonsim.match import powers as mpowers
    from bloonsim.match.actions import ActivatePower, RejectReason, SendBloons
    from bloonsim.match.match import Match

    t0 = time.perf_counter()
    d, a = job.defender, job.attacker
    if prepared:
        ms = state
    else:
        keep = []
        if job.keep_attacker_alive:
            keep.append(a)
        if job.keep_defender_alive:
            keep.append(d)
        bonus = {a: job.attacker_cash_bonus} if job.sends and job.attacker_cash_bonus else {}
        ms = prepare_fork(state, keep_alive=keep, cash_bonus=bonus)
    if job.exclude_types:
        set_exclusion(ms, gd, d, job.exclude_types, job.exclude_mode)
    if ms.data_fingerprint and gd.fingerprint and ms.data_fingerprint != gd.fingerprint:
        raise ValueError("state was built with different game data (fingerprint mismatch)")
    if use_fast_forks(match_options):
        from bloonsim.fast.rollout import Rollout

        drv: Any = Rollout(ms, gd, copy=False, options=match_options)
    else:
        drv = _MatchDriver(Match.from_state(ms, gd, **(match_options or {})))
    start = ms.tick
    lives0 = [p.lives for p in ms.players]
    first: list[int | None] = [None, None]
    death: list[int | None] = [None, None]
    nb = list(job.not_before) + [job.start_tick_offset] * (len(job.sends) - len(job.not_before))
    pending = [(so, max(int(t), job.start_tick_offset)) for so, t in zip(job.sends, nb)]
    timed = sorted(job.timed, key=lambda x: x[0])
    ti = 0
    if job.boost_offset is not None:
        timed.append((int(job.boost_offset), a, ActivatePower(BLOON_BOOST)))
        timed.sort(key=lambda x: x[0])
    our_seqs: dict[int, tuple[SendOrder, int]] = {}
    bought = rejected = 0
    reasons: list[str] = []
    queue_full = RejectReason.QUEUE_FULL.value
    boost_fired = not job.react_tower_boost
    reason = "horizon"
    decided = False
    sent_seen = False
    for k in range(max(0, job.horizon_ticks)):
        if drv.result is not None:
            reason = "match_over"
            decided = True
            break
        tick = drv.tick
        rel = tick - start
        # timed actions (offsets relative to the fork point)
        while ti < len(timed) and timed[ti][0] <= rel:
            _, p, act = timed[ti]
            drv.submit(p, act)
            ti += 1
        # rush sends: fill the free slots of the queue
        if pending and rel >= pending[0][1]:
            room = SEND_QUEUE_SIZE - drv.queued_against(a)
            while room > 0 and pending and rel >= pending[0][1]:
                so, t_nb = pending.pop(0)
                sa = drv.submit(a, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
                our_seqs[sa.seq] = (so, t_nb)
                room -= 1
        # reaction: Tower Boost when the first rush bloon is on the field
        if not boost_fired and sent_seen:
            boost_fired = True
            if mpowers.is_ready(drv.state, gd, d, TOWER_BOOST):
                drv.submit(d, ActivatePower(TOWER_BOOST))
        drv.step(1)
        tick = drv.tick
        # results of our sends (queue races put the send back at the front)
        if our_seqs:
            for seq, accepted, why in drv.poll_results():
                entry = our_seqs.pop(seq, None)
                if entry is None:
                    continue
                if accepted:
                    bought += 1
                elif why == queue_full:
                    pending.insert(0, entry)
                else:
                    rejected += 1
                    reasons.append(f"{entry[0].key}:{why or '?'}")
        if not sent_seen and job.sends and drv.sent_alive(d):
            sent_seen = True
        for p in (0, 1):
            if first[p] is None and drv.lives(p) < lives0[p]:
                first[p] = tick - 1
            if death[p] is None and drv.game_over(p):
                death[p] = tick - 1
        if death[0] is not None or death[1] is not None:
            reason, decided = "death", True
            break
        if job.stop == "first_leak" and lives0[d] - drv.lives(d) > job.tolerance:
            reason, decided = "leak", True
            break
        if job.stop != "horizon" and job.sends and not pending and not our_seqs and (k & 7) == 7:
            if not drv.queue_len(d) and not drv.inflight_sends(a) and not drv.sent_alive(d):
                reason, decided = "cleared", True
                break
    resolved = decided or not job.sends or (
        not pending and not our_seqs and not drv.queue_len(d) and not drv.inflight_sends(a)
        and not drv.sent_alive(d))
    ms = drv.state
    res = ms.result
    return ForkResult(
        lives_lost=(max(0, lives0[0] - ms.players[0].lives), max(0, lives0[1] - ms.players[1].lives)),
        first_leak_tick=(first[0], first[1]), dead=(death[0] is not None, death[1] is not None),
        death_tick=(death[0], death[1]), end_tick=ms.tick, start_tick=start, decided=decided, reason=reason,
        sends_bought=bought, sends_rejected=rejected + len(pending), rejected_reasons=tuple(reasons),
        lives_end=(ms.players[0].lives, ms.players[1].lives), wall_s=time.perf_counter() - t0,
        winner=res.winner if res is not None else None,
        extra={"round_end": ms.round.current, "unsent": len(pending)}, resolved=bool(resolved))


# ------------------------------------------------------------------------------------------------------------------
# fork pool
# ------------------------------------------------------------------------------------------------------------------

def _pool_run(job: ForkJob, wctx: Any) -> ForkResult:
    """``match.parallel.run_what_ifs`` runner: one fork job on the shared (inherited) state."""
    return run_fork(wctx.state, wctx.gd, job, match_options=wctx.match_options or None)


def default_workers(n_jobs: int) -> int:
    env = os.environ.get("BLOONSIM_ANALYSIS_WORKERS")
    if env is not None:
        return max(0, int(env))
    return max(1, min(n_jobs, os.cpu_count() or 1))


@dataclass(slots=True)
class BatchStats:
    jobs: int = 0
    cached: int = 0
    simulated: int = 0
    ticks: int = 0
    wall_s: float = 0.0
    sim_cpu_s: float = 0.0
    workers: int = 0

    @property
    def ticks_per_s(self) -> float:
        return self.ticks / self.sim_cpu_s if self.sim_cpu_s > 0 else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"jobs": self.jobs, "cached": self.cached, "simulated": self.simulated, "ticks": self.ticks,
                "wall_s": round(self.wall_s, 4), "sim_cpu_s": round(self.sim_cpu_s, 4), "workers": self.workers,
                "ticks_per_s": round(self.ticks_per_s, 1)}


def run_jobs(state: "MatchState", gd: "GameData", jobs: Sequence[ForkJob], *, workers: int | None = None,
             cache: bool = True, match_options: dict[str, Any] | None = None,
             stats: BatchStats | None = None) -> list[ForkResult]:
    """Run fork jobs on one state, in parallel on a fork-start process pool, memoised by state digest.

    The pool is ``match.parallel.run_what_ifs`` with the fork context: workers inherit the state and GameData
    (copy-on-write), so only the small jobs and results are pickled. ``workers=0`` (or a single job) runs inline.
    Platforms without the fork start method run inline."""
    import multiprocessing as mp

    from bloonsim.match.parallel import run_what_ifs

    t0 = time.perf_counter()
    st = stats if stats is not None else BatchStats()
    st.jobs += len(jobs)
    out: list[ForkResult | None] = [None] * len(jobs)
    todo: list[int] = []
    dig = state_key(state) if cache and not match_options else None
    for i, j in enumerate(jobs):
        hit = RESULTS.get((dig, j.memo_key())) if dig is not None else None
        if hit is not None:
            out[i] = hit
            st.cached += 1
        else:
            todo.append(i)
    n = default_workers(len(todo)) if workers is None else workers
    try:
        ctx = mp.get_context("fork")
    except ValueError:
        ctx = None
    if todo and (n <= 1 or len(todo) == 1 or ctx is None):
        st.workers = max(st.workers, 1)
        for i in todo:
            out[i] = run_fork(state, gd, jobs[i], match_options=match_options)
    elif todo:
        st.workers = max(st.workers, min(n, len(todo)))
        res = run_what_ifs([jobs[i] for i in todo], workers=min(n, len(todo)), gd=gd, mp_context=ctx, state=state,
                           runner=_pool_run, match_options=match_options)
        for i, r in zip(todo, res):
            out[i] = r
    for i in todo:
        r = out[i]
        assert r is not None
        st.simulated += 1
        st.ticks += r.ticks_run
        st.sim_cpu_s += r.wall_s
        if dig is not None:
            RESULTS.put((dig, jobs[i].memo_key()), r)
    st.wall_s += time.perf_counter() - t0
    return [r for r in out if r is not None]


def pickled_size(obj: Any) -> int:
    return len(pickle.dumps(obj, pickle.HIGHEST_PROTOCOL))


def first_true(lo: int, hi: int, pred: Callable[[int], bool]) -> int | None:
    """Smallest integer in [lo, hi] with ``pred`` true, assuming monotonicity (None if ``pred(hi)`` is false)."""
    if lo > hi or not pred(hi):
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if pred(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo

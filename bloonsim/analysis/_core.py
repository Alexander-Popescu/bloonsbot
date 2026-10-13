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

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action
    from bloonsim.match.match import Match
    from bloonsim.match.state import MatchState

#: Lives given to the attacker in a fork (their leaks must not end the match early).
KEEP_ALIVE_LIVES = 10 ** 9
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


def state_key(state: "MatchState") -> str:
    """Memo key of a state: ``snapshot.state_digest`` over everything except the event log (history does not
    change the future). Recomputed on every query (0.5-10 ms), so in-place edits of a state are never served
    stale results."""
    from bloonsim.match.snapshot import state_digest

    saved = state.events.events
    state.events.events = []
    try:
        return state_digest(state)
    finally:
        state.events.events = saved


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
    * ``clear_events``: start the fork with an empty event log (history is not needed and costs pickling).
    """
    from bloonsim.match.snapshot import clone_state

    if state.result is not None and state.result.reason != "limit":
        raise ValueError(f"the match is over ({state.result.reason}, winner {state.result.winner}); "
                         "nothing to analyse")
    if clear_events and state.events.events:
        saved = state.events.events
        state.events.events = []
        try:
            ms = clone_state(state)
        finally:
            state.events.events = saved
    else:
        ms = clone_state(state)
    for p in keep_alive:
        pl = ms.players[p]
        pl.lives = KEEP_ALIVE_LIVES
        pl.game_over = False
    for p, amount in (cash_bonus or {}).items():
        ms.players[p].cash += float(amount)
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
      dies; the race metric of ``analysis.selective_pop``). A death always ends the run.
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

    @property
    def ticks_run(self) -> int:
        return self.end_tick - self.start_tick


# ------------------------------------------------------------------------------------------------------------------
# selective-popping patches (process-local; see analysis.selective_pop)
# ------------------------------------------------------------------------------------------------------------------

class _Exclusion:
    """Context manager: on field ``side_index`` towers ignore bloon types ``types``.

    * ``mode="target"``: weapons never *choose* those bloons as a target (``targeting.apply_filter`` is wrapped;
      it is called only by tower target selection). Projectiles, AoE and DoT can still damage them.
    * ``mode="immune"``: those bloons take no damage at all on that field (``damage.apply_damage`` is wrapped).

    The engine modules call these functions through module attributes at call time, so wrapping the attribute is
    enough; the original is restored on exit. Proposed engine hook instead of patching: see the package report.
    """

    def __init__(self, gd: "GameData", side_index: int, types: Sequence[str], mode: str) -> None:
        if mode not in ("target", "immune"):
            raise ValueError(f"exclude_mode must be 'target' or 'immune', got {mode!r}")
        unknown = [t for t in types if t not in gd.bloons]
        if unknown:
            raise ValueError(f"unknown bloon types {unknown!r}")
        self.side_index = side_index
        self.idx = sorted(gd.bloon_order.index(t) for t in types)
        self.mode = mode
        self._saved: list[tuple[Any, str, Any]] = []

    def __enter__(self) -> "_Exclusion":
        import numpy as np

        from bloonsim.engine import damage, targeting

        idx = np.array(self.idx, dtype=np.int64)
        side_index = self.side_index
        if self.mode == "target":
            orig = targeting.apply_filter

            def apply_filter(side, gd, rows, targeting_filter):  # noqa: ANN001, ANN202
                rows = orig(side, gd, rows, targeting_filter)
                if side.index != side_index or rows.size == 0:
                    return rows
                return rows[~np.isin(side.bloons.type_idx[rows], idx)]

            self._saved.append((targeting, "apply_filter", orig))
            targeting.apply_filter = apply_filter
        else:
            orig_d = damage.apply_damage

            def apply_damage(side, gd, ctx, row, amount, damage_type, **kw):  # noqa: ANN001, ANN202
                if side.index == side_index and int(side.bloons.type_idx[row]) in self.idx:
                    return damage.HitResult(damaged=False, marked_popped=False, bounce=False)
                return orig_d(side, gd, ctx, row, amount, damage_type, **kw)

            self._saved.append((damage, "apply_damage", orig_d))
            damage.apply_damage = apply_damage
        return self

    def __exit__(self, *exc: object) -> None:
        for mod, name, fn in reversed(self._saved):
            setattr(mod, name, fn)
        self._saved.clear()


# ------------------------------------------------------------------------------------------------------------------
# the driver loop
# ------------------------------------------------------------------------------------------------------------------

def _sent_alive(side: Any) -> bool:
    b = side.bloons
    n = int(b.n)
    if n == 0:
        return False
    return bool((b.sent[:n] & b.alive[:n]).any())


def run_fork(state: "MatchState", gd: "GameData", job: ForkJob, *, match_options: dict[str, Any] | None = None,
             prepared: bool = False) -> ForkResult:
    """Run one fork of ``state`` (the caller's state is never modified unless ``prepared`` says it is already a
    private clone)."""
    from bloonsim.match import network
    from bloonsim.match import powers as mpowers
    from bloonsim.match.actions import ActivatePower, RejectReason, SendBloons
    from bloonsim.match.match import Match
    from bloonsim.match.sends import queued_against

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
    m = Match.from_state(ms, gd, **(match_options or {}))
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
    res_i = len(ms.action_results)
    boost_fired = not job.react_tower_boost
    reason = "horizon"
    decided = False
    sent_seen = False
    side_d = ms.sides[d]
    excl = _Exclusion(gd, d, job.exclude_types, job.exclude_mode) if job.exclude_types else None
    if excl is not None:
        excl.__enter__()
    try:
        for k in range(max(0, job.horizon_ticks)):
            if ms.result is not None:
                reason = "match_over"
                decided = True
                break
            rel = ms.tick - start
            # timed actions (offsets relative to the fork point)
            while ti < len(timed) and timed[ti][0] <= rel:
                _, p, act = timed[ti]
                m.submit(p, [act])
                ti += 1
            # rush sends: fill the free slots of the queue
            if pending and rel >= pending[0][1]:
                room = SEND_QUEUE_SIZE - queued_against(ms, a)
                while room > 0 and pending and rel >= pending[0][1]:
                    so, t_nb = pending.pop(0)
                    sa = m.submit(a, [SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow)])[0]
                    our_seqs[sa.seq] = (so, t_nb)
                    room -= 1
            # reaction: Tower Boost when the first rush bloon is on the field
            if not boost_fired and sent_seen:
                boost_fired = True
                if mpowers.is_ready(ms, gd, d, TOWER_BOOST):
                    m.submit(d, [ActivatePower(TOWER_BOOST)])
            m.step()
            # results of our sends (queue races put the send back at the front)
            ar = ms.action_results
            while res_i < len(ar):
                r = ar[res_i]
                res_i += 1
                entry = our_seqs.pop(r.seq, None)
                if entry is None:
                    continue
                if r.accepted:
                    bought += 1
                elif r.reason is RejectReason.QUEUE_FULL:
                    pending.insert(0, entry)
                else:
                    rejected += 1
                    reasons.append(f"{entry[0].key}:{r.reason.value if r.reason else '?'}")
            if not sent_seen and job.sends and _sent_alive(side_d):
                sent_seen = True
            for p in (0, 1):
                pl = ms.players[p]
                if first[p] is None and pl.lives < lives0[p]:
                    first[p] = ms.tick - 1
                if death[p] is None and pl.game_over:
                    death[p] = ms.tick - 1
            if death[0] is not None or death[1] is not None:
                reason, decided = "death", True
                break
            if job.stop == "first_leak" and lives0[d] - ms.players[d].lives > job.tolerance:
                reason, decided = "leak", True
                break
            if job.stop != "horizon" and job.sends and not pending and not our_seqs and (k & 7) == 7:
                if (not side_d.spawner.send_queue and not network.in_flight(ms, "sent_wave", a)
                        and not _sent_alive(side_d)):
                    reason, decided = "cleared", True
                    break
    finally:
        if excl is not None:
            excl.__exit__(None, None, None)
    res = ms.result
    return ForkResult(
        lives_lost=(max(0, lives0[0] - ms.players[0].lives), max(0, lives0[1] - ms.players[1].lives)),
        first_leak_tick=(first[0], first[1]), dead=(death[0] is not None, death[1] is not None),
        death_tick=(death[0], death[1]), end_tick=ms.tick, start_tick=start, decided=decided, reason=reason,
        sends_bought=bought, sends_rejected=rejected + len(pending), rejected_reasons=tuple(reasons),
        lives_end=(ms.players[0].lives, ms.players[1].lives), wall_s=time.perf_counter() - t0,
        winner=res.winner if res is not None else None,
        extra={"round_end": ms.round.current, "unsent": len(pending)})


# ------------------------------------------------------------------------------------------------------------------
# fork pool
# ------------------------------------------------------------------------------------------------------------------

#: state + data inherited by forked pool workers (set just before the pool is created)
_POOL_CTX: dict[str, Any] = {}


def _pool_run(i: int) -> tuple[int, ForkResult]:
    ctx = _POOL_CTX
    return i, run_fork(ctx["state"], ctx["gd"], ctx["jobs"][i], match_options=ctx.get("match_options"))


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

    Workers inherit the state and GameData through ``fork()`` (copy-on-write), so a job ships only its index.
    ``workers=0`` (or a single job) runs inline. Platforms without the fork start method run inline."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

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
        _POOL_CTX.clear()
        _POOL_CTX.update(state=state, gd=gd, jobs=list(jobs), match_options=match_options)
        try:
            with ProcessPoolExecutor(max_workers=min(n, len(todo)), mp_context=ctx) as ex:
                for i, r in ex.map(_pool_run, todo):
                    out[i] = r
        finally:
            _POOL_CTX.clear()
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

"""Simulated-damage spot scores: one tower on an empty field against fixed probe sends, on the real engine.  [MAPS]

``spots.py`` scores a centre by how much track its range circle covers. That cannot see what decides a placement in
high-level play: a dart or a magic bolt that flies along a straight run of track pierces several bloons in a line,
a projectile that crosses the track perpendicularly hits one; a Glue / Ice zone in front of the damage, a Mortar or
Dartling aim point, a Spike Factory or Buccaneer footprint on the track direction. This module forks the full-tick
C++ engine (``bloonsim.fast.rollout.Rollout``, strict native: a tick that would need the Python engine raises), so
all of that comes out of the real projectile code with no extra modelling.

**One probe fork** (:func:`run_probe`): a fresh match state built by ``match.scenario.build_state`` with

* the defender (player 0) on the requested map side, one tower of the requested type at ``spot`` with the upgrade
  sequence ``seq`` (purchase order of paths) and ``targeting`` (None = the tower's default), lives 10^6 (leaks never
  end the fork; lives lost = 10^6 - lives at the end), no cash;
* no natural waves: both fields are at the probe's round with the round already "completed" (``completed_at`` set),
  so no next round is ever scheduled while the round-in-progress flag the weapons need stays set, as between two
  rounds of a real match;
* the attacker (player 1) buys the probe's sends in order with unlimited cash, each as soon as the receiver's queue
  mirror has a free slot (``queued_against`` < 5) and at least ``gap_s`` after the previous one (``allout`` when 0);
  a ``queue_full`` race is retried on the next tick;
* the fork ends when every send is bought and nothing sent is queued, in flight or alive on the defender's field
  ("cleared"), or at ``horizon_s``.

Measured per fork (:class:`ProbeResult`): lives lost, RBE sent, RBE leaked (``side.stats["leaked_rbe"]``), pops
(``side.stats["pops"]``), bloons leaked, ticks from the first purchase to the clear, and whether it cleared.

**Probe sets** (:data:`PROBES`): the threat classes the rush lattice (``decision/rushes.py``) orders its plans by
(its variants' tags: plain eco streams, grouped / spaced, regrow, ceramic, MOAB-class), as fixed compositions of the
send catalogue (``analysis.sends.catalogue_for_round``):

==============  =====  ===========================================================================  ======
probe           round  sends (catalogue keys, purchase order)                                       weight
==============  =====  ===========================================================================  ======
eco_grouped     8      4 RedGroup1, 4 BlueGroup1, 2 GreenGroup1 (dense eco stream, RBE 110)         1.0
eco_spaced      8      4 BlueSpaced1, 3 PinkSpaced1 (spaced eco stream, RBE 93)                     1.0
rush_ceramic    18     4 CeramicGroup1, 3 RainbowGroup1 (grouped ceramic + rainbow rush, RBE 839)   0.5
moab            20     1 MOABGroup1 (MOAB-class; only for stages with >= ``MOAB_MIN_TIERS`` tiers)  0.5
rush_regrow     18     3 RainbowGroup1+r (opt-in, not in :data:`DEFAULT_PROBES`)                    0.0
==============  =====  ===========================================================================  ======

The regrow rainbow rush is opt-in: one tower that pops part of a regrow rainbow lets each child regrow to the
parent's type, so a lone early tower makes the probe leak *more* than the empty field (a 0-1 Dart: 950-1200 lives
by spot against 839 with the regrow rainbows in the ceramic rush); scored in isolation that rewards the spots where
the tower barely touches the rush. It belongs in a probe set once the scorer runs with the line's whole board. Camo
and lead probes are left out of v1 (a tower that cannot see / pop them scores the same at every spot).

**Score** (:func:`spot_score`, weights are AI tuning, :data:`W_HELD` / :data:`W_CLEAR`): per probe p, against the
same probe on the empty field (``baseline``, no tower: every send leaks)::

    held_p  = 1 - lives_lost_p / lives_lost_empty_p                       (share of the threat stopped, 0..1)
    clear_p = 1 - clear_ticks_p / clear_ticks_empty_p   if lives_lost_p == 0 else 0   (how fast it was cleared)
    score   = sum_p w_p * (W_HELD * held_p + W_CLEAR * clear_p) / sum_p w_p          (0 .. W_HELD + W_CLEAR)

Measured 2026-10-19: no timing noise (the probe started 0-53 ticks later gives bit-identical scores: a tower holds
fire until a target appears, so :attr:`ProbeJob.offset` stays 0), and the score surface is smooth to about
:data:`ROUGHNESS` (the best spot vs its legal neighbours at 4-8 px). A fork costs ~4 ms (nearly empty field).

so a spot that holds a probe always beats one that leaks any of it, and among spots that hold, the one that clears
the probe sooner (more slack for the next send) wins. Pops and RBE leaked are reported, not scored (lives lost is
the RBE that got through, weighted the way the game charges it).

**Candidates** (:func:`candidates`): the ``k`` best legal centres of the :class:`~bloonsim.maps_ai.spots.SpotField`
coverage score of the tower at that stage (the opening book's parameters, ``book.BOOK_PARAMS``), thinned so no two
are closer than ``min_sep`` px, plus any ``include`` spots (the book spot). :func:`score_spots` scores them all.

**Execution**: every (spot, probe) fork is an independent job (:class:`ProbeJob`, plain data); :func:`run_jobs` runs
them inline or on a ``spawn`` process pool, results in job order, so scores do not depend on the worker count.

CLI (comparison of the book spots with the best simulated spots, ``docs/strategy/PLACEMENT_SIMSCORE_2026-10-19.md``)::

    python -m bloonsim.maps_ai.simscore compare [--maps park,...] [--towers Bloonchipper,...] [--k 12]
                                                [--workers 4] [--out summary.json]
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

import numpy as np

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

#: the defender's lives in a probe fork (leaks never end it)
PROBE_LIVES = 10 ** 6
#: attacker cash in a probe fork (every send is affordable)
PROBE_CASH = 1.0e8
#: ticks between "cleared" checks once every send is bought
CHECK_TICKS = 6
#: default horizon of a probe fork (seconds from the first purchase)
HORIZON_S = 120.0
SEED = 1
DEFENDER, ATTACKER = 0, 1
#: score weights (AI tuning; module docstring)
W_HELD = 1.0
W_CLEAR = 0.25
#: the MOAB probe joins a stage's probe set from this many bought tiers on
MOAB_MIN_TIERS = 3
#: candidate thinning: minimum distance (px) between two candidates
MIN_SEP_PX = 20.0
DEFAULT_K = 12
#: score differences below this are within the local roughness of the score surface (measured 2026-10-19: the best
#: spot of a compare row beats its legal neighbours at +-4 / +-8 px by 0.008 in the median, 0.031 at p90)
ROUGHNESS = 0.03


@dataclass(frozen=True, slots=True)
class Probe:
    """A fixed send composition (catalogue keys in purchase order) at a calendar round."""

    name: str
    round: int
    sends: tuple[str, ...]
    gap_s: float = 0.0
    weight: float = 1.0
    moab: bool = False  # only for MOAB-capable stages


def _rep(*parts: tuple[str, int]) -> tuple[str, ...]:
    return tuple(k for k, n in parts for _ in range(n))


PROBES: dict[str, Probe] = {
    "eco_grouped": Probe("eco_grouped", 8, _rep(("RedGroup1", 4), ("BlueGroup1", 4), ("GreenGroup1", 2)),
                         weight=1.0),
    "eco_spaced": Probe("eco_spaced", 8, _rep(("BlueSpaced1", 4), ("PinkSpaced1", 3)), weight=1.0),
    "rush_ceramic": Probe("rush_ceramic", 18, _rep(("CeramicGroup1", 4), ("RainbowGroup1", 3)), weight=0.5),
    "moab": Probe("moab", 20, _rep(("MOABGroup1", 1),), weight=0.5, moab=True),
    # opt-in (weight 0, not in the default set): a single tower that pops part of a regrow rainbow lets every child
    # regrow, so it leaks MORE than the empty field (measured: ~1500 lives vs 839 for a Dart); in isolation that
    # rewards spots where the tower barely touches the rush (module docstring)
    "rush_regrow": Probe("rush_regrow", 18, _rep(("RainbowGroup1+r", 3),), weight=0.0),
}
#: the probes scored by default (``rush_regrow`` is opt-in)
DEFAULT_PROBES: tuple[str, ...] = ("eco_grouped", "eco_spaced", "rush_ceramic", "moab")


def stage_probes(seq: Sequence[int], probes: Iterable[str] | None = None) -> tuple[str, ...]:
    """The probe names for a tower at upgrade sequence ``seq`` (the MOAB probe from ``MOAB_MIN_TIERS`` tiers)."""
    names = list(probes) if probes is not None else list(DEFAULT_PROBES)
    return tuple(n for n in names if not PROBES[n].moab or len(seq) >= MOAB_MIN_TIERS)


# =====================================================================================================
# one probe fork
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class ProbeJob:
    """One fork: ``tower`` at ``spot`` (None = the empty field baseline) against ``probe``."""

    map_name: str
    side: str
    tower: str | None
    seq: tuple[int, ...]
    spot: tuple[float, float] | None
    probe: str
    targeting: str | None = None
    horizon_s: float = HORIZON_S
    seed: int = SEED
    offset: int = 0  # ticks before the first purchase (the tower's fire phase against the stream's arrival)


@dataclass(frozen=True, slots=True)
class ProbeResult:
    lives_lost: int
    rbe_sent: int
    rbe_leaked: int
    pops: int
    leaks: int
    clear_ticks: int  # first purchase -> cleared (or -> horizon when not cleared)
    cleared: bool
    bought: int
    rejected: int
    ticks: int  # ticks simulated
    wall_s: float = 0.0
    error: str = ""


def probe_state(gd: "GameData", job: ProbeJob) -> "MatchState":
    """The fork's start state (module docstring)."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    probe = PROBES[job.probe]
    other = "right" if job.side == "left" else "left"
    tower_type = job.tower or "DartMonkey"  # a loadout is required; the baseline places nothing
    cfg = MatchConfig(map_name=job.map_name, map_sides=(job.side, other), seed=int(job.seed), core="cpp_full",
                      loadouts=(Loadout((tower_type,)), Loadout((tower_type,))))
    towers: tuple[TowerSpec, ...] = ()
    if job.tower is not None and job.spot is not None:
        towers = (TowerSpec(job.tower, float(job.spot[0]), float(job.spot[1]), tuple(job.seq), job.targeting),)
    ms = build_state(Scenario(config=cfg, round=int(probe.round), time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(cash=0.0, income=0.0, lives=PROBE_LIVES, towers=towers),
                                       PlayerSpec(cash=PROBE_CASH, income=0.0, lives=PROBE_LIVES))), gd)
    for sd in ms.sides:  # between rounds: no natural wave, no next round, weapons armed (module docstring)
        sd.round.completed_at = 0.0
    return ms


def _sends(gd: "GameData", probe: Probe) -> list[Any]:
    from bloonsim.analysis.sends import catalogue_for_round

    by_key = {v.key: v for v in catalogue_for_round(gd, max(probe.round, 1), include_locked=True)}
    missing = [k for k in probe.sends if k not in by_key]
    if missing:
        raise KeyError(f"probe {probe.name}: unknown catalogue keys {missing}")
    return [by_key[k] for k in probe.sends]


def run_probe(gd: "GameData", job: ProbeJob) -> ProbeResult:
    """Run one probe fork (module docstring)."""
    from bloonsim.constants import SEND_QUEUE_SIZE
    from bloonsim.fast import NativeRequired
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import SendBloons

    t_wall = time.perf_counter()
    probe = PROBES[job.probe]
    variants = _sends(gd, probe)
    rbe_sent = int(sum(int(v.rbe) for v in variants))
    ms = probe_state(gd, job)
    r = Rollout(ms, gd, copy=False, require_native=True)
    d, a = DEFENDER, ATTACKER
    start = r.tick
    end = start + int(round(job.horizon_s * 60))
    gap = int(round(probe.gap_s * 60))
    i = 0  # next send to buy
    waiting: int | None = None  # seq of the submitted, unanswered purchase
    if job.offset > 0:
        r.step(int(job.offset))
    end += int(job.offset)
    last_buy: int | None = None
    first_buy: int | None = None
    bought = rejected = 0
    cleared_at: int | None = None
    error = ""
    try:
        while r.tick < end:
            now = r.tick
            if waiting is None and i < len(variants) and (last_buy is None or now >= last_buy + gap) and \
                    r.queued_against(a) < SEND_QUEUE_SIZE:
                v = variants[i]
                waiting = r.submit(a, SendBloons(v.bloonset, camo=v.camo, regrow=v.regrow)).seq
            r.step(1 if (waiting is not None or i < len(variants)) else CHECK_TICKS)
            if waiting is not None:
                for seq, ok, why in r.poll_results():
                    if seq != waiting:
                        continue
                    waiting = None
                    if ok:
                        bought += 1
                        i += 1
                        last_buy = now
                        if first_buy is None:
                            first_buy = now
                    elif why != "queue_full":  # a queue race is retried on the next tick
                        rejected += 1
                        i += 1
            if i >= len(variants) and waiting is None and r.queue_len(d) == 0 and r.inflight_sends(a) == 0 \
                    and not r.sent_alive(d):
                cleared_at = r.tick
                break
    except NativeRequired as e:
        error = f"NativeRequired: {e}"
    st = r.state.sides[d].stats
    t0 = first_buy if first_buy is not None else start + int(job.offset)
    return ProbeResult(lives_lost=int(PROBE_LIVES - r.lives(d)), rbe_sent=rbe_sent,
                       rbe_leaked=int(st.get("leaked_rbe", 0)), pops=int(st.get("pops", 0)),
                       leaks=int(st.get("leaks", 0)),
                       clear_ticks=int((cleared_at if cleared_at is not None else r.tick) - t0),
                       cleared=cleared_at is not None, bought=bought, rejected=rejected, ticks=int(r.tick - start),
                       wall_s=round(time.perf_counter() - t_wall, 4), error=error)


# =====================================================================================================
# execution (inline or a spawn process pool; results in job order)
# =====================================================================================================

_WORKER_GD: Any = None


def _worker_init() -> None:
    global _WORKER_GD
    from bloonsim.data.gamedata import load_game_data

    _WORKER_GD = load_game_data()


def _worker_run(job: ProbeJob) -> ProbeResult:
    return run_probe(_WORKER_GD, job)


def run_jobs(gd: "GameData", jobs: Sequence[ProbeJob], workers: int = 1, chunksize: int = 4) -> list[ProbeResult]:
    """Every job's result, in job order (inline for ``workers <= 1``)."""
    if workers <= 1 or len(jobs) <= 1:
        return [run_probe(gd, j) for j in jobs]
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(max_workers=int(workers), mp_context=mp.get_context("spawn"),
                             initializer=_worker_init) as ex:
        return list(ex.map(_worker_run, jobs, chunksize=max(1, int(chunksize))))


# =====================================================================================================
# scores
# =====================================================================================================

def probe_terms(res: ProbeResult, base: ProbeResult) -> tuple[float, float]:
    """(held, clear) of one probe against the empty-field baseline (module docstring)."""
    held = 1.0 - res.lives_lost / base.lives_lost if base.lives_lost > 0 else 1.0
    held = min(1.0, max(0.0, held))
    clear = 0.0
    if res.lives_lost == 0 and res.cleared and base.clear_ticks > 0:
        clear = min(1.0, max(0.0, 1.0 - res.clear_ticks / base.clear_ticks))
    return held, clear


def spot_score(results: Mapping[str, ProbeResult], baselines: Mapping[str, ProbeResult]) -> float:
    """The scalar score of one spot over its probes (module docstring)."""
    num = den = 0.0
    for name, res in results.items():
        w = PROBES[name].weight
        held, clear = probe_terms(res, baselines[name])
        num += w * (W_HELD * held + W_CLEAR * clear)
        den += w
    return num / den if den > 0 else 0.0


# =====================================================================================================
# candidates
# =====================================================================================================

def stage_build(tower: str, seq: Sequence[int]) -> list[dict[str, Any]]:
    """A one-tower build order (place + the upgrades of ``seq``) for ``layout.placements_from_build``."""
    return [{"kind": "place", "tower": tower, "ref": "t1"}] + \
        [{"kind": "upgrade", "ref": "t1", "path": int(p)} for p in seq]


def coverage_map(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int] = (),
                 params: Any = None) -> np.ndarray:
    """The opening book's coverage score of ``tower`` at stage ``seq`` on every grid centre (-inf where illegal)."""
    from bloonsim.maps_ai.book import BOOK_PARAMS
    from bloonsim.maps_ai.layout import placements_from_build
    from bloonsim.maps_ai.spots import spot_field

    params = BOOK_PARAMS if params is None else params
    f = spot_field(gd, map_name, side)
    pl = placements_from_build(gd, stage_build(tower, seq), params)[0]
    s = f.score(pl.ranges, params) if pl.ranges else np.zeros(f.shape)
    return np.where(f.legal(tower), s, -np.inf)


def candidates(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int] = (), k: int = DEFAULT_K,
               min_sep: float = MIN_SEP_PX, params: Any = None) -> list[tuple[tuple[float, float], float]]:
    """The ``k`` best legal centres by coverage, no two closer than ``min_sep`` px: [(spot, coverage score)]."""
    from bloonsim.maps_ai.spots import spot_field

    f = spot_field(gd, map_name, side)
    s = coverage_map(gd, map_name, side, tower, seq, params)
    flat = s.ravel()
    order = np.argsort(-flat, kind="stable")
    out: list[tuple[tuple[float, float], float]] = []
    for idx in order:
        v = float(flat[idx])
        if not math.isfinite(v) or len(out) >= k:
            break
        iy, ix = divmod(int(idx), s.shape[1])
        p = f.point(iy, ix)
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= min_sep for q, _ in out):
            out.append((p, v))
    return out


def coverage_at(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int],
                spot: tuple[float, float], params: Any = None) -> float:
    from bloonsim.maps_ai.spots import spot_field

    f = spot_field(gd, map_name, side)
    s = coverage_map(gd, map_name, side, tower, seq, params)
    iy, ix = f.index_of(*spot)
    iy = min(max(iy, 0), s.shape[0] - 1)
    ix = min(max(ix, 0), s.shape[1] - 1)
    return float(s[iy, ix])


# =====================================================================================================
# the scorer
# =====================================================================================================

@dataclass(slots=True)
class SpotScore:
    spot: tuple[float, float]
    score: float
    coverage: float
    results: dict[str, ProbeResult]
    tags: tuple[str, ...] = ()  # e.g. ("book",), ("cov1",): the coverage-best candidate


@dataclass(slots=True)
class StageScores:
    """Every scored spot of one (map, side, tower, stage, targeting), best first."""

    map_name: str
    side: str
    tower: str
    seq: tuple[int, ...]
    targeting: str | None
    probes: tuple[str, ...]
    baselines: dict[str, ProbeResult]
    spots: list[SpotScore] = field(default_factory=list)
    forks: int = 0
    ticks: int = 0

    @property
    def best(self) -> SpotScore:
        return self.spots[0]

    def find(self, tag: str) -> SpotScore | None:
        return next((s for s in self.spots if tag in s.tags), None)

    def rank_of(self, tag: str) -> int | None:
        """1-based rank of the spot tagged ``tag`` (ties share the better rank)."""
        s = self.find(tag)
        if s is None:
            return None
        return 1 + sum(1 for o in self.spots if o.score > s.score + 1e-12)


def stage_jobs(map_name: str, side: str, tower: str, seq: Sequence[int], spots: Sequence[tuple[float, float]],
               probes: Sequence[str], targeting: str | None = None,
               horizon_s: float = HORIZON_S) -> tuple[list[ProbeJob], list[ProbeJob]]:
    """(baseline jobs, spot jobs) of one stage: one empty-field fork per probe, one fork per (spot, probe)."""
    base = [ProbeJob(map_name, side, None, (), None, p, None, horizon_s) for p in probes]
    jobs = [ProbeJob(map_name, side, tower, tuple(seq), (float(x), float(y)), p, targeting, horizon_s)
            for (x, y) in spots for p in probes]
    return base, jobs


def assemble(map_name: str, side: str, tower: str, seq: Sequence[int], targeting: str | None,
             spots: Sequence[tuple[tuple[float, float], float, tuple[str, ...]]], probes: Sequence[str],
             base_res: Sequence[ProbeResult], spot_res: Sequence[ProbeResult]) -> StageScores:
    """Build the :class:`StageScores` from the results of :func:`stage_jobs` (same order)."""
    baselines = dict(zip(probes, base_res))
    out = StageScores(map_name, side, tower, tuple(seq), targeting, tuple(probes), baselines)
    errs = [r.error for r in list(base_res) + list(spot_res) if r.error]
    if errs:
        raise RuntimeError(f"{map_name}/{side} {tower}{tuple(seq)}: {errs[0]}")
    n = len(probes)
    for i, (spot, cov, tags) in enumerate(spots):
        res = dict(zip(probes, spot_res[i * n:(i + 1) * n]))
        out.spots.append(SpotScore(spot=spot, score=spot_score(res, baselines), coverage=cov, results=res,
                                   tags=tags))
    out.spots.sort(key=lambda s: (-s.score, -s.coverage, s.spot))
    out.forks = len(base_res) + len(spot_res)
    out.ticks = sum(r.ticks for r in list(base_res) + list(spot_res))
    return out


def stage_spots(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int], k: int = DEFAULT_K,
                include: Mapping[str, tuple[float, float]] | None = None, min_sep: float = MIN_SEP_PX,
                ) -> list[tuple[tuple[float, float], float, tuple[str, ...]]]:
    """The candidate list of one stage: [(spot, coverage, tags)], the coverage top-k (the first tagged ``cov1``)
    plus every ``include`` spot (tagged with its name; merged into a candidate at the same centre)."""
    cands = candidates(gd, map_name, side, tower, seq, k, min_sep)
    out = [(p, v, ("cov1",) if i == 0 else ()) for i, (p, v) in enumerate(cands)]
    for tag, p in (include or {}).items():
        p = (float(p[0]), float(p[1]))
        j = next((i for i, (q, _, _) in enumerate(out) if q == p), None)
        if j is not None:
            q, v, tags = out[j]
            out[j] = (q, v, tags + (tag,))
        else:
            out.append((p, coverage_at(gd, map_name, side, tower, seq, p), (tag,)))
    return out


def score_spots(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int] = (),
                targeting: str | None = None, k: int = DEFAULT_K,
                include: Mapping[str, tuple[float, float]] | None = None,
                spots: Sequence[tuple[float, float]] | None = None, probes: Sequence[str] | None = None,
                workers: int = 1, horizon_s: float = HORIZON_S) -> StageScores:
    """Score the candidate spots of ``tower`` at stage ``seq`` on (map, side): the coverage top-``k`` plus
    ``include`` (or exactly ``spots`` when given) against the stage's probes. Best spot first."""
    pr = stage_probes(seq, probes)
    if spots is not None:
        cand = [((float(x), float(y)), coverage_at(gd, map_name, side, tower, seq, (x, y)), ()) for x, y in spots]
    else:
        cand = stage_spots(gd, map_name, side, tower, seq, k, include)
    base, jobs = stage_jobs(map_name, side, tower, seq, [c[0] for c in cand], pr, targeting, horizon_s)
    res = run_jobs(gd, base + jobs, workers)
    return assemble(map_name, side, tower, seq, targeting, cand, pr, res[:len(base)], res[len(base):])


# =====================================================================================================
# the comparison (book spot vs best simulated spot)
# =====================================================================================================

#: the towers compared and the stage after the line's first upgrade (the meta loadout's defence towers; Dart and
#: Tack from the ``easy`` loadout, whose spots are not in the book: their reference is the coverage-best centre)
COMPARE_TOWERS: dict[str, tuple[int, ...]] = {
    "Bloonchipper": (0,),       # meta: chip1 0-0, then path 1 at round 3
    "MonkeyApprentice": (1,),   # meta: wiz1 0-0, then path 2 at round 1
    "DartMonkey": (1,),         # easy: dart1, then path 2 at round 2
    "TackTower": (0,),          # easy: tack1, then path 1 at round 3
}


def first_upgrade(strategy: str, tower: str) -> tuple[int, ...] | None:
    """The first upgrade path the strategy buys on its first ``tower`` (as a one-step sequence)."""
    from bloonsim.players.scripted import load_strategy

    cfg = load_strategy(strategy)
    ref = next((s.ref for s in cfg.build if s.kind == "place" and s.tower == tower), None)
    if ref is None:
        return None
    up = next((s for s in cfg.build if s.kind == "upgrade" and s.ref == ref), None)
    return (int(up.path),) if up is not None else None


def compare(gd: "GameData", maps: Sequence[str], towers: Mapping[str, tuple[int, ...]] = COMPARE_TOWERS,
            k: int = DEFAULT_K, workers: int = 4, log: Any = print) -> dict[str, Any]:
    """Book spot (first spot of the tower type; the coverage-best centre for towers without book spots) vs the best
    simulated spot, at 0-0 and at the first upgrade, on both sides of ``maps``. One pool for all forks."""
    from bloonsim.maps_ai.book import load_book, side_spots

    book = load_book()
    plan: list[tuple[str, str, str, tuple[int, ...], list, tuple[str, ...]]] = []
    for m in maps:
        for side in ("left", "right"):
            bs = side_spots(book, m, side)
            for tower, up in towers.items():
                for seq in ((), tuple(up)):
                    inc = {"book": bs[tower][0]} if bs.get(tower) else {}
                    cand = stage_spots(gd, m, side, tower, seq, k, inc)
                    plan.append((m, side, tower, seq, cand, stage_probes(seq)))
    # baselines once per (map, side, probe)
    base_keys = sorted({(m, s, p) for m, s, _, _, _, pr in plan for p in pr})
    base_jobs = [ProbeJob(m, s, None, (), None, p) for m, s, p in base_keys]
    jobs: list[ProbeJob] = []
    for m, side, tower, seq, cand, pr in plan:
        jobs += stage_jobs(m, side, tower, seq, [c[0] for c in cand], pr)[1]
    log(f"simscore compare: {len(plan)} stages, {len(base_jobs)} baseline + {len(jobs)} spot forks, "
        f"{workers} workers")
    t0 = time.perf_counter()
    res = run_jobs(gd, base_jobs + jobs, workers)
    wall = time.perf_counter() - t0
    base = dict(zip(base_keys, res[:len(base_jobs)]))
    spot_res = res[len(base_jobs):]
    out_rows = []
    pos = 0
    for m, side, tower, seq, cand, pr in plan:
        n = len(cand) * len(pr)
        st = assemble(m, side, tower, seq, None, cand, pr, [base[(m, side, p)] for p in pr], spot_res[pos:pos + n])
        pos += n
        ref_tag = "book" if st.find("book") is not None else "cov1"
        ref = st.find(ref_tag)
        best = st.best
        out_rows.append({
            "map": m, "side": side, "tower": tower, "seq": list(seq), "ref": ref_tag,
            "ref_spot": list(ref.spot), "ref_score": round(ref.score, 5), "ref_rank": st.rank_of(ref_tag),
            "ref_coverage": round(ref.coverage, 2),
            "best_spot": list(best.spot), "best_score": round(best.score, 5), "best_coverage": round(best.coverage, 2),
            "cov1_rank": st.rank_of("cov1"), "n_spots": len(st.spots),
            "dist": round(math.hypot(best.spot[0] - ref.spot[0], best.spot[1] - ref.spot[1]), 1),
            "probes": list(pr),
            # (lives lost, pops, clear ticks) per probe for the reference and the best spot
            "ref_probes": {n: [r.lives_lost, r.pops, r.clear_ticks] for n, r in ref.results.items()},
            "best_probes": {n: [r.lives_lost, r.pops, r.clear_ticks] for n, r in best.results.items()},
            # every candidate, best first: [x, y, score, coverage, tags]
            "spots": [[s.spot[0], s.spot[1], round(s.score, 4), round(s.coverage, 1), ",".join(s.tags)]
                      for s in st.spots],
        })
    ticks = sum(r.ticks for r in res)
    return {"version": 1, "fingerprint": gd.fingerprint, "k": k, "min_sep": MIN_SEP_PX,
            "weights": {"held": W_HELD, "clear": W_CLEAR, **{n: p.weight for n, p in PROBES.items()}},
            "probes": {n: asdict(p) for n, p in PROBES.items()},
            "baselines": {f"{m}/{s}/{p}": {"lives_lost": r.lives_lost, "rbe_sent": r.rbe_sent,
                                           "clear_ticks": r.clear_ticks} for (m, s, p), r in base.items()},
            "forks": len(res), "ticks": ticks, "wall_s": round(wall, 1), "workers": workers, "rows": out_rows}


def sim_picks(gd: "GameData", maps: Sequence[str], towers: Mapping[str, Sequence[tuple[int, ...]]],
              book: Mapping[str, Any] | None = None, k: int = DEFAULT_K, workers: int = 4,
              log: Any = print) -> dict[str, dict[str, dict[str, dict[str, Any]]]]:
    """The best simulated first spot of each tower on both sides of ``maps``, scored over all its ``stages``
    (summed): candidates = the union of every stage's coverage top-``k`` and the tower's first ``book`` spot.
    Returns ``{map: {side: {tower: {"spot", "score", "book_spot", "book_score"}}}}``."""
    from bloonsim.maps_ai.book import side_spots

    plan = []
    for m in maps:
        for side in ("left", "right"):
            bs = side_spots(book, m, side) if book is not None else {}
            for tower, stages in towers.items():
                union: dict[tuple[float, float], tuple[str, ...]] = {}
                for seq in stages:
                    for p, _ in candidates(gd, m, side, tower, seq, k):
                        union.setdefault(p, ())
                bspot = (float(bs[tower][0][0]), float(bs[tower][0][1])) if bs.get(tower) else None
                if bspot is not None:
                    union[bspot] = union.get(bspot, ()) + ("book",)
                spots = sorted(union)
                for seq in stages:
                    pr = stage_probes(seq)
                    plan.append((m, side, tower, tuple(seq), spots, pr, bspot))
    base_keys = sorted({(m, s, p) for m, s, _, _, _, pr, _ in plan for p in pr})
    jobs = [ProbeJob(m, s, None, (), None, p) for m, s, p in base_keys]
    for m, side, tower, seq, spots, pr, _ in plan:
        jobs += stage_jobs(m, side, tower, seq, spots, pr)[1]
    log(f"simscore picks: {len(plan)} stages, {len(jobs)} forks, {workers} workers")
    res = run_jobs(gd, jobs, workers)
    base = dict(zip(base_keys, res[:len(base_keys)]))
    pos = len(base_keys)
    total: dict[tuple[str, str, str], dict[tuple[float, float], float]] = {}
    bspots: dict[tuple[str, str, str], tuple[float, float] | None] = {}
    for m, side, tower, seq, spots, pr, bspot in plan:
        n = len(spots) * len(pr)
        st = assemble(m, side, tower, seq, None, [(p, 0.0, ()) for p in spots], pr,
                      [base[(m, side, p)] for p in pr], res[pos:pos + n])
        pos += n
        acc = total.setdefault((m, side, tower), {})
        for s in st.spots:
            acc[s.spot] = acc.get(s.spot, 0.0) + s.score
        bspots[(m, side, tower)] = bspot
    out: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
    for (m, side, tower), acc in total.items():
        ranked = sorted(acc, key=lambda p: (-acc[p], p))
        best = ranked[0]
        bspot = bspots[(m, side, tower)]
        out.setdefault(m, {}).setdefault(side, {})[tower] = {
            "spot": [best[0], best[1]], "score": round(acc[best], 5),
            "book_spot": list(bspot) if bspot is not None else None,
            "book_score": round(acc[bspot], 5) if bspot is not None else None,
            "ranked": [[p[0], p[1], round(acc[p], 5)] for p in ranked]}
    return out


def write_summary(path: str, summary: Mapping[str, Any]) -> None:
    """The :func:`compare` summary as JSON: one line per header key, per baseline and per row."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    lines = ["{"]
    for k, v in summary.items():
        if k in ("rows", "baselines"):
            continue
        lines.append(f"  {json.dumps(k)}: {json.dumps(v)},")
    lines.append('  "baselines": {')
    items = list(summary["baselines"].items())
    lines += [f"    {json.dumps(k)}: {json.dumps(v)}" + ("," if i < len(items) - 1 else "")
              for i, (k, v) in enumerate(items)]
    lines.append("  },")
    lines.append('  "rows": [')
    rows = summary["rows"]
    lines += [f"    {json.dumps(r)}" + ("," if i < len(rows) - 1 else "") for i, r in enumerate(rows)]
    lines += ["  ]", "}"]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def markdown_table(summary: Mapping[str, Any]) -> str:
    """The per-row table and the per-tower aggregate of a :func:`compare` summary."""
    L = ["| map | side | tower | stage | ref | ref score | ref rank | best score | gain | dist px | cov-best rank |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in summary["rows"]:
        stage = "0-0" if not r["seq"] else f"{r['seq'].count(0)}-{r['seq'].count(1)}"
        L.append(f"| {r['map']} | {r['side']} | {r['tower']} | {stage} | {r['ref']} | {r['ref_score']:.3f} | "
                 f"{r['ref_rank']}/{r['n_spots']} | {r['best_score']:.3f} | {r['best_score'] - r['ref_score']:+.3f} | "
                 f"{r['dist']:.0f} | {r['cov1_rank']} |")
    L += ["", f"| tower | stage | rows | ref not best | ref behind by > {ROUGHNESS:g} | mean gain | max gain | "
              "mean dist px |", "|---|---|---|---|---|---|---|---|"]
    agg: dict[tuple[str, str], list[dict]] = {}
    for r in summary["rows"]:
        stage = "0-0" if not r["seq"] else "first upgrade"
        agg.setdefault((r["tower"], stage), []).append(r)
    for (t, stage), rows in agg.items():
        gains = [x["best_score"] - x["ref_score"] for x in rows]
        notbest = sum(1 for x in rows if x["ref_rank"] > 1)
        clear = sum(1 for g in gains if g > ROUGHNESS)
        L.append(f"| {t} | {stage} | {len(rows)} | {notbest} | {clear} | {sum(gains) / len(gains):+.3f} | "
                 f"{max(gains):+.3f} | {sum(x['dist'] for x in rows) / len(rows):.0f} |")
    return "\n".join(L)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    from bloonsim.data.gamedata import load_game_data

    ap = argparse.ArgumentParser(prog="python -m bloonsim.maps_ai.simscore", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare", help="book spot vs best simulated spot (summary JSON + markdown table)")
    c.add_argument("--maps", default="park,the_rift,offside,shipwreck,hydro_dam")
    c.add_argument("--towers", default=",".join(COMPARE_TOWERS))
    c.add_argument("--k", type=int, default=DEFAULT_K)
    c.add_argument("--workers", type=int, default=4)
    c.add_argument("--out", default="", help="summary JSON path")
    c.add_argument("--md", default="", help="write the markdown table here")
    s = sub.add_parser("score", help="score one stage's candidates and print them")
    s.add_argument("map_name")
    s.add_argument("side")
    s.add_argument("tower")
    s.add_argument("--seq", default="", help="upgrade paths in purchase order, e.g. 01")
    s.add_argument("--targeting", default=None)
    s.add_argument("--k", type=int, default=DEFAULT_K)
    s.add_argument("--workers", type=int, default=1)
    a = ap.parse_args(list(sys.argv[1:] if argv is None else argv))
    gd = load_game_data()
    if a.cmd == "score":
        t0 = time.perf_counter()
        st = score_spots(gd, a.map_name, a.side, a.tower, tuple(int(ch) for ch in a.seq), a.targeting, a.k,
                         workers=a.workers)
        print(f"{st.forks} forks, {st.ticks} ticks, {time.perf_counter() - t0:.1f} s")
        for i, sp in enumerate(st.spots):
            pr = " ".join(f"{n}:{r.lives_lost}/{r.clear_ticks}" for n, r in sp.results.items())
            print(f"{i + 1:2d} {sp.spot} score {sp.score:.4f} cov {sp.coverage:.1f} {sp.tags} {pr}")
        print(f"baselines: " + " ".join(f"{n}:{r.lives_lost}/{r.clear_ticks}" for n, r in st.baselines.items()))
        return 0
    towers = {t: COMPARE_TOWERS.get(t) or first_upgrade("meta", t) or first_upgrade("easy", t) or ()
              for t in a.towers.split(",") if t}
    summary = compare(gd, [m for m in a.maps.split(",") if m], towers, a.k, a.workers)
    md = markdown_table(summary)
    print(md)
    print(f"forks {summary['forks']}, ticks {summary['ticks']}, wall {summary['wall_s']} s, workers {a.workers}")
    if a.out:
        write_summary(a.out, summary)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write(md + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Simulated-damage spot scores: the line's towers on a field against fixed probe sends, on the real engine.  [MAPS]

``spots.py`` scores a centre by how much track its range circle covers. That cannot see what decides a placement in
high-level play: a dart or a magic bolt that flies along a straight run of track pierces several bloons in a line,
a projectile that crosses the track perpendicularly hits one; a Glue / Ice zone in front of the damage, a Mortar or
Dartling aim point, a Spike Factory or Buccaneer footprint on the track direction. This module forks the full-tick
C++ engine (``bloonsim.fast.rollout.Rollout``, strict native: a tick that would need the Python engine raises), so
all of that comes out of the real projectile code with no extra modelling.

**One probe fork** (:func:`run_probe`): a fresh match state built by ``match.scenario.build_state`` with

* the defender (player 0) on the requested map side: the line's earlier towers (``standing``: type, centre, upgrade
  sequence, targeting) and one tower of the requested type at ``spot`` with the upgrade sequence ``seq`` and
  ``targeting`` (None = the tower's default); lives 10^6 (leaks never end the fork), no cash;
* **sent probes**: no natural waves (both fields at the probe's round with the round already "completed", so no next
  round is scheduled while the weapons' round-in-progress flag stays set); the attacker (player 1) buys the sends
  in order with unlimited cash, each as soon as the receiver's queue mirror has a free slot (``queued_against`` <
  5) and ``gap_s`` after the previous one; a ``queue_full`` race is retried on the next tick. Cleared = every send
  bought and nothing sent queued, in flight or alive on the defender's field;
* **natural probes**: the probe round's natural waves (``rounds.start_round``) on the defender's field, walking the
  natural routes with the map's spawn pattern; the attacker's field gets none. The next round never starts: the
  round-start failsafe timer is removed and a never-finishing dummy wave keeps the round from completing (so no
  completion path schedules one). Cleared = the round's spawn window is over and the field is empty
  (``Sim.n_bloons``);
* the fork ends when cleared or at ``horizon_s``.

Measured per fork (:class:`ProbeResult`): lives lost, RBE sent, RBE leaked, pops, bloons leaked, ticks to the clear.

**Probes** (:data:`PROBES`): the threat classes the rush lattice (``decision/rushes.py``) orders its plans by, as
fixed compositions of the send catalogue, plus two natural rounds:

==============  =====  ===========================================================================  ======
probe           round  sends (catalogue keys, purchase order)                                       weight
==============  =====  ===========================================================================  ======
eco_grouped     8      4 RedGroup1, 4 BlueGroup1, 2 GreenGroup1 (dense eco stream, RBE 110)         1.0
eco_spaced      8      4 BlueSpaced1, 3 PinkSpaced1 (spaced eco stream, RBE 93)                     1.0
rush_ceramic    18     4 CeramicGroup1, 3 RainbowGroup1 (grouped ceramic + rainbow rush, RBE 839)   0.5
moab            20     1 MOABGroup1 (only for stages with >= ``MOAB_MIN_TIERS`` tiers)              0.5
camo            12     4 RedGroup1+c, 4 BlueGroup1+c, 2 GreenGroup1+c (camo unlocks after round 8)  0.5
lead            12     4 LeadSpaced1 (:data:`TOWER_PROBES`)                                         0.5
natural_r8      8      the round's natural waves (RBE 91 on park)                                   1.0
natural_r16     16     the round's natural waves (20 zebras on park, RBE 460)                       0.5
rush_regrow     18     3 RainbowGroup1+r (opt-in, not in :data:`DEFAULT_PROBES`)                    0.0
==============  =====  ===========================================================================  ======

Camo / lead probes join the stages of the towers listed in :data:`TOWER_PROBES` (Wizard: camo and lead, Ninja:
camo, Chipper: lead). A probe whose outcome (lives lost, clear ticks) is the same at every scored spot of a stage
carries no information about the spot (e.g. a tower that cannot see camo) and is dropped from that stage's score
(``StageScores.dropped``). The regrow rainbow rush is opt-in: one tower that pops part of a regrow rainbow lets each
child regrow to the parent's type, so a lone early tower makes the probe leak *more* than the empty field (a 0-1
Dart: 950-1200 lives by spot against 839).

**Score** (:func:`spot_score`, AI tuning: :data:`W_HELD`, :data:`W_CLEAR`, :data:`NATURAL_SHARE`): per probe p,
against the same probe on the empty field (``baseline``, no tower at all: everything leaks)::

    held_p  = 1 - lives_lost_p / lives_lost_empty_p                       (share of the threat stopped, 0..1)
    clear_p = 1 - clear_ticks_p / clear_ticks_empty_p   if lives_lost_p == 0 else 0   (how fast it was cleared)
    part    = sum_p w_p * (W_HELD * held_p + W_CLEAR * clear_p) / sum_p w_p     over the sent / the natural probes
    score   = (1 - NATURAL_SHARE) * part_sent + NATURAL_SHARE * part_natural     (0 .. W_HELD + W_CLEAR)

``NATURAL_SHARE`` = 0.5 is the book's ``sent_share`` (``spots.ScoreParams``): sends and natural waves count the same,
so a map whose natural route walks the track the other way (park) is scored in both directions.

**Candidates** (:func:`grid_candidates`): every legal centre on an 8 px grid that overlaps no standing tower, thinned
so no two are closer than 20 px (in coverage order), plus ``include`` spots (the book spot). After the first pass the
best :data:`REFINE_TOP` spots get their 8 px neighbours scored too, and the best :data:`TARGET_TOP` spots (and the
book spot) every targeting mode of :data:`TARGETINGS` the tower allows. A spot's score is its best mode's.

**Lines** (:func:`compare`, :func:`sim_line`): the k-th defence placement of a line (``decision/plans/<map>.json``,
else the meta build) is scored with the line's earlier placements standing, each with the upgrades the build buys
before the k-th place step, so synergy and competition for ground count.

Measured 2026-10-19: no timing noise (a probe started 0-53 ticks later gives bit-identical scores: towers hold fire
until a target appears; :attr:`ProbeJob.offset`), the score surface is smooth to about :data:`ROUGHNESS` (the best
spot vs its neighbours at 4-8 px), a fork costs a few ms.

**Execution**: every fork is an independent job (:class:`ProbeJob`, plain data); :func:`run_jobs` runs them inline
or on a ``spawn`` process pool, results in job order, so scores do not depend on the worker count.

CLI::

    python -m bloonsim.maps_ai.simscore compare [--maps park,...] [--steps 4] [--workers 4] [--out summary.json]
    python -m bloonsim.maps_ai.simscore score MAP SIDE TOWER [--seq 01] [--targeting First]
"""

from __future__ import annotations

import json
import math
import os
import sys
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

import numpy as np

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

#: the defender's lives in a probe fork (leaks never end it)
PROBE_LIVES = 10 ** 6
#: attacker cash in a probe fork (every send is affordable)
PROBE_CASH = 1.0e8
#: ticks between "cleared" checks once every send is bought / once the natural spawn window is over
CHECK_TICKS = 6
#: default horizon of a probe fork (seconds)
HORIZON_S = 120.0
SEED = 1
DEFENDER, ATTACKER = 0, 1
#: score weights (AI tuning; module docstring)
W_HELD = 1.0
W_CLEAR = 0.25
NATURAL_SHARE = 0.5
#: the MOAB probe joins a stage's probe set from this many bought tiers on
MOAB_MIN_TIERS = 3
#: candidates: grid pitch and minimum distance (px) between two candidates
GRID_PX = 8
MIN_SEP_PX = 20.0
#: second pass: the best spots whose 8 px neighbours are scored too, and the best spots searched over targeting
REFINE_TOP = 3
TARGET_TOP = 6
TARGETINGS: tuple[str, ...] = ("First", "Last", "Strong", "Close")
#: the defence placements of a line scored in sequence (chip1, wiz1, wiz2, wiz3 for the meta build)
LINE_STEPS = 4
#: score differences below this are within the local roughness of the score surface (measured 2026-10-19: the best
#: spot of a compare row beats its legal neighbours at +-4 / +-8 px by 0.008 in the median, 0.031 at p90)
ROUGHNESS = 0.03

Stand = tuple  # (tower, x, y, upgrade seq, targeting or None)


@dataclass(frozen=True, slots=True)
class Probe:
    """A fixed send composition (catalogue keys in purchase order) at a calendar round, or (``natural``) the
    round's natural waves."""

    name: str
    round: int
    sends: tuple[str, ...] = ()
    gap_s: float = 0.0
    weight: float = 1.0
    moab: bool = False  # only for MOAB-capable stages
    natural: bool = False


def _rep(*parts: tuple[str, int]) -> tuple[str, ...]:
    return tuple(k for k, n in parts for _ in range(n))


PROBES: dict[str, Probe] = {
    "eco_grouped": Probe("eco_grouped", 8, _rep(("RedGroup1", 4), ("BlueGroup1", 4), ("GreenGroup1", 2)),
                         weight=1.0),
    "eco_spaced": Probe("eco_spaced", 8, _rep(("BlueSpaced1", 4), ("PinkSpaced1", 3)), weight=1.0),
    "rush_ceramic": Probe("rush_ceramic", 18, _rep(("CeramicGroup1", 4), ("RainbowGroup1", 3)), weight=0.5),
    "moab": Probe("moab", 20, _rep(("MOABGroup1", 1),), weight=0.5, moab=True),
    "camo": Probe("camo", 12, _rep(("RedGroup1+c", 4), ("BlueGroup1+c", 4), ("GreenGroup1+c", 2)), weight=0.5),
    "lead": Probe("lead", 12, _rep(("LeadSpaced1", 4),), weight=0.5),
    "natural_r8": Probe("natural_r8", 8, weight=1.0, natural=True),
    "natural_r16": Probe("natural_r16", 16, weight=0.5, natural=True),
    # opt-in (weight 0, not in the default set): a single tower that pops part of a regrow rainbow lets every child
    # regrow, so it leaks MORE than the empty field; in isolation that rewards spots where the tower barely touches it
    "rush_regrow": Probe("rush_regrow", 18, _rep(("RainbowGroup1+r", 3),), weight=0.0),
}
#: the probes every stage is scored on (``rush_regrow`` is opt-in; camo / lead per tower: :data:`TOWER_PROBES`)
DEFAULT_PROBES: tuple[str, ...] = ("eco_grouped", "eco_spaced", "rush_ceramic", "moab", "natural_r8", "natural_r16")
#: extra probes for the towers whose placement against camo / lead matters
TOWER_PROBES: dict[str, tuple[str, ...]] = {"MonkeyApprentice": ("camo", "lead"), "NinjaMonkey": ("camo",),
                                            "Bloonchipper": ("lead",)}


def stage_probes(seq: Sequence[int], probes: Iterable[str] | None = None, tower: str | None = None
                 ) -> tuple[str, ...]:
    """The probe names of a stage: ``probes`` (default :data:`DEFAULT_PROBES` plus the tower's
    :data:`TOWER_PROBES`), the MOAB probe only from ``MOAB_MIN_TIERS`` bought tiers."""
    names = list(probes) if probes is not None else list(DEFAULT_PROBES) + list(TOWER_PROBES.get(tower or "", ()))
    return tuple(n for n in names if not PROBES[n].moab or len(seq) >= MOAB_MIN_TIERS)


# =====================================================================================================
# one probe fork
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class ProbeJob:
    """One fork: ``tower`` at ``spot`` (None = no new tower) with ``standing`` towers, against ``probe``."""

    map_name: str
    side: str
    tower: str | None
    seq: tuple[int, ...]
    spot: tuple[float, float] | None
    probe: str
    targeting: str | None = None
    standing: tuple[Stand, ...] = ()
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
    clear_ticks: int  # first purchase (natural: probe start) -> cleared, or -> horizon when not cleared
    cleared: bool
    bought: int
    rejected: int
    ticks: int  # ticks simulated
    error: str = ""


def probe_state(gd: "GameData", job: ProbeJob) -> "MatchState":
    """The fork's start state (module docstring)."""
    from bloonsim.engine.spawning import WaveRuntime
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    probe = PROBES[job.probe]
    other = "right" if job.side == "left" else "left"
    types = sorted({s[0] for s in job.standing} | ({job.tower} if job.tower else set())) or ["DartMonkey"]
    cfg = MatchConfig(map_name=job.map_name, map_sides=(job.side, other), seed=int(job.seed), core="cpp_full",
                      loadouts=(Loadout(tuple(types)), Loadout(tuple(types))))
    towers = [TowerSpec(t, float(x), float(y), tuple(seq), targ) for t, x, y, seq, targ in job.standing]
    if job.tower is not None and job.spot is not None:
        towers.append(TowerSpec(job.tower, float(job.spot[0]), float(job.spot[1]), tuple(job.seq), job.targeting))
    ms = build_state(Scenario(config=cfg, round=int(probe.round), time_into_round=0.0,
                              natural_waves="from_round" if probe.natural else "none",
                              players=(PlayerSpec(cash=0.0, income=0.0, lives=PROBE_LIVES, towers=tuple(towers)),
                                       PlayerSpec(cash=PROBE_CASH, income=0.0, lives=PROBE_LIVES))), gd)
    if probe.natural:
        ms.round.timers = []  # the round-start failsafe would start the next round
        waves = ms.sides[DEFENDER].spawner.natural_waves
        bloon = waves[0].bloon if waves else "Red"
        for i, sd in enumerate(ms.sides):  # a dummy wave that never spawns: the round never completes
            dummy = WaveRuntime(bloon=bloon, remaining_count=1, interval=1.0e9, timer=-1.0e9)
            sd.spawner.natural_waves = (list(sd.spawner.natural_waves) if i == DEFENDER else []) + [dummy]
    else:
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
    from bloonsim.fast import NativeRequired
    from bloonsim.fast.rollout import Rollout

    probe = PROBES[job.probe]
    ms = probe_state(gd, job)
    if probe.natural:
        waves = ms.sides[DEFENDER].spawner.natural_waves[:-1]  # the last one is the dummy
        rbe = int(sum(int(gd.bloons[w.bloon].rbe) * int(w.remaining_count) for w in waves))
        window = int(math.ceil(float(ms.sides[DEFENDER].round.spawn_window) * 60.0)) + 1
    r = Rollout(ms, gd, copy=False, require_native=True)
    try:
        if probe.natural:
            out = _drive_natural(r, job, window)
        else:
            out = _drive_sends(gd, r, job, probe)
            rbe = out.pop("rbe")
        error = f"{out['rejected']} probe sends rejected" if out["rejected"] else ""  # e.g. a modifier not unlocked
    except NativeRequired as e:
        out = {"cleared_at": None, "t0": r.tick, "bought": 0, "rejected": 0, "start": r.tick}
        error = f"NativeRequired: {e}"
    st = r.state.sides[DEFENDER].stats
    end = out["cleared_at"] if out["cleared_at"] is not None else r.tick
    return ProbeResult(lives_lost=int(PROBE_LIVES - r.lives(DEFENDER)), rbe_sent=int(rbe),
                       rbe_leaked=int(st.get("leaked_rbe", 0)), pops=int(st.get("pops", 0)),
                       leaks=int(st.get("leaks", 0)), clear_ticks=int(end - out["t0"]),
                       cleared=out["cleared_at"] is not None, bought=out["bought"], rejected=out["rejected"],
                       ticks=int(r.tick - out["start"]), error=error)


def _drive_natural(r: Any, job: ProbeJob, window: int) -> dict[str, Any]:
    start = r.tick
    end = start + int(round(job.horizon_s * 60))
    if window > 1:
        r.step(min(window, end - start))
    cleared_at = None
    while r.tick < end:
        if r._sim.n_bloons(DEFENDER) == 0:  # strict native: the Sim is live
            cleared_at = r.tick
            break
        r.step(CHECK_TICKS)
    return {"cleared_at": cleared_at, "t0": start, "bought": 0, "rejected": 0, "start": start}


def _drive_sends(gd: "GameData", r: Any, job: ProbeJob, probe: Probe) -> dict[str, Any]:
    from bloonsim.constants import SEND_QUEUE_SIZE
    from bloonsim.match.actions import SendBloons

    variants = _sends(gd, probe)
    d, a = DEFENDER, ATTACKER
    start = r.tick
    end = start + int(round(job.horizon_s * 60))
    gap = int(round(probe.gap_s * 60))
    if job.offset > 0:
        r.step(int(job.offset))
    end += int(job.offset)
    i = 0  # next send to buy
    waiting: int | None = None  # seq of the submitted, unanswered purchase
    last_buy: int | None = None
    first_buy: int | None = None
    bought = rejected = 0
    cleared_at: int | None = None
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
    t0 = first_buy if first_buy is not None else start + int(job.offset)
    return {"cleared_at": cleared_at, "t0": t0, "bought": bought, "rejected": rejected, "start": start,
            "rbe": int(sum(int(v.rbe) for v in variants))}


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


def spot_score(results: Mapping[str, ProbeResult], baselines: Mapping[str, ProbeResult],
               drop: Iterable[str] = ()) -> float:
    """The scalar score of one spot over its probes (module docstring); ``drop``: probes left out."""
    skip = set(drop)
    parts = {False: [0.0, 0.0], True: [0.0, 0.0]}
    for name, res in results.items():
        if name in skip:
            continue
        p = PROBES[name]
        held, clear = probe_terms(res, baselines[name])
        acc = parts[p.natural]
        acc[0] += p.weight * (W_HELD * held + W_CLEAR * clear)
        acc[1] += p.weight
    sent = parts[False][0] / parts[False][1] if parts[False][1] > 0 else None
    nat = parts[True][0] / parts[True][1] if parts[True][1] > 0 else None
    if sent is None and nat is None:
        return 0.0
    if sent is None or nat is None:
        return sent if nat is None else nat  # type: ignore[return-value]
    return (1.0 - NATURAL_SHARE) * sent + NATURAL_SHARE * nat


def uninformative(results: Sequence[Mapping[str, ProbeResult]], probes: Sequence[str]) -> tuple[str, ...]:
    """Probes whose (lives lost, clear ticks, cleared) is the same at every scored spot (nothing to rank by)."""
    if len(results) < 2:
        return ()
    return tuple(p for p in probes
                 if len({(r[p].lives_lost, r[p].clear_ticks, r[p].cleared) for r in results}) == 1)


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


def coverage_at(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int],
                spot: tuple[float, float], params: Any = None) -> float:
    from bloonsim.maps_ai.spots import spot_field

    f = spot_field(gd, map_name, side)
    s = coverage_map(gd, map_name, side, tower, seq, params)
    iy, ix = f.index_of(*spot)
    iy = min(max(iy, 0), s.shape[0] - 1)
    ix = min(max(ix, 0), s.shape[1] - 1)
    return float(s[iy, ix])


def free_mask(gd: "GameData", map_name: str, side: str, tower: str,
              occupied: Sequence[tuple[str, tuple[float, float]]] = ()) -> np.ndarray:
    """Legal centres of ``tower`` that overlap none of the ``occupied`` (tower, centre) (own towers only)."""
    from bloonsim.maps_ai.layout import overlap_grid
    from bloonsim.maps_ai.spots import spot_field, tower_footprint

    f = spot_field(gd, map_name, side)
    ok = f.legal(tower).copy()
    if occupied:
        X = f.points[:, 0].reshape(f.shape)
        Y = f.points[:, 1].reshape(f.shape)
        fp = tower_footprint(gd, tower)
        for t, p in occupied:
            ok &= ~overlap_grid(X, Y, fp, tower_footprint(gd, t), (float(p[0]), float(p[1])))
    return ok


def grid_candidates(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int] = (),
                    occupied: Sequence[tuple[str, tuple[float, float]]] = (), grid_px: int = GRID_PX,
                    min_sep: float = MIN_SEP_PX, k: int | None = None,
                    params: Any = None) -> list[tuple[tuple[float, float], float]]:
    """Every free legal centre on a ``grid_px`` grid, in coverage order, no two closer than ``min_sep`` px (at most
    ``k``): [(spot, coverage score)]. The first one is the coverage-best free centre."""
    from bloonsim.maps_ai.spots import spot_field

    f = spot_field(gd, map_name, side)
    s = np.where(free_mask(gd, map_name, side, tower, occupied), coverage_map(gd, map_name, side, tower, seq, params),
                 -np.inf)
    stride = max(1, int(grid_px) // f.grid_step)
    sub = np.full(s.shape, -np.inf)
    sub[::stride, ::stride] = s[::stride, ::stride]
    flat = sub.ravel()
    order = np.argsort(-flat, kind="stable")
    out: list[tuple[tuple[float, float], float]] = []
    for idx in order:
        v = float(flat[idx])
        if not math.isfinite(v) or (k is not None and len(out) >= k):
            break
        iy, ix = divmod(int(idx), s.shape[1])
        p = f.point(iy, ix)
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= min_sep for q, _ in out):
            out.append((p, v))
    return out


#: backwards-compatible name (v1: the coverage top-k at 2 px, now the 8 px grid with k)
def candidates(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int] = (), k: int = 12,
               min_sep: float = MIN_SEP_PX, params: Any = None) -> list[tuple[tuple[float, float], float]]:
    return grid_candidates(gd, map_name, side, tower, seq, (), GRID_PX, min_sep, k, params)


def neighbours(gd: "GameData", map_name: str, side: str, tower: str, spot: tuple[float, float],
               occupied: Sequence[tuple[str, tuple[float, float]]] = (), px: int = GRID_PX
               ) -> list[tuple[float, float]]:
    """The free legal centres at +-``px`` (8 directions) around ``spot``."""
    from bloonsim.maps_ai.spots import spot_field

    f = spot_field(gd, map_name, side)
    ok = free_mask(gd, map_name, side, tower, occupied)
    out = []
    for dx in (-px, 0, px):
        for dy in (-px, 0, px):
            if dx == dy == 0:
                continue
            p = (spot[0] + dx, spot[1] + dy)
            iy, ix = f.index_of(*p)
            if 0 <= iy < ok.shape[0] and 0 <= ix < ok.shape[1] and ok[iy, ix]:
                out.append((float(p[0]), float(p[1])))
    return out


_MODES: dict[tuple[str, tuple[int, ...]], tuple[tuple[str, ...], str]] = {}


def targeting_modes(gd: "GameData", tower: str, seq: Sequence[int]) -> tuple[tuple[str, ...], str]:
    """(the :data:`TARGETINGS` the tower allows at ``seq``, its default mode)."""
    key = (tower, tuple(seq))
    got = _MODES.get(key)
    if got is None:
        from bloonsim.match.match import allowed_target_modes

        p = grid_candidates(gd, "park", "left", tower, seq, k=1)[0][0]
        ms = probe_state(gd, ProbeJob("park", "left", None, (), None, "eco_grouped",
                                      standing=((tower, p[0], p[1], tuple(seq), None),)))
        t = next(t for t in ms.sides[DEFENDER].towers.values() if t.kind == "tower")
        allowed = {str(m) for m in allowed_target_modes(ms, gd, t)}
        got = (tuple(m for m in TARGETINGS if m in allowed), str(t.targeting))
        _MODES[key] = got
    return got


# =====================================================================================================
# the evaluator: tasks (one new tower over its stages) scored in passes, each pass one pool run
# =====================================================================================================

@dataclass(slots=True)
class Task:
    """Score the placements of ``tower`` (stages ``seqs``) on (map, side) with ``standing`` towers. ``include``:
    tagged spots that are always scored (e.g. ``{"book": spot}``)."""

    key: Any
    map_name: str
    side: str
    tower: str
    seqs: tuple[tuple[int, ...], ...]
    standing: tuple[Stand, ...] = ()
    include: dict[str, tuple[float, float]] = field(default_factory=dict)
    spots: tuple[tuple[float, float], ...] | None = None  # exactly these spots (no grid, no refine)
    probes: tuple[str, ...] | None = None
    search_targeting: bool = True


@dataclass(slots=True)
class SpotEval:
    spot: tuple[float, float]
    coverage: float
    tags: tuple[str, ...] = ()
    #: (stage index, mode or None) -> per-probe results
    results: dict[tuple[int, str | None], dict[str, ProbeResult]] = field(default_factory=dict)


@dataclass(slots=True)
class TaskResult:
    task: Task
    probes: list[tuple[str, ...]]  # per stage
    dropped: list[tuple[str, ...]]  # per stage: uninformative probes
    baselines: dict[str, ProbeResult]
    spots: list[SpotEval]
    default_mode: str
    forks: int = 0
    ticks: int = 0

    def stage_score(self, se: SpotEval, i: int, mode: str | None) -> float | None:
        res = se.results.get((i, mode))
        if res is None and mode == self.default_mode:
            res = se.results.get((i, None))
        if res is None:
            return None
        return spot_score(res, self.baselines, self.dropped[i])

    def modes_of(self, se: SpotEval) -> list[str | None]:
        ms = {m for (_, m) in se.results}
        return sorted(ms, key=lambda m: (m is not None, m or ""))

    def best_mode(self, se: SpotEval, stage: int | None = None) -> tuple[str | None, float]:
        """(mode, score) of the spot: one stage, or summed over the stages (``stage`` None)."""
        best: tuple[str | None, float] = (None, -1.0)
        for m in self.modes_of(se):
            idx = range(len(self.task.seqs)) if stage is None else (stage,)
            sc = [self.stage_score(se, i, m) for i in idx]
            if any(s is None for s in sc):
                continue
            tot = float(sum(sc))  # type: ignore[arg-type]
            if tot > best[1] + 1e-12:
                best = (m if m is not None else self.default_mode, tot)
        return best

    def ranked(self, stage: int | None = None) -> list[tuple[SpotEval, str | None, float]]:
        out = [(se, *self.best_mode(se, stage)) for se in self.spots]
        out.sort(key=lambda t: (-t[2], -t[0].coverage, t[0].spot))
        return out

    def find(self, tag: str) -> SpotEval | None:
        return next((s for s in self.spots if tag in s.tags), None)

    def rank_of(self, tag: str, stage: int | None = None) -> int | None:
        se = self.find(tag)
        if se is None:
            return None
        rk = self.ranked(stage)
        sc = next(s for e, _, s in rk if e is se)
        return 1 + sum(1 for _, _, s in rk if s > sc + 1e-12)


class Evaluator:
    """Runs tasks in passes (grid, refine, targeting), one pool run per pass over all tasks; caches the
    empty-field baselines per (map, side, probe)."""

    def __init__(self, gd: "GameData", workers: int = 4, log: Any = None) -> None:
        self.gd = gd
        self.workers = int(workers)
        self.log = log
        self.base: dict[tuple[str, str, str], ProbeResult] = {}
        self.forks = 0
        self.ticks = 0

    def _run(self, jobs: list[ProbeJob]) -> list[ProbeResult]:
        res = run_jobs(self.gd, jobs, self.workers) if jobs else []
        bad = [(j, r.error) for j, r in zip(jobs, res) if r.error]
        if bad:
            raise RuntimeError(f"{bad[0][0]}: {bad[0][1]}")
        self.forks += len(res)
        self.ticks += sum(r.ticks for r in res)
        return res

    def evaluate(self, tasks: Sequence[Task]) -> list[TaskResult]:
        gd = self.gd
        out: list[TaskResult] = []
        for t in tasks:
            probes = [stage_probes(s, t.probes, t.tower) for s in t.seqs]
            occ = [(s[0], (s[1], s[2])) for s in t.standing]
            if t.spots is not None:
                spots = [SpotEval((float(x), float(y)), coverage_at(gd, t.map_name, t.side, t.tower, t.seqs[0], (x, y)))
                         for x, y in t.spots]
            else:
                cands = grid_candidates(gd, t.map_name, t.side, t.tower, t.seqs[0], occ)
                spots = [SpotEval(p, v, ("cov1",) if i == 0 else ()) for i, (p, v) in enumerate(cands)]
            for tag, p in t.include.items():
                p = (float(p[0]), float(p[1]))
                se = next((s for s in spots if s.spot == p), None)
                if se is None:
                    spots.append(SpotEval(p, coverage_at(gd, t.map_name, t.side, t.tower, t.seqs[0], p), (tag,)))
                else:
                    se.tags = se.tags + (tag,)
            modes, default = targeting_modes(gd, t.tower, t.seqs[0])
            out.append(TaskResult(t, probes, [()] * len(t.seqs), {}, spots, default))
        # pass 1: every candidate at the default targeting (and the baselines)
        self._pass(out, [(r, se, None) for r in out for se in r.spots])
        # pass 2: the 8 px neighbours of the best spots
        extra = []
        for r in out:
            if r.task.spots is not None:
                continue
            occ = [(s[0], (s[1], s[2])) for s in r.task.standing]
            have = {s.spot for s in r.spots}
            for se, _, _ in r.ranked()[:REFINE_TOP]:
                for p in neighbours(gd, r.task.map_name, r.task.side, r.task.tower, se.spot, occ):
                    if p not in have:
                        have.add(p)
                        ne = SpotEval(p, coverage_at(gd, r.task.map_name, r.task.side, r.task.tower, r.task.seqs[0],
                                                     p), ("refine",))
                        r.spots.append(ne)
                        extra.append((r, ne, None))
        self._pass(out, extra)
        # pass 3: every allowed targeting mode on the best spots (and the tagged ones)
        extra = []
        for r in out:
            if not r.task.search_targeting:
                continue
            modes, default = targeting_modes(gd, r.task.tower, r.task.seqs[0])
            top = [se for se, _, _ in r.ranked()[:TARGET_TOP]] + [s for s in r.spots if set(s.tags) - {"refine"}]
            seen = set()
            for se in top:
                if id(se) in seen:
                    continue
                seen.add(id(se))
                extra += [(r, se, m) for m in modes if m != default]
        self._pass(out, extra)
        return out

    def _pass(self, results: Sequence[TaskResult], items: Sequence[tuple[TaskResult, SpotEval, str | None]]) -> None:
        jobs: list[ProbeJob] = []
        need_base = sorted({(r.task.map_name, r.task.side, p) for r in results for pr in r.probes for p in pr}
                           - set(self.base))
        base_jobs = [ProbeJob(m, s, None, (), None, p) for m, s, p in need_base]
        slots = []
        for r, se, mode in items:
            for i, seq in enumerate(r.task.seqs):
                for p in r.probes[i]:
                    jobs.append(ProbeJob(r.task.map_name, r.task.side, r.task.tower, tuple(seq), se.spot, p, mode,
                                         r.task.standing))
                    slots.append((se, i, mode, p))
        if self.log:
            self.log(f"  pass: {len(base_jobs)} baseline + {len(jobs)} forks")
        res = self._run(base_jobs + jobs)
        for k, rr in zip(need_base, res[:len(base_jobs)]):
            self.base[k] = rr
        for (se, i, mode, p), rr in zip(slots, res[len(base_jobs):]):
            se.results.setdefault((i, mode), {})[p] = rr
        for r in results:
            r.baselines = {p: self.base[(r.task.map_name, r.task.side, p)] for pr in r.probes for p in pr}
            for i, pr in enumerate(r.probes):
                full = [se.results[(i, None)] for se in r.spots if (i, None) in se.results]
                r.dropped[i] = uninformative(full, pr)


# =====================================================================================================
# single-tower scoring (CLI, tests)
# =====================================================================================================

def score_spots(gd: "GameData", map_name: str, side: str, tower: str, seq: Sequence[int] = (),
                targeting: str | None = None, spots: Sequence[tuple[float, float]] | None = None,
                include: Mapping[str, tuple[float, float]] | None = None, probes: Sequence[str] | None = None,
                standing: Sequence[Stand] = (), workers: int = 1, search_targeting: bool = False) -> "StageScores":
    """Score one stage: exactly ``spots`` (or the grid candidates, refined) at ``targeting`` (or, with
    ``search_targeting``, every mode on the best spots), with ``standing`` towers. Best spot first."""
    ev = Evaluator(gd, workers)
    task = Task("one", map_name, side, tower, (tuple(seq),), tuple(standing), dict(include or {}),
                tuple(spots) if spots is not None else None, tuple(probes) if probes is not None else None,
                search_targeting)
    if targeting is not None and not search_targeting:
        # a fixed mode: run the passes with that mode as the default
        res = _evaluate_fixed_mode(ev, task, targeting)
    else:
        res = ev.evaluate([task])[0]
    st = StageScores.from_task(res, 0)
    st.forks, st.ticks = ev.forks, ev.ticks
    return st


def _evaluate_fixed_mode(ev: Evaluator, task: Task, mode: str) -> TaskResult:
    gd = ev.gd
    probes = [stage_probes(s, task.probes, task.tower) for s in task.seqs]
    occ = [(s[0], (s[1], s[2])) for s in task.standing]
    if task.spots is not None:
        spots = [SpotEval((float(x), float(y)), coverage_at(gd, task.map_name, task.side, task.tower, task.seqs[0],
                                                           (x, y))) for x, y in task.spots]
    else:
        spots = [SpotEval(p, v, ("cov1",) if i == 0 else ())
                 for i, (p, v) in enumerate(grid_candidates(gd, task.map_name, task.side, task.tower, task.seqs[0],
                                                            occ))]
    r = TaskResult(task, probes, [()] * len(task.seqs), {}, spots, mode)
    ev._pass([r], [(r, se, mode) for se in spots])
    for se in spots:  # store the fixed mode's results as the default slot
        for i in range(len(task.seqs)):
            if (i, mode) in se.results:
                se.results[(i, None)] = se.results.pop((i, mode))
    for i, pr in enumerate(probes):
        r.dropped[i] = uninformative([se.results[(i, None)] for se in spots], pr)
    return r


@dataclass(slots=True)
class SpotScore:
    spot: tuple[float, float]
    score: float
    coverage: float
    results: dict[str, ProbeResult]
    tags: tuple[str, ...] = ()
    targeting: str | None = None


@dataclass(slots=True)
class StageScores:
    """Every scored spot of one stage, best first (each at its best targeting mode)."""

    map_name: str
    side: str
    tower: str
    seq: tuple[int, ...]
    probes: tuple[str, ...]
    dropped: tuple[str, ...]
    baselines: dict[str, ProbeResult]
    spots: list[SpotScore] = field(default_factory=list)
    forks: int = 0
    ticks: int = 0

    @classmethod
    def from_task(cls, r: TaskResult, i: int) -> "StageScores":
        t = r.task
        st = cls(t.map_name, t.side, t.tower, tuple(t.seqs[i]), tuple(r.probes[i]), tuple(r.dropped[i]),
                 dict(r.baselines))
        for se, mode, sc in r.ranked(i):
            res = se.results.get((i, mode)) or se.results.get((i, None)) or {}
            st.spots.append(SpotScore(se.spot, sc, se.coverage, dict(res), se.tags, mode))
        return st

    @property
    def best(self) -> SpotScore:
        return self.spots[0]

    def find(self, tag: str) -> SpotScore | None:
        return next((s for s in self.spots if tag in s.tags), None)

    def rank_of(self, tag: str) -> int | None:
        s = self.find(tag)
        if s is None:
            return None
        return 1 + sum(1 for o in self.spots if o.score > s.score + 1e-12)


# =====================================================================================================
# lines
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class LineStep:
    ref: str
    tower: str
    index: int  # position in the build order
    type_k: int  # k-th place step of this tower type
    book_slot: int | None
    first_upgrade: tuple[int, ...]  # () when the build buys none


def _g(step: Any, name: str, default: Any = None) -> Any:
    return step.get(name, default) if isinstance(step, Mapping) else getattr(step, name, default)


def line_steps(build: Sequence[Any], economy: Sequence[str] = ("BananaFarm",)) -> list[LineStep]:
    """The defence place steps of a build order, in order."""
    out, count = [], {}
    for i, s in enumerate(build):
        if _g(s, "kind") != "place":
            continue
        t = _g(s, "tower")
        k = count.get(t, 0)
        count[t] = k + 1
        if t in economy or _g(s, "spot", "coverage") == "farm":
            continue
        ref = _g(s, "ref")
        up = next((int(_g(u, "path")) for u in build[i + 1:] if _g(u, "kind") == "upgrade" and _g(u, "ref") == ref),
                  None)
        out.append(LineStep(ref, t, i, k, _g(s, "book_slot"), (up,) if up is not None else ()))
    return out


def standing_at(build: Sequence[Any], index: int, spots: Mapping[str, tuple[float, float]],
                modes: Mapping[str, str | None] | None = None) -> tuple[Stand, ...]:
    """The towers standing when build step ``index`` is bought: every earlier place step with a spot in ``spots``,
    with the upgrades the build buys on it before ``index``."""
    seqs: dict[str, list[int]] = {}
    types: dict[str, str] = {}
    for s in build[:index]:
        ref = _g(s, "ref")
        if _g(s, "kind") == "place" and ref in spots:
            seqs[ref] = []
            types[ref] = _g(s, "tower")
        elif _g(s, "kind") == "upgrade" and ref in seqs:
            seqs[ref].append(int(_g(s, "path")))
    return tuple((types[r], float(spots[r][0]), float(spots[r][1]), tuple(seqs[r]), (modes or {}).get(r))
                 for r in seqs)


def book_spot(book: Mapping[str, Any], map_name: str, side: str, step: LineStep) -> tuple[float, float] | None:
    from bloonsim.maps_ai.book import side_spots

    pts = side_spots(book, map_name, side).get(step.tower, [])
    k = step.book_slot if step.book_slot is not None else step.type_k
    return pts[k] if 0 <= k < len(pts) else None


def line_for(map_name: str, strategy: str = "meta") -> tuple[str, Sequence[Any]]:
    """(name, build) of the stored line of ``map_name`` (``decision/plans``), else the strategy's build."""
    from bloonsim.players.scripted import load_strategy

    try:
        from bloonsim.decision.lines import stored_line

        line = stored_line(map_name)
    except Exception:  # noqa: BLE001 - an unreadable stored line falls back to the strategy
        line = None
    if line is not None:
        return f"plan:{map_name}", line.build
    return strategy, load_strategy(strategy).build


def _stage_names(seqs: Sequence[tuple[int, ...]]) -> list[str]:
    return [f"{s.count(0)}-{s.count(1)}" for s in seqs]


def sim_line(ev: Evaluator, maps: Sequence[str], build_of: Mapping[str, Sequence[Any]], book: Mapping[str, Any],
             steps: int = LINE_STEPS, first: Mapping[tuple[str, str], TaskResult] | None = None
             ) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Sequential simulated picks of the first ``steps`` defence placements on both sides of ``maps``: step k is
    scored with steps 1..k-1 standing at their picks (and modes); the pick is the best spot / mode summed over the
    step's stages. ``first``: already evaluated step-1 tasks to reuse (keyed by (map, side))."""
    picks: dict[tuple[str, str], list[dict[str, Any]]] = {}
    chosen: dict[tuple[str, str], tuple[dict[str, tuple[float, float]], dict[str, str | None]]] = {}
    lsteps = {m: line_steps(build_of[m])[:steps] for m in maps}
    for k in range(steps):
        tasks, keys = [], []
        for m in maps:
            if k >= len(lsteps[m]):
                continue
            st = lsteps[m][k]
            for side in ("left", "right"):
                sp, md = chosen.setdefault((m, side), ({}, {}))
                if k == 0 and first and (m, side) in first:
                    continue
                stand = standing_at(build_of[m], st.index, sp, md)
                b = book_spot(book, m, side, st)
                inc = {"book": b} if b is not None and _free(ev.gd, m, side, st.tower, stand, b) else {}
                tasks.append(Task((m, side, k), m, side, st.tower, ((),) + ((st.first_upgrade,)
                                                                           if st.first_upgrade else ()), stand, inc))
                keys.append((m, side))
        if ev.log:
            ev.log(f"sim line step {k + 1}: {len(tasks)} tasks")
        res = dict(zip(keys, ev.evaluate(tasks)))
        if k == 0 and first:
            res.update({key: r for key, r in first.items() if key not in res})
        for (m, side), r in res.items():
            st = lsteps[m][k]
            se, mode, sc = r.ranked()[0]
            sp, md = chosen[(m, side)]
            sp[st.ref] = se.spot
            md[st.ref] = mode
            bse = r.find("book")
            picks.setdefault((m, side), []).append({
                "ref": st.ref, "tower": st.tower, "spot": [se.spot[0], se.spot[1]], "targeting": mode,
                "score": round(sc, 5), "stages": _stage_names(r.task.seqs),
                "book_spot": list(bse.spot) if bse is not None else None,
                "book_score": round(r.best_mode(bse)[1], 5) if bse is not None else None})
    return picks


def _free(gd: "GameData", m: str, side: str, tower: str, stand: Sequence[Stand], p: tuple[float, float]) -> bool:
    from bloonsim.maps_ai.spots import spot_field

    f = spot_field(gd, m, side)
    iy, ix = f.index_of(*p)
    ok = free_mask(gd, m, side, tower, [(s[0], (s[1], s[2])) for s in stand])
    return bool(0 <= iy < ok.shape[0] and 0 <= ix < ok.shape[1] and ok[iy, ix])


# =====================================================================================================
# the comparison (book spot vs best simulated spot)
# =====================================================================================================

#: single towers compared on the empty field (not in the book: their reference is the coverage-best free centre)
SINGLE_TOWERS: dict[str, tuple[int, ...]] = {"DartMonkey": (1,), "TackTower": (0,)}


def compare(gd: "GameData", maps: Sequence[str], steps: int = LINE_STEPS, workers: int = 4,
            singles: Mapping[str, tuple[int, ...]] = SINGLE_TOWERS, log: Any = print,
            book: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Line steps (book track: the k-th step with the line's earlier steps standing at their book spots) and single
    towers, book / coverage-best spot vs the best simulated spot, per stage."""
    from bloonsim.maps_ai.book import load_book

    book = load_book() if book is None else book
    ev = Evaluator(gd, workers, log)
    tasks: list[Task] = []
    meta: list[tuple[str, str, str, int | None]] = []
    for m in maps:
        lname, build = line_for(m)
        spots_book: dict[str, dict[str, tuple[float, float]]] = {"left": {}, "right": {}}
        for k, st in enumerate(line_steps(build)[:steps]):
            for side in ("left", "right"):
                b = book_spot(book, m, side, st)
                stand = standing_at(build, st.index, spots_book[side])
                tasks.append(Task((m, side, st.ref), m, side, st.tower,
                                  ((),) + ((st.first_upgrade,) if st.first_upgrade else ()), stand,
                                  {"book": b} if b is not None else {}))
                meta.append((lname, st.ref, "book" if b is not None else "cov1", k + 1))
                if b is not None:
                    spots_book[side][st.ref] = b
        for tower, up in singles.items():
            for side in ("left", "right"):
                tasks.append(Task((m, side, tower), m, side, tower, ((), tuple(up))))
                meta.append(("single", tower, "cov1", None))
    log(f"simscore compare: {len(tasks)} tasks")
    res = ev.evaluate(tasks)
    rows = []
    for r, (lname, ref, ref_tag, k) in zip(res, meta):
        t = r.task
        for i, seq in enumerate(t.seqs):
            rk = r.ranked(i)
            best, bmode, bsc = rk[0]
            ref_se = r.find(ref_tag)
            rmode_default = r.default_mode
            ref_default = r.stage_score(ref_se, i, None) if ref_se is not None else None
            rmode, rbest = r.best_mode(ref_se, i) if ref_se is not None else (None, None)
            rows.append({
                "map": t.map_name, "side": t.side, "line": lname, "step": k, "ref_name": ref, "tower": t.tower,
                "seq": list(seq), "standing": [[s[0], s[1], s[2], list(s[3])] for s in t.standing],
                "ref": ref_tag, "ref_spot": list(ref_se.spot) if ref_se else None,
                "ref_score": round(ref_default, 5) if ref_default is not None else None,
                "ref_score_best_mode": round(rbest, 5) if rbest is not None else None, "ref_best_mode": rmode,
                # rank of the reference at the default mode (what is played today) among every spot at its best mode
                "ref_rank": (1 + sum(1 for _, _, s in rk if s > ref_default + 1e-12)) if ref_default is not None
                else None, "default_mode": rmode_default,
                "best_spot": list(best.spot), "best_mode": bmode, "best_score": round(bsc, 5),
                "dist": round(math.hypot(best.spot[0] - ref_se.spot[0], best.spot[1] - ref_se.spot[1]), 1)
                if ref_se else None,
                "n_spots": len(r.spots), "probes": list(r.probes[i]), "dropped": list(r.dropped[i]),
                "ref_probes": {n: [x.lives_lost, x.pops, x.clear_ticks]
                               for n, x in (ref_se.results.get((i, None)) or {}).items()} if ref_se else {},
                "best_probes": {n: [x.lives_lost, x.pops, x.clear_ticks]
                                for n, x in (best.results.get((i, bmode if bmode != r.default_mode else None))
                                             or best.results.get((i, None)) or {}).items()},
                "top": [[e.spot[0], e.spot[1], m, round(s, 4)] for e, m, s in rk[:8]],
            })
    return {"version": 2, "fingerprint": gd.fingerprint, "grid_px": GRID_PX, "min_sep": MIN_SEP_PX,
            "refine_top": REFINE_TOP, "target_top": TARGET_TOP, "targetings": list(TARGETINGS),
            "weights": {"held": W_HELD, "clear": W_CLEAR, "natural_share": NATURAL_SHARE,
                        **{n: p.weight for n, p in PROBES.items()}},
            "probes": {n: asdict(p) for n, p in PROBES.items()},
            "baselines": {f"{m}/{s}/{p}": {"lives_lost": x.lives_lost, "rbe_sent": x.rbe_sent,
                                           "clear_ticks": x.clear_ticks} for (m, s, p), x in sorted(ev.base.items())},
            "forks": ev.forks, "ticks": ev.ticks, "workers": workers, "rows": rows}


def sim_picks(gd: "GameData", maps: Sequence[str], steps: int = LINE_STEPS, workers: int = 4, strategy: str = "meta",
              book: Mapping[str, Any] | None = None, log: Any = print) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """Sequential simulated picks of the first ``steps`` defence placements of the strategy's build (the build the
    book is made from) on both sides of ``maps``: ``{map: {side: [step pick, ...]}}``."""
    from bloonsim.maps_ai.book import load_book
    from bloonsim.players.scripted import load_strategy

    book = load_book() if book is None else book
    build = load_strategy(strategy).build
    ev = Evaluator(gd, workers, log)
    picks = sim_line(ev, maps, {m: build for m in maps}, book, steps)
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for (m, side), lst in picks.items():
        out.setdefault(m, {})[side] = lst
    if log:
        log(f"sim picks: {ev.forks} forks, {ev.ticks} ticks")
    return out


def write_summary(path: str, summary: Mapping[str, Any]) -> None:
    """A summary as JSON: one line per header key, per baseline and per row."""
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
    """The per-row table and the per-(tower, step, stage) aggregate of a :func:`compare` summary."""
    def stage(r: Mapping[str, Any]) -> str:
        return f"{r['seq'].count(0)}-{r['seq'].count(1)}"

    L = ["| map | side | step | tower | stage | ref | ref score | ref rank | best score | best mode | gain | dist px |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in summary["rows"]:
        L.append(f"| {r['map']} | {r['side']} | {r['ref_name']} | {r['tower']} | {stage(r)} | {r['ref']} | "
                 f"{r['ref_score']:.3f} | {r['ref_rank']}/{r['n_spots']} | {r['best_score']:.3f} | {r['best_mode']} | "
                 f"{r['best_score'] - r['ref_score']:+.3f} | {r['dist']:.0f} |")
    L += ["", f"| step | tower | stage | rows | ref not best | ref behind by > {ROUGHNESS:g} | mean gain | max gain | "
              "mean dist px | best mode not default | mean gain of targeting alone at ref |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    agg: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for r in summary["rows"]:
        st = "0-0" if not r["seq"] else "first upgrade"
        agg.setdefault((r["ref_name"], r["tower"], st), []).append(r)
    for (ref, t, st), rows in agg.items():
        gains = [x["best_score"] - x["ref_score"] for x in rows]
        notbest = sum(1 for x in rows if x["ref_rank"] > 1)
        clear = sum(1 for g in gains if g > ROUGHNESS)
        alt = sum(1 for x in rows if x["best_mode"] != x["default_mode"])
        tg = [x["ref_score_best_mode"] - x["ref_score"] for x in rows]
        L.append(f"| {ref} | {t} | {st} | {len(rows)} | {notbest} | {clear} | {sum(gains) / len(gains):+.3f} | "
                 f"{max(gains):+.3f} | {sum(x['dist'] for x in rows) / len(rows):.0f} | {alt} | "
                 f"{sum(tg) / len(tg):+.3f} |")
    return "\n".join(L)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    from bloonsim.data.gamedata import load_game_data

    ap = argparse.ArgumentParser(prog="python -m bloonsim.maps_ai.simscore", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare", help="book spot vs best simulated spot (summary JSON + markdown table)")
    c.add_argument("--maps", default="park,the_rift,offside,shipwreck,hydro_dam")
    c.add_argument("--steps", type=int, default=LINE_STEPS)
    c.add_argument("--workers", type=int, default=4)
    c.add_argument("--out", default="", help="summary JSON path")
    c.add_argument("--md", default="", help="write the markdown table here")
    s = sub.add_parser("score", help="score one stage's candidates and print them")
    s.add_argument("map_name")
    s.add_argument("side")
    s.add_argument("tower")
    s.add_argument("--seq", default="", help="upgrade paths in purchase order, e.g. 01")
    s.add_argument("--targeting", default=None)
    s.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(list(sys.argv[1:] if argv is None else argv))
    gd = load_game_data()
    if a.cmd == "score":
        st = score_spots(gd, a.map_name, a.side, a.tower, tuple(int(ch) for ch in a.seq), a.targeting,
                         workers=a.workers, search_targeting=a.targeting is None)
        for i, sp in enumerate(st.spots[:20]):
            pr = " ".join(f"{n}:{r.lives_lost}/{r.clear_ticks}" for n, r in sp.results.items())
            print(f"{i + 1:2d} {sp.spot} {sp.targeting} score {sp.score:.4f} cov {sp.coverage:.1f} {sp.tags} {pr}")
        print(f"{len(st.spots)} spots, {st.forks} forks, {st.ticks} ticks; dropped {st.dropped}")
        return 0
    summary = compare(gd, [m for m in a.maps.split(",") if m], a.steps, a.workers)
    md = markdown_table(summary)
    print(md)
    print(f"forks {summary['forks']}, ticks {summary['ticks']}, workers {a.workers}")
    if a.out:
        write_summary(a.out, summary)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as fh:
            fh.write(md + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

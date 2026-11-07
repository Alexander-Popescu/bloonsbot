"""Send inference from the screen: the opponent's waves on our track -> ``Observation.own_field_sends``.  [IO]

The engine fills ``Observation.own_field_sends`` from its send queue (``match/observation.py``; layout in
docs/decision/DESIGN.md §3). The screen sees only bloons. This module rebuilds the same field from the estimator's
tracked bloons on our own side (``estimator.BloonTracker``), so the decision layer's ``RushDetector`` and
``ReactionPolicy.observe`` work on the live client as they do in the simulator.

Per estimator frame (:meth:`SendInference.update`):

1. **Fresh spawns.** A track counts as a new bloon at our entrance when (a) it lies on the send route (a position
   within 8 units of it is put on it: where routes overlap the tracker's route is arbitrary) or a natural route;
   (b) it was first seen at most ``confirm_hits + 2`` frames of travel (+12 units) past the point where the route
   becomes visible (``entry_distance``: the entrance is off-field on most maps, 28 units on the_rift, 50 on park),
   two radii later for a blimp (found only once a good part is inside), or just ahead of the nose of a slow blimp
   that covered the entrance (sent behind it and hidden under it until it overtook it); (c) it reached
   ``established_units`` (10) past that point (pieces of a half-visible blimp stay at the edge); (d) it moves like
   its type over at least three frames: slope 0.7-1.45 of its nominal speed, straight (rms <= 2.5 units), every step
   forward (pieces crawl at the blimp's speed, bloons leaving through the send entrance move backwards, a track
   hopping in a dense stream zigzags); (e) it is not inside the body of a blimp of about its speed (a piece), nor a
   new track replacing a confirmed track of a bigger type at the same spot (a pop). Broken tracks (same type, at the
   predicted position) are merged. Its spawn tick is ``frame tick - 1 - distance / (speed x dt)`` (a new bloon does not move in
   its spawn tick; the speed is ``engine.bloons.bloon_speed`` at the read round), averaged over the frames past the
   entrance edge; when the measured speed is >= 1.12x the nominal one over 4+ clean frames (an opponent Bloon Boost:
   sent bloons x1.2) the send estimate uses 1.2x (the natural matching keeps the plain speed).
2. **Natural bloons out.** The natural schedule of the round is exact relative to the round start tick
   (``engine.spawning.natural_wave_runtime``, the float32 recurrence of ``tick_wave``). The round start lies between
   the last frame that read round ``r - 1`` and the first that reads ``r``; it is refined by fitting the schedule
   to the spawns seen on the natural routes (best match count over that window +-3 ticks). Spawns on a natural
   route that is not the send route (separate entrances: park, most two-entrance maps) are natural. On a shared
   entrance a spawn that matches an unused natural expectation of its type within ``nat_tol`` ticks is natural; one
   with a natural spawn of its type within ``amb_ticks`` is *near natural*. When the round start is unknown (the bot
   attached mid-round, the HUD round read failed) every spawn of a type in the round's natural composition is near
   natural.
3. **Waves.** Sent waves never interleave (only the queue head spawns), so the spawns of one type form a wave as long
   as they fit the spawn grid of one of that type's bloonsets (``first + offset_k``, the float32 recurrence of
   ``sent_wave_runtime``; ``tol`` ticks, skipped indices allowed for missed bloons; a spawn within ``dup_ticks`` of
   the previous one that fits no new index is a duplicate track). A candidate set is dropped when it does not fit,
   when it predicts at least two more bloons than seen that should already be visible, or when the previous emitted
   wave ended too recently for its first-spawn delay (back to back). The wave is **emitted** (listed ``new``)
   once one set is left, or every set left has one bloon (Ceramic, MOAB, BFB, ZOMG: Group and Spaced differ only in
   the first-spawn delay, invisible unless queued back to back: the cheaper one, a lower bound), or at the wave's
   end (the best fit). A near-natural wave needs three bloons (a set of fewer is never emitted); a wave whose type is
   natural this round while the round start is unknown is never emitted (``uncertain``). Sent waves cannot overlap
   (the next head starts after the previous wave's last spawn, first spawn after its delay): of two waves of
   different types that do, the weaker one (blimp first, then more bloons) is dropped (``conflict``).

``first_tick`` is in the estimator's tick frame: ``round((t - start_t) x 60)`` with ``t`` the frame's capture time
on the game clock (``live.ObservationPipeline``). Observation ticks use the same frame, so the decision layer's
comparisons (cluster gaps, ``first_tick < tick``) hold; the offset to the engine's own tick count is not observable
and does not matter. ``spawned`` follows the set's spawn grid from ``first_tick`` (bloons spawned by ``tick - 1``),
``quantity`` the set. Measured error and limits: docs/io/README.md "Send inference".
"""

from __future__ import annotations

import bisect
import math
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Sequence

from bloonsim.constants import DT
from bloonsim.f32 import f32

#: one entry of ``Observation.own_field_sends``
Entry = tuple[int, str, str, int, int, bool]


# ------------------------------------------------------------------------------------------------------------------
# engine timing (float32 recurrences of engine.spawning; the same as match/observation.py)
# ------------------------------------------------------------------------------------------------------------------

@lru_cache(maxsize=None)
def send_offsets(quantity: int, interval: float) -> tuple[int, ...]:
    """Tick offsets (0 = the wave's first tick as head) of every spawn of a fresh sent wave."""
    from bloonsim.match.observation import sent_step

    q = int(quantity)
    step = sent_step(q, float(interval))
    t = f32(-step)
    out: list[int] = []
    k = 0
    while len(out) < q and k < 1_000_000:
        t = f32(t + DT)
        if t >= step:
            t = f32(t - step)
            out.append(k)
        k += 1
    return tuple(out)


@lru_cache(maxsize=64)
def natural_schedule(gd: Any, round_index: int) -> tuple[tuple[int, str], ...] | None:
    """``(tick offset from the round start, bloon)`` of every natural spawn of ``round_index`` (its waves tick in the
    start tick). None for a generated (freeplay) round."""
    from bloonsim.engine.spawning import natural_wave_runtime

    if not 0 < round_index < len(gd.rounds):
        return None
    rnd = gd.rounds[round_index]
    if rnd.generated:
        return None
    waves = [natural_wave_runtime(w, gd.rules, generated=False) for w in rnd.waves]
    out: list[tuple[int, str]] = []
    k = 0
    live = [w for w in waves if w.remaining_count > 0]
    while live and k < 2_000_000:
        for w in live:
            w.timer = f32(w.timer + DT)
            if w.timer >= w.interval:
                w.timer = f32(w.timer - w.interval)
                w.remaining_count -= 1
                out.append((k, str(w.bloon)))
        live = [w for w in live if w.remaining_count > 0]
        k += 1
    return tuple(out)


@dataclass(frozen=True, slots=True)
class SetInfo:
    name: str
    bloon: str
    quantity: int
    rel: tuple[int, ...]  # spawn ticks relative to the first spawn
    first_delay: int  # ticks from becoming head to the first spawn
    cost: float  # plain catalogue price

    @property
    def span(self) -> int:
        return self.rel[-1] if self.rel else 0


def send_families(gd: Any) -> dict[str, list[SetInfo]]:
    """Bloon type -> the bloonsets that send it (the send menu is common knowledge)."""
    out: dict[str, list[SetInfo]] = {}
    for d in gd.sends:
        offs = send_offsets(int(d.quantity), float(d.interval))
        if not offs:
            continue
        rel = tuple(o - offs[0] for o in offs)
        out.setdefault(str(d.bloon), []).append(SetInfo(str(d.name), str(d.bloon), int(d.quantity), rel, offs[0],
                                                        float(d.cost)))
    return out


# ------------------------------------------------------------------------------------------------------------------
# records
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class _Track:
    id: int
    bloon: str
    route: int
    camo: bool
    regrow: bool
    obs: list[tuple[int, float]]  # (frame tick, distance along its route)
    last_tick: int
    status: str = "new"  # new | spawn | child | ignored


@dataclass(slots=True)
class Spawn:
    """A bloon that appeared at our entrance (natural or sent)."""

    tick: int  # estimated engine spawn tick (estimator tick frame), as a send (Bloon Boost speed when measured)
    bloon: str
    route: int
    track_id: int
    seen_tick: int  # frame tick it was confirmed
    camo: bool = False
    regrow: bool = False
    natural: bool = False
    near_natural: bool = False
    tick_nat: int | None = None  # the same at the plain speed (natural bloons are never boosted)
    speed_ratio: float = 1.0  # measured / nominal speed

    @property
    def nat_tick(self) -> int:
        return self.tick if self.tick_nat is None else self.tick_nat


@dataclass(slots=True)
class InferredSend:
    """One sent wave seen on our track (or an uncertain group of bloons that is never emitted)."""

    id: int
    bloon: str
    spawns: list[Spawn]
    alive: dict[str, list[int]]  # candidate bloonset -> grid index of each spawn (dead candidates removed)
    near_natural: bool = False
    uncertain: bool = False
    conflict: bool = False  # lost a conflict with an overlapping wave of another type
    closed: bool = False
    bloonset: str | None = None
    first_tick: int = 0
    quantity: int = 0
    emitted_tick: int | None = None  # observation tick at which it was listed ``new``
    created_tick: int = 0
    excluded: set = field(default_factory=set)  # sets ruled out for good (back to back: first-spawn delay too long)

    @property
    def count(self) -> int:
        return len(self.spawns)


@dataclass(slots=True)
class _RoundRec:
    round: int
    lo: int | None  # round start tick window (None: unknown)
    hi: int | None
    start: int | None = None  # fitted round start tick
    sched: dict[str, list[int]] = field(default_factory=dict)  # bloon -> sorted relative ticks
    composition: frozenset = frozenset()
    last_rel: int = 0
    spawns: list[Spawn] = field(default_factory=list)  # fresh spawns since lo (fit input)
    used: set = field(default_factory=set)  # consumed expectations (bloon, rel)


# ------------------------------------------------------------------------------------------------------------------
# the inference
# ------------------------------------------------------------------------------------------------------------------

class SendInference:
    """Feed every estimator frame to :meth:`update`; it returns that frame's ``own_field_sends``.

    ``side_model``: the own side's ``readers.field.SideModel`` (routes, occluders: where each route becomes visible).
    ``on_emit(wave)``: called once per emitted wave (the estimator books the price into ``OpponentEconomy``)."""

    #: Bloon Boost's SpeedMultiplier on sent bloons (BloonPower_Boost, ApplyBloonSpawnModifier: 1.2 for 12 s in 6.24)
    BOOST_SPEED = 1.2

    def __init__(self, gd: Any, side_model: Any, map_name: str, map_side: str, *, confirm_hits: int = 2,
                 tol: int = 6, nat_tol: int = 4, amb_ticks: int = 12, dup_ticks: int = 2,
                 established_units: float = 10.0, conflict_tol: int = 10, boost_correction: bool = True,
                 boost_ratio_min: float = 1.12,
                 on_emit: Callable[[InferredSend], None] | None = None) -> None:
        from bloonsim.unknowns import UnknownsConfig

        self.gd = gd
        self.boost_correction = bool(boost_correction)
        self.boost_ratio_min = float(boost_ratio_min)
        self.established_units = float(established_units)
        self.conflict_tol = int(conflict_tol)
        self._moab: dict[str, bool] = {}
        self.confirm_hits = max(1, int(confirm_hits))
        self.tol = int(tol)
        self.nat_tol = int(nat_tol)
        self.amb_ticks = int(amb_ticks)
        self.dup_ticks = int(dup_ticks)
        self.on_emit = on_emit
        self.families = send_families(gd)
        mside = gd.map(map_name).sides[map_side]
        self._mside = mside
        self.send_node = int(mside.bloon_send_path)
        self._policy = UnknownsConfig().natural_spawn_without_pattern
        self.routes = dict(side_model.lookup.routes)
        self._project = getattr(side_model.lookup, "project", None)
        self.route_snap = 8.0
        self.entry_distance = {s: self._entry_distance(side_model, s) for s in self.routes}
        self._starts = {}
        for s, r in self.routes.items():
            xs, ys = r.positions_at([0.0])
            self._starts[s] = (float(xs[0]), float(ys[0]))
        self.tracks: dict[int, _Track] = {}
        self.history: list[_Track] | None = None  # set to [] to keep forgotten track records (diagnostics)
        self.spawns: list[Spawn] = []
        self.waves: list[InferredSend] = []
        self._open: dict[str, InferredSend] = {}
        self.rounds: dict[int, _RoundRec] = {}
        self.round_starts: dict[int, int | None] = {}  # round -> estimated start tick (None: unknown)
        self.round: int | None = None
        self.last_tick: int | None = None
        self.period = 6
        self._speed: Callable[[str], float] = lambda t: 60.0
        self._late: list[InferredSend] = []  # waves emitted while closing (listed in the current update)

    # ---------------------------------------------------------------- static helpers
    @staticmethod
    def _entry_distance(sm: Any, start: int) -> float:
        """Distance along route ``start`` of its first point inside the field, not underground nor occluded."""
        import numpy as np

        r = sm.lookup.routes[start]
        ds = np.arange(0.0, float(r.length), 0.5, dtype=np.float32)
        xs, ys = r.positions_at(ds)
        under = r.underground_mask(ds)
        for d, x, y, u in zip(ds, xs, ys, under):
            if u or not (0.0 <= x < 240.0 and 0.0 <= y < 320.0):
                continue
            ix, iy = int(x), int(y)
            if sm.occluded[iy, ix] or (sm.extra_occluders is not None and sm.extra_occluders[iy, ix]):
                continue
            return float(d)
        return 0.0

    def natural_nodes(self, round_index: int) -> tuple[int, ...]:
        try:
            return tuple(int(n) for n in self._mside.natural_spawn_nodes_for_round(int(round_index), self._policy))
        except Exception:  # noqa: BLE001 - unknown policy: every spawn node
            return tuple(int(n) for n in self._mside.spawn_nodes)

    def shared_entrance(self, round_index: int) -> bool:
        """Natural bloons of this round can enter where sends enter."""
        nodes = self.natural_nodes(round_index)
        if self._mside.spawn_pattern or self.send_node in nodes:
            return True
        sx, sy = self._starts.get(self.send_node, (1e9, 1e9))
        return any(math.hypot(self._starts.get(n, (-1e9, -1e9))[0] - sx, self._starts.get(n, (-1e9, -1e9))[1] - sy)
                   < 12.0 for n in nodes)

    def v_tick(self, bloon: str) -> float:
        return max(1e-6, float(self._speed(bloon)) * float(DT))

    def is_moab(self, bloon: str) -> bool:
        hit = self._moab.get(bloon)
        if hit is None:
            from bloonsim.match.sends import is_moab_class

            try:
                hit = bool(is_moab_class(self.gd, bloon))
            except Exception:  # noqa: BLE001 - unknown type
                hit = False
            self._moab[bloon] = hit
        return hit

    def margin(self, bloon: str) -> float:
        """Distance past the route's entry point a track must reach before it counts (``established_units``; 0 for
        MOAB-class: pieces of a half-visible blimp are read as small bloons at the edge, never past this)."""
        return 0.0 if self.is_moab(bloon) else self.established_units

    def hidden_ticks(self, bloon: str, route: int | None = None) -> float:
        d = self.entry_distance.get(self.send_node if route is None else route, 0.0) + self.margin(bloon)
        return d / self.v_tick(bloon)

    def vis_lat(self, bloon: str) -> float:
        """Ticks from a sent bloon's spawn until its track is confirmed, at the latest."""
        late = 2.0 * self._radius(bloon) / self.v_tick(bloon) if self.is_moab(bloon) else 0.0
        return self.hidden_ticks(bloon) + late + (self.confirm_hits + 3) * self.period + 2

    # ---------------------------------------------------------------- main entry
    def update(self, tick: int, round_read: int | None, tracks: Sequence[Any],
               speed: Callable[[str], float] | None = None) -> tuple[Entry, ...]:
        """One frame: ``tick`` the frame's tick (estimator frame), ``round_read`` the filtered HUD round,
        ``tracks`` the own side's ``TrackedBloon`` list (all tracks: ``misses == 0`` were seen in this frame)."""
        tick = int(tick)
        if speed is not None:
            self._speed = speed
        if self.last_tick is not None and tick > self.last_tick:
            self.period = tick - self.last_tick
        self._round_update(tick, round_read)
        fresh = self._fresh_spawns(tick, tracks)
        rr = self.rounds.get(self.round) if self.round is not None else None
        if rr is not None and fresh:
            rr.spawns.extend(fresh)
            if rr.lo is not None:
                self._fit_round(rr)
        new: list[InferredSend] = []
        for s in sorted(fresh, key=lambda s: (s.tick, s.track_id)):
            self._classify(s)
            self.spawns.append(s)
            if not s.natural:
                self._add_to_wave(s, tick)
        for w in list(self._open.values()):
            self._prune(w, tick)
            if self._emit_check(w, tick):
                new.append(w)
        self.last_tick = tick
        self._forget(tick)
        return self._entries(tick, new)

    # ---------------------------------------------------------------- rounds
    def _round_update(self, tick: int, round_read: int | None) -> None:
        if round_read is None:
            return
        r = int(round_read)
        if self.round is not None and r <= self.round:
            return
        known = self.round is not None and self.last_tick is not None
        lo, hi = (self.last_tick, tick - 1) if known else (None, None)
        if r == 0:
            lo = hi = None
        rr = _RoundRec(r, lo, hi)
        sched = natural_schedule(self.gd, r)
        if sched is not None:
            for rel, b in sched:
                rr.sched.setdefault(b, []).append(rel)
            rr.composition = frozenset(rr.sched)
            rr.last_rel = max((rel for rel, _ in sched), default=0)
        elif 0 < r < len(self.gd.rounds):
            rr.composition = frozenset(str(w.bloon) for w in self.gd.rounds[r].waves)
        if lo is not None and sched is None:
            rr.lo = rr.hi = None  # generated round: no schedule
        if rr.lo is not None:
            rr.start = (rr.lo + rr.hi) // 2
        self.rounds[r] = rr
        self.round = r
        self.round_starts[r] = rr.start

    def _fit_round(self, rr: _RoundRec) -> None:
        """Round start = the tick in the read window (+-3) whose natural schedule explains most spawns seen on the
        natural routes (type-matched, +-2 ticks); ties: the window centre."""
        nodes = set(self.natural_nodes(rr.round))
        pts = [s for s in rr.spawns if s.route in nodes or self.shared_entrance(rr.round)]
        if not pts or rr.lo is None:
            return
        centre = (rr.lo + rr.hi) / 2.0
        best: tuple[int, float, int] | None = None
        for R in range(rr.lo - 3, rr.hi + 4):
            n = 0
            for s in pts:
                lst = rr.sched.get(s.bloon)
                if not lst:
                    continue
                rel = s.nat_tick - R
                i = bisect.bisect_left(lst, rel - 2)
                if i < len(lst) and lst[i] <= rel + 2:
                    n += 1
            key = (n, -abs(R - centre), R)
            if best is None or key > best:
                best = key
        if best is not None and best[0] > 0 and best[2] != rr.start:
            rr.start = best[2]
            self.round_starts[rr.round] = rr.start
            rr.used = set()
            for s in rr.spawns:  # replay the consumption with the new start (classifications already made stay)
                if s.natural:
                    self._take_natural(rr, s, mark=True)

    def _take_natural(self, rr: _RoundRec, s: Spawn, *, mark: bool = True) -> bool:
        lst = rr.sched.get(s.bloon)
        if not lst or rr.start is None:
            return False
        rel = s.nat_tick - rr.start
        i = bisect.bisect_left(lst, rel - self.nat_tol)
        best = None
        while i < len(lst) and lst[i] <= rel + self.nat_tol:
            key = (s.bloon, i)
            if key not in rr.used and (best is None or abs(lst[i] - rel) < abs(lst[best] - rel)):
                best = i
            i += 1
        if best is None:
            return False
        if mark:
            rr.used.add((s.bloon, best))
        return True

    def _near_natural(self, rr: _RoundRec, s: Spawn) -> bool:
        lst = rr.sched.get(s.bloon)
        if not lst or rr.start is None:
            return False
        rel = s.nat_tick - rr.start
        i = bisect.bisect_left(lst, rel - self.amb_ticks)
        return i < len(lst) and lst[i] <= rel + self.amb_ticks

    def _classify(self, s: Spawn) -> None:
        r = self.round
        if r is None:  # nothing read yet: no schedule, no composition
            s.near_natural = True
            return
        cands = [self.rounds[x] for x in (r, r - 1) if x in self.rounds]
        nodes = set(self.natural_nodes(r))
        shared = self.shared_entrance(r)
        if s.route != self.send_node:
            if s.route in nodes or not shared:
                s.natural = True  # a natural entrance that sends do not use
                for rr in cands:
                    if self._take_natural(rr, s):
                        break
                return
        if not shared:
            return  # the send entrance carries no natural bloons this round
        for rr in cands:
            if rr.start is not None and self._take_natural(rr, s):
                s.natural = True
                return
        for rr in cands:
            if rr.start is None:
                # round start unknown: a type of the round's natural composition may be natural (until its spawning
                # ends, which is unknown too)
                if rr is cands[0] and s.bloon in rr.composition:
                    s.near_natural = True
            elif self._near_natural(rr, s):
                s.near_natural = True

    # ---------------------------------------------------------------- fresh spawns
    def _fresh_spawns(self, tick: int, tracks: Sequence[Any]) -> list[Spawn]:
        out: list[Spawn] = []
        seen_now = {tr.id for tr in tracks if getattr(tr, "misses", 0) == 0}
        for tr in tracks:
            if tr.id not in seen_now:
                continue
            rec = self.tracks.get(tr.id)
            if rec is None:
                route, d = self._route_dist(tr)
                rec = _Track(tr.id, str(tr.type_name), route, bool(tr.camo), bool(tr.regrow), [(tick, d)], tick)
                self.tracks[tr.id] = rec
                self._merge_broken(rec, tick, seen_now)
                if rec.status == "new" and len(rec.obs) == 1 and self._replaces_confirmed(rec, tick, seen_now):
                    rec.status = "child"
            elif rec.last_tick != tick:
                _r, d = self._route_dist(tr, rec.route)
                rec.obs.append((tick, d))
                rec.last_tick = tick
                rec.camo, rec.regrow = bool(tr.camo), bool(tr.regrow)
            if rec.status != "new" or len(rec.obs) < self.confirm_hits:
                continue
            d = rec.obs[-1][1]
            if rec.route in self.entry_distance and \
                    d < self.entry_distance[rec.route] + self.margin(rec.bloon) and not self._too_far(rec):
                continue  # not past the entrance edge yet
            ok = self._speed_ok(rec)
            if self.is_moab(rec.bloon):  # a half-visible blimp jitters at the edge: judge it once it is inside
                patience = 10 ** 6 if ok is None else 6
            else:
                patience = 4 if ok is None else 1
            if not ok and len(rec.obs) < self.confirm_hits + patience:
                continue  # wait for a (better) speed measurement
            if not ok or self._in_blimp_shadow(rec):
                rec.status = "ignored"
                continue
            s = self._spawn_of(rec, tick)
            if s is None:
                rec.status = "ignored"
                continue
            rec.status = "spawn"
            out.append(s)
        return out

    def _route_dist(self, tr: Any, route: int | None = None) -> tuple[int, float]:
        """(route, distance along it) of a track. A position within ``route_snap`` units of the send route is put
        on it (where routes overlap, e.g. one route's exit runs through the send entrance on park, the tracker's
        nearest-start choice is arbitrary); otherwise the tracker's route. ``route`` given: the distance along it."""
        if self._project is not None and hasattr(tr, "x"):
            p = self._project(float(tr.x), float(tr.y))
            if route is None:
                sp = p.get(self.send_node)
                if sp is not None and sp[1] <= self.route_snap and \
                        sp[0] <= self.entry_distance.get(self.send_node, 0.0) + 200.0:
                    return self.send_node, float(sp[0])
                route = int(tr.route)
            if route in p:
                return route, float(p[route][0])
        return (int(tr.route) if route is None else int(route)), float(tr.distance)

    def _merge_broken(self, rec: _Track, tick: int, seen_now: set) -> None:
        """Tracks break (a blimp's position jitters while it enters, a fast bloon's type read flickers, the detector
        misses a frame): a new track that continues a recent one of the same type that was not seen in this frame
        (its position at the type's speed, +-15 units for a blimp within 1.5 s, else +-max(6, half a frame of travel)
        within two frames) takes over its frames and status, so the bloon is counted once and its motion is judged
        over all of them."""
        d = rec.obs[0][1]
        v = self.v_tick(rec.bloon)
        blimp = self.is_moab(rec.bloon)
        gate, age = (15.0, 90) if blimp else (max(6.0, 0.5 * v * self.period), 2 * self.period + 1)
        best = None
        for o in self.tracks.values():
            if o.id == rec.id or o.id in seen_now or o.bloon != rec.bloon or o.route != rec.route:
                continue
            if tick - o.last_tick > age or o.status in ("merged", "child"):
                continue
            err = abs(o.obs[-1][1] + v * (tick - o.last_tick) - d)
            if err <= gate and (best is None or err < best[0]):
                best = (err, o)
        if best is not None:
            o = best[1]
            rec.obs = o.obs + rec.obs
            rec.status = "spawn" if o.status == "spawn" else "new"  # re-judged on all its frames
            o.status = "merged"

    #: size order of the bloon types: a pop only gives smaller ones (MOAB -> Ceramic, BFB -> MOAB, ZOMG -> BFB)
    RANK = {"Red": 0, "Blue": 1, "Green": 2, "Yellow": 3, "Pink": 4, "Black": 5, "White": 5, "Zebra": 6, "Lead": 6,
            "Rainbow": 7, "Ceramic": 8, "MOAB": 9, "BFB": 10, "ZOMG": 11}
    BLIMP_CHILD = {"MOAB": "Ceramic", "BFB": "MOAB", "ZOMG": "BFB"}

    def _replaces_confirmed(self, rec: _Track, tick: int, seen_now: set) -> bool:
        """A new track where a confirmed track of a bigger type was until a frame or two ago: a pop into children
        (a detector type flip is left to the wave conflict rule: on a shared entrance a sent bloon often appears where
        a natural one of another type just was)."""
        v = self.v_tick(rec.bloon)
        d = rec.obs[0][1]
        rk = self.RANK.get(rec.bloon, 0)
        for o in self.tracks.values():
            if o.id == rec.id or o.id in seen_now or o.bloon == rec.bloon or o.route != rec.route:
                continue
            if self.RANK.get(o.bloon, 0) <= rk:
                continue
            if o.bloon in self.BLIMP_CHILD and self.BLIMP_CHILD[o.bloon] != rec.bloon:
                continue  # a blimp pops into the next blimp / Ceramics only (bloons passing a slow BFB are not its)
            if len(o.obs) < self.confirm_hits or tick - o.last_tick > 2 * self.period + 1:
                continue
            pred = o.obs[-1][1] + self.v_tick(o.bloon) * (tick - o.last_tick)
            if abs(pred - d) <= 8.0 + v * self.period:
                return True
        return False

    def _too_far(self, rec: _Track) -> bool:
        """First seen too far along the route for a bloon that just entered: a re-acquired or child track. A
        MOAB-class blimp is found only once a good part of it is on the field: up to two radii later."""
        v = self.v_tick(rec.bloon)
        lim = self.entry_distance.get(rec.route, 0.0) + self.margin(rec.bloon) + \
            min(v * self.period * (self.confirm_hits + 2), 30.0) + 12.0  # capped: children pop out mid-route
        if self.is_moab(rec.bloon):
            lim += 2.0 * self._radius(rec.bloon)
        d0 = rec.obs[0][1]
        return d0 > lim and not self._emerged(rec)

    def _blimp_at(self, m: _Track, t: int) -> float | None:
        """Distance of blimp track ``m`` at tick ``t`` (seen, or extrapolated at its speed within 2 s)."""
        for tt, d in m.obs:
            if tt == t:
                return d
        t0, d0 = min(m.obs, key=lambda o: abs(o[0] - t))
        if abs(t - t0) > 120:
            return None
        return d0 + self.v_tick(m.bloon) * (t - t0)

    def _blimps(self, rec: _Track, slower_by: float = 1.43) -> list[_Track]:
        """MOAB-class tracks on ``rec``'s route at least ``slower_by`` slower than its type (empty for a blimp)."""
        if self.is_moab(rec.bloon):
            return []
        v = self.v_tick(rec.bloon)
        return [m for m in self.tracks.values() if m.id != rec.id and m.route == rec.route and m.obs
                and self.is_moab(m.bloon) and v >= slower_by * self.v_tick(m.bloon)]

    def _half_length(self, bloon: str) -> float:
        """Half the blimp's length along the route (sprites: MOAB 111, BFB 155, ZOMG 175 units = 1.85-1.95 radii)."""
        return 1.95 * self._radius(bloon) + 4.0

    def _emerged(self, rec: _Track) -> bool:
        """First seen just ahead of a slow blimp's nose while the blimp covered the entrance: a bloon sent behind the
        blimp, hidden under it (blimps are drawn above bloons) until it overtook it. Its distance still gives its
        spawn tick."""
        t0, d0 = rec.obs[0]
        entry = self.entry_distance.get(rec.route, 0.0) + self.margin(rec.bloon)
        for m in self._blimps(rec):
            dm = self._blimp_at(m, t0)
            if dm is None:
                continue
            half = self._half_length(m.bloon)
            if dm - half <= entry and abs(d0 - (dm + half)) <= 40.0:
                return True
        return False

    def _in_blimp_shadow(self, rec: _Track) -> bool:
        """A small bloon seen inside the body of a MOAB-class track of about its own speed (Red, Lead, Blue vs MOAB):
        a piece of the blimp read as small bloons (the detector explains a blimp's silhouette only once it is placed;
        a real bloon under a blimp is not detectable anyway). Pieces of a much slower blimp (BFB, ZOMG) fail the
        speed check instead."""
        if self.is_moab(rec.bloon):
            return False
        v = self.v_tick(rec.bloon)
        for m in self.tracks.values():
            if m.id == rec.id or m.route != rec.route or not self.is_moab(m.bloon) or not m.obs:
                continue
            if v >= 1.43 * self.v_tick(m.bloon):
                continue
            half = self._half_length(m.bloon)
            for t, d in rec.obs:
                dm = self._blimp_at(m, t)
                if dm is not None and abs(d - dm) <= half:
                    return True
        return False

    def _radius(self, bloon: str) -> float:
        try:
            return float(self.gd.bloons[bloon].radius)
        except Exception:  # noqa: BLE001
            return 10.0

    def _motion(self, rec: _Track) -> tuple[float, float, float] | None:
        """(measured / nominal speed, rms residual in units, smallest step / expected step) over the track's frames
        past the entrance: least-squares line through at least three frames (None: too few yet)."""
        d_entry = self.entry_distance.get(rec.route, 0.0) + (self._radius(rec.bloon) if self.is_moab(rec.bloon)
                                                             else 0.0)
        pts = [(t, d) for t, d in rec.obs if d >= d_entry]
        if len(pts) < 3 or pts[-1][0] - pts[0][0] < 4:
            return None
        n = float(len(pts))
        mt = sum(t for t, _ in pts) / n
        md = sum(d for _, d in pts) / n
        stt = sum((t - mt) ** 2 for t, _ in pts)
        meas = sum((t - mt) * (d - md) for t, d in pts) / stt if stt > 0 else 0.0
        rms = math.sqrt(sum((d - md - meas * (t - mt)) ** 2 for t, d in pts) / n)
        v = self.v_tick(rec.bloon)
        step = min((d1 - d0) / (v * (t1 - t0)) for (t0, d0), (t1, d1) in zip(pts, pts[1:]) if t1 > t0)
        return meas / v, rms, step

    def _speed_ratio(self, rec: _Track) -> float | None:
        m = self._motion(rec)
        return None if m is None else m[0]

    def _speed_ok(self, rec: _Track) -> bool | None:
        """The track moves forward steadily at its type's speed: slope x0.7..1.45 of the nominal speed (position
        noise, Bloon Boost x1.2), a straight line (rms <= 2.5 units) and every step forward (>= 0.4 of the expected
        step). Pieces of a half-visible blimp crawl at the blimp's speed or jump, bloons leaving by another route's
        start move backwards, a track hopping between the bloons of a dense stream zigzags, static misreads do not
        move. None: not enough frames past the entrance yet."""
        m = self._motion(rec)
        if m is None:
            return None
        ratio, rms, step = m
        if self.is_moab(rec.bloon):  # a blimp's placement jitters more (damage stages, size): no backward jump
            return 0.7 <= ratio <= 1.45 and rms <= 5.0 and step >= -1.5
        return 0.7 <= ratio <= 1.45 and rms <= 2.5 and step >= 0.4

    def _spawn_of(self, rec: _Track, tick: int) -> Spawn | None:
        route = rec.route
        if route not in self.entry_distance or self._too_far(rec):
            return None
        v = self.v_tick(rec.bloon)
        d_entry = self.entry_distance[route]
        # estimates from frames past the entrance edge (a half-visible bloon's position is biased), else all
        edge = self._radius(rec.bloon) if self.is_moab(rec.bloon) else 6.0
        past = [(t, d) for t, d in rec.obs if d >= d_entry + edge] or rec.obs
        st = int(round(sum(t - 1 - d / v for t, d in past) / len(past)))
        mo = self._motion(rec)
        ratio = mo[0] if mo is not None else 1.0
        s = Spawn(st, rec.bloon, route, rec.id, tick, rec.camo, rec.regrow, tick_nat=st, speed_ratio=ratio)
        npts = sum(1 for _t, d in rec.obs if d >= d_entry)
        if self.boost_correction and ratio >= self.boost_ratio_min and npts >= 4 and mo is not None and mo[1] <= 1.5:
            # an opponent Bloon Boost (sent bloons x BOOST_SPEED, never natural ones): the send estimate at that speed
            vb = v * self.BOOST_SPEED
            s.tick = int(round(sum(t - 1 - d / vb for t, d in past) / len(past)))
        return s

    # ---------------------------------------------------------------- waves
    def _assign(self, si: SetInfo, ticks: list[int]) -> list[int] | None:
        """Grid index of each spawn tick (sorted) under set ``si``, the earliest as index 0: each next one takes the
        closest later index within ``tol`` (missed bloons skip indices). None: they do not fit."""
        anchor = ticks[0]
        out = [0]
        for t in ticks[1:]:
            best = None
            for k in range(out[-1] + 1, si.quantity):
                e = anchor + si.rel[k] - t
                if abs(e) <= self.tol and (best is None or abs(e) < abs(anchor + si.rel[best] - t)):
                    best = k
                if e > self.tol:
                    break
            if best is None:
                return None
            out.append(best)
        return out

    def _fits(self, w: InferredSend, s: Spawn) -> tuple[dict[str, list[int]], bool]:
        """The sets (not excluded for this wave) whose grid fits the wave's spawns plus ``s``, refitted from the
        earliest (tracks are confirmed out of order), with the index lists aligned to the sorted spawns; and whether
        ``s`` is a duplicate track of a bloon already seen (within ``dup_ticks``; the closest within-set gap is 3)."""
        if any(abs(s.tick - sp.tick) <= self.dup_ticks for sp in w.spawns):
            return {}, True
        ticks = sorted([sp.tick for sp in w.spawns] + [s.tick])
        out: dict[str, list[int]] = {}
        for si in self.families.get(w.bloon, ()):
            if si.name in w.excluded:
                continue
            idx = self._assign(si, ticks)
            if idx is not None:
                out[si.name] = idx
        return out, False

    @staticmethod
    def _anchor(w: InferredSend, si: SetInfo, idx: list[int]) -> int:
        """First-spawn tick under set ``si``: the median of ``tick - rel[k]`` over the matched bloons."""
        vals = sorted(sp.tick - si.rel[k] for sp, k in zip(w.spawns, idx))
        return int(vals[len(vals) // 2]) if len(vals) % 2 else int(round((vals[len(vals) // 2 - 1]
                                                                            + vals[len(vals) // 2]) / 2))

    def _add_to_wave(self, s: Spawn, tick: int) -> None:
        w = self._open.get(s.bloon)
        if w is not None:
            fits, dup = self._fits(w, s)
            if fits:
                w.spawns = sorted(w.spawns + [s], key=lambda sp: (sp.tick, sp.track_id))
                w.alive = fits
                w.near_natural = w.near_natural or s.near_natural
                return
            if dup:
                return
            self._close(w, tick)
        sets = self.families.get(s.bloon, [])
        if not sets:
            return  # not a sendable type (a child or a misread)
        same = next((x for x in reversed(self.waves) if x.bloon == s.bloon and not x.uncertain), None)
        if same is not None and s.tick < same.spawns[-1].tick + 1 + min(si.first_delay for si in sets) - self.tol:
            return  # too soon after the last wave of its type for another one: a second track of that wave
        alive = {si.name: [0] for si in sets}
        prev = next((x for x in reversed(self.waves) if x.emitted_tick is not None and x.bloonset), None)
        if prev is not None:
            psi = next(si for si in self.families[prev.bloon] if si.name == prev.bloonset)
            last = prev.first_tick + psi.span
            # the next head starts the tick after the previous wave's last spawn: first spawn >= last + 1 + delay
            keep = {n: i for n, i in alive.items()
                    if s.tick >= last + 1 + next(si.first_delay for si in sets if si.name == n) - self.tol}
            if keep:
                alive = keep
        w = InferredSend(len(self.waves), s.bloon, [s], alive, near_natural=s.near_natural, created_tick=tick,
                         excluded={si.name for si in sets if si.name not in alive})
        self.waves.append(w)
        self._open[s.bloon] = w

    def _prune(self, w: InferredSend, tick: int) -> None:
        """Drop candidates that predict at least two more bloons than seen that should be visible by now; close the
        wave once every candidate's last bloon should have been seen."""
        sets = {si.name: si for si in self.families.get(w.bloon, ())}
        horizon = tick - 1 - self.vis_lat(w.bloon)
        deficits = {}
        for name, idx in w.alive.items():
            si = sets[name]
            anchor = self._anchor(w, si, idx)
            predicted = sum(1 for r in si.rel if anchor + r <= horizon)
            deficits[name] = predicted - len(idx)
        keep = {n: i for n, i in w.alive.items() if deficits[n] < 2}
        if not keep:  # nothing fits the count: keep the closest
            m = min(deficits.values())
            keep = {n: i for n, i in w.alive.items() if deficits[n] == m}
        w.alive = keep
        if all(self._anchor(w, sets[n], i) + sets[n].span + self.tol < horizon for n, i in w.alive.items()):
            self._close(w, tick)

    def _close(self, w: InferredSend, tick: int) -> None:
        w.closed = True
        if self._open.get(w.bloon) is w:
            del self._open[w.bloon]
        if w.emitted_tick is None:
            self._emit_check(w, tick, final=True)

    def _min_delay(self, w: InferredSend) -> int:
        """Shortest first-spawn delay of the sets still possible for ``w`` (also after it was listed: a one-bloon
        wave listed as the cheaper of two sets may be the other one)."""
        sets = {si.name: si for si in self.families.get(w.bloon, ())}
        return min((sets[n].first_delay for n in w.alive if n in sets), default=0)

    def _strength(self, w: InferredSend) -> tuple:
        return (self.is_moab(w.bloon), w.count, -w.created_tick)

    def _conflicted(self, w: InferredSend) -> bool:
        """Sent waves never overlap: the next head starts the tick after the previous wave's last spawn, so a wave's
        first spawn is at least ``last + 1 + first delay`` (``conflict_tol`` of slack). A wave that breaks this with
        another one of a different type is the weaker of the two (MOAB-class first: pieces of a half-visible blimp;
        then more bloons; then the earlier) or loses to one already emitted; the loser is never emitted."""
        if not w.spawns:
            return False
        wf, wl = w.spawns[0].tick, w.spawns[-1].tick
        for x in self.waves:
            if x is w or x.bloon == w.bloon or x.uncertain or not x.spawns:
                continue
            if x.emitted_tick is None and x.near_natural:
                continue
            xf, xl = x.spawns[0].tick, x.spawns[-1].tick
            (af, al_), (bf, bw) = ((xf, xl), (wf, w)) if xf <= wf else ((wf, wl), (xf, x))
            if bf >= al_ + 1 + self._min_delay(bw) - self.conflict_tol:
                continue
            if x.emitted_tick is not None:
                if self.is_moab(w.bloon) and not self.is_moab(x.bloon):
                    continue  # the blimp is real; the small wave was its pieces (already listed)
                w.uncertain = True
                w.conflict = True
                return True
            if self._strength(w) > self._strength(x):
                x.uncertain = True
                x.conflict = True
                continue
            w.uncertain = True
            w.conflict = True
            return True
        return False

    def _choose(self, w: InferredSend) -> SetInfo:
        sets = {si.name: si for si in self.families[w.bloon]}
        al = [sets[n] for n in w.alive]
        return min(al, key=lambda si: (-len(w.alive[si.name]), si.cost, si.name))

    def _emit_check(self, w: InferredSend, tick: int, *, final: bool = False) -> bool:
        if w.emitted_tick is not None or not w.alive:
            return False
        sets = {si.name: si for si in self.families[w.bloon]}
        al = [sets[n] for n in w.alive]
        rr = self.rounds.get(self.round) if self.round is not None else None
        if any(sp.near_natural for sp in w.spawns) and rr is not None and rr.start is None \
                and w.bloon in rr.composition:
            w.uncertain = True  # natural this round, round start unknown
        if w.near_natural:
            if max(si.quantity for si in al) < 3:
                w.uncertain = True
            elif w.count < 3:
                return False
        if not self.is_moab(w.bloon) and all(
                (rec := self.tracks.get(sp.track_id)) is not None and self._in_blimp_shadow(rec) for sp in w.spawns):
            w.uncertain = w.conflict = True  # a blimp found since: these were its pieces
            return False
        if w.uncertain or self._conflicted(w):
            return False
        resolved = len(al) == 1 or all(si.quantity == 1 for si in al) or final
        if not resolved:
            return False
        si = self._choose(w)
        if si.quantity >= 2 and w.count < 2:
            return False  # a lone bloon of a multi-bloon set: wait for a second one (a child or a misread otherwise)
        w.bloonset = si.name
        w.quantity = si.quantity
        w.first_tick = self._anchor(w, si, w.alive[si.name])
        w.emitted_tick = tick
        if self.on_emit is not None:
            self.on_emit(w)
        if final:
            self._late.append(w)
        return True

    def _entries(self, tick: int, new: list[InferredSend]) -> tuple[Entry, ...]:
        late, self._late = self._late, []
        uniq: list[InferredSend] = []
        for w in new + late:
            if all(w is not u for u in uniq):
                uniq.append(w)
        listed = sorted(uniq, key=lambda w: (w.first_tick, w.id))
        out: list[Entry] = []
        sets = {si.name: si for fam in self.families.values() for si in fam}
        for w in listed:
            out.append((int(w.first_tick), str(w.bloonset), w.bloon, self._spawned(sets[w.bloonset], w, tick),
                        int(w.quantity), True))
        head = next((w for w in reversed(self.waves) if w.emitted_tick is not None), None)
        if head is not None and all(head is not w for w in listed):
            si = sets[head.bloonset]
            n = self._spawned(si, head, tick)
            if n < si.quantity:
                out.append((int(head.first_tick), si.name, head.bloon, n, si.quantity, False))
        return tuple(out)

    @staticmethod
    def _spawned(si: SetInfo, w: InferredSend, tick: int) -> int:
        n = sum(1 for r in si.rel if w.first_tick + r <= tick - 1)
        return max(1, min(si.quantity, n))

    def _forget(self, tick: int) -> None:
        for tid in [k for k, t in self.tracks.items() if tick - t.last_tick > 240]:
            if self.history is not None:
                self.history.append(self.tracks[tid])
            del self.tracks[tid]
        for r in [k for k in self.rounds if self.round is not None and k < self.round - 1]:
            del self.rounds[r]
        if len(self.spawns) > 4000:
            del self.spawns[:2000]

    # ---------------------------------------------------------------- reports
    def emitted(self) -> list[InferredSend]:
        return [w for w in self.waves if w.emitted_tick is not None]


def summarize(waves: Sequence[InferredSend]) -> list[str]:
    out = []
    for w in waves:
        tag = w.bloonset or "|".join(sorted(w.alive)) or "?"
        state = ("emitted@%d" % w.emitted_tick) if w.emitted_tick is not None else (
            "conflict" if w.conflict else "uncertain" if w.uncertain else ("open" if not w.closed else "dropped"))
        out.append(f"#{w.id} {w.count}x{w.bloon} t{w.spawns[0].tick} {tag} {state}"
                   + (" near-natural" if w.near_natural else ""))
    return out


__all__ = ["Entry", "InferredSend", "SendInference", "SetInfo", "Spawn", "natural_schedule", "send_families",
           "send_offsets", "summarize"]

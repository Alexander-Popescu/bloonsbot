"""Archived 2026-11-26 from ``bloonsim/players/pro.py`` (rule (i) [ace-phase], last ran in bfdc34f1): the replayed
seat held an Ace's recorded ``flight_path`` presses after the first burst of a series and released each burst when
the sim's plane passed the series' reference point. The game applies event 24 at its tick
(``CNetworkGameController::HandleEvent<24>`` @0x10021d16c: ``SwitchToPath(path, false)`` on a FollowPath plane), so
the replay now plays the presses at their recorded ticks. Revive by moving these pieces back into
``ProReplayPlayer`` (constructor option ``ace_phase``, ``_init_state`` fields, ``_build`` hook
``held = self._group_bursts(todo)``, ``act`` hook ``self._phase(obs, t)`` + ``_sched`` release, ``stats`` counters).

Original module docstring rule:

* (i) [ace-phase] phase-locked Ace re-path (option ``ace_phase``, default on): the Ace's path-button micro is a burst
  of ``TowerCommand flight_path`` presses (presses of one tower at most :data:`ACE_BURST_GAP_TICKS` apart) each time
  the plane reaches the same point of its loop. Replayed at the recorded ticks the bursts drift out of phase with the
  sim's plane. The records carry no plane position, so the phase is the sim's: the first burst of a series (bursts at
  most :data:`ACE_SERIES_GAP_TICKS` apart) keeps its recorded tick, and the plane's position relative to its tower and
  its direction there are the series' reference. Each later burst fires, as a whole (its presses keep their recorded
  spacing), at the first tick its own plane passes the reference point (within :data:`ACE_LOCK_PX`, flying within 45
  degrees of the reference direction) in a window of +-:data:`ACE_PHASE_WINDOW_TICKS` around its recorded tick, and
  not before half the recorded gap after the previous burst fired (``phase_locked``); without a pass in the window it
  fires at the window's end, and without a visible plane or reference at its recorded tick (``phase_fallback``).
"""
# ruff: noqa
import math
from dataclasses import dataclass

ACE_BURST_GAP_TICKS = 45
ACE_SERIES_GAP_TICKS = 900
ACE_PHASE_WINDOW_TICKS = 120
ACE_LOCK_PX = 12.0
ACE_LOCK_COS = math.cos(math.radians(45.0))


@dataclass(slots=True)
class _Series:
    ref_pos: tuple[float, float] | None = None
    ref_dir: tuple[float, float] | None = None


@dataclass(slots=True)
class _Burst:
    k: int
    items: list
    tick: int
    series: _Series
    prev: "_Burst | None" = None
    fired: int | None = None
    locked: bool = False
    at: tuple[float, float] | None = None


class _AcePhaseMixin:
    def _group_bursts(self, todo):
        per = {}
        for it in todo:
            a = it.action
            k = _ref_of(a)
            if k is not None and isinstance(a, A.TowerCommand) and a.command == "flight_path":
                per.setdefault(k, []).append(it)
        held = set()
        for k, items in per.items():
            groups = []
            for it in items:
                if groups and it.tick - groups[-1][-1].tick <= ACE_BURST_GAP_TICKS:
                    groups[-1].append(it)
                else:
                    groups.append([it])
            prev = None
            for g in groups:
                if prev is None or g[0].tick - prev.items[-1].tick > ACE_SERIES_GAP_TICKS:
                    b = _Burst(k=k, items=g, tick=g[0].tick, series=_Series(), fired=g[0].tick)
                else:
                    b = _Burst(k=k, items=g, tick=g[0].tick, series=prev.series, prev=prev)
                    held.update(it.idx for it in g)
                self._bursts.append(b)
                prev = b
        self._bursts.sort(key=lambda b: b.items[0].idx)
        return held

    def _plane(self, obs, k):
        sim = self._placed.get(k)
        if sim is None or k in self._sold:
            return None
        tw = None
        best = None
        for tv in obs.my_board.towers or ():
            if tv.id == sim and tv.kind == "tower":
                tw = tv
            elif tv.kind == "aircraft" and tv.id > sim and (best is None or tv.id < best.id):
                best = tv
        if tw is None or best is None:
            return None
        rel = (float(best.x) - float(tw.x), float(best.y) - float(tw.y))
        return rel if math.hypot(*rel) <= 400.0 else None

    def _release(self, b, t, at, locked):
        shift = t - self._rt(b.items[0])
        b.fired, b.locked, b.at = t, locked, at
        for it in b.items:
            it.tick, it.rnd = self._rt(it) + shift, None
        self._sched.extend(b.items)
        self._sched.sort(key=lambda x: (x.tick, x.idx))
        if locked:
            self.n_phase_locked += 1
        else:
            self.n_phase_fallback += 1

    def _phase(self, obs, t):
        planes = {}
        for k in {b.k for b in self._bursts if b.prev is None and b.series.ref_pos is None or b.fired is None}:
            rel = self._plane(obs, k)
            if rel is None:
                self._air_prev.pop(k, None)
                continue
            pv = self._air_prev.get(k)
            vel = None
            if pv is not None and pv[0] < t:
                n = float(t - pv[0])
                vel = ((rel[0] - pv[1]) / n, (rel[1] - pv[2]) / n)
            self._air_prev[k] = (t, rel[0], rel[1])
            planes[k] = (rel, vel)

        def take_ref(b):
            p = planes.get(b.k)
            if p is None or p[1] is None:
                return
            sp = math.hypot(*p[1])
            if sp > 1e-6:
                b.series.ref_pos = p[0]
                b.series.ref_dir = (p[1][0] / sp, p[1][1] / sp)

        for b in self._bursts:
            bt = self._due_of(b.items[0])
            if b.prev is None:
                if b.series.ref_pos is None and bt is not None and t >= bt and b.at is None:
                    take_ref(b)
                    b.at = planes[b.k][0] if b.k in planes else (math.nan, math.nan)
                continue
            if b.fired is not None or b.prev.fired is None or bt is None:
                continue
            pf = self._rt(b.prev.items[0]) if b.prev.prev is None else b.prev.fired
            earliest = max(bt - ACE_PHASE_WINDOW_TICKS, pf + (b.tick - b.prev.tick) // 2)
            if t < earliest:
                continue
            ser = b.series
            p = planes.get(b.k)
            if ser.ref_pos is None or ser.ref_dir is None or p is None or p[1] is None:
                if t >= bt:
                    if ser.ref_pos is None:
                        take_ref(b)
                    self._release(b, t, p[0] if p is not None else None, False)
                continue
            (rx, ry), (vx, vy) = p
            sp = math.hypot(vx, vy)
            dx, dy = ser.ref_pos[0] - rx, ser.ref_pos[1] - ry
            ux, uy = ser.ref_dir
            if (sp > 1e-6 and math.hypot(dx, dy) <= ACE_LOCK_PX and (vx * ux + vy * uy) / sp >= ACE_LOCK_COS
                    and -1.5 * sp <= (dx * vx + dy * vy) / sp <= 0.5 * sp):
                self._release(b, t, (rx, ry), True)
            elif t >= bt + ACE_PHASE_WINDOW_TICKS:
                self._release(b, t, (rx, ry), False)

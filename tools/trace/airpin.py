"""airpin.py: segment-harness pin for FollowPlayer aircraft (Heli Pilot).

A FollowPlayer aircraft flies to the mouse cursor every frame (CAircraftManager::Input @0x100101ebc: mode 4 and
CInput::PrimaryInputIsMouse -> CAircraft::SetMovementTarget(cursor) @0x10029fe76), and the trace does not record the
cursor. So the harness pins the sim aircraft instead:
* at a tick where the real field shows a new volley from an aircraft (projectiles whose owner is no tower of the
  trace), the sim aircraft is moved so that its own volley (a trial step on a clone) has the real volley's mean
  origin; on the tick before it, it already stands there (its weapon begins firing - finds its target - one tick
  before the shot: COOLDOWN end -> BeginFiring -> WINDUP, FireDelayTime 0 fires on the next tick);
* between volleys it is interpolated linearly to the next volley's position, and parked out of every range on a tick
  where its weapon would begin firing but the real one did not fire on the next tick (no bloon in its real range);
* its own motion (aircraft.update_motion) is skipped. Aircraft in any other flight mode are not touched.
"""
import bisect
import copy
import os

from bloonsim.engine import aircraft as air
from bloonsim.f32 import f32

OX = 256.0  # right field origin (slot 1)
VERBOSE = os.environ.get('PINV', '0') == '1'


class AirPin:
    def __init__(self, trace_path, T):
        from bloonsim.trace.reader import Trace
        tr = Trace.open(trace_path)
        tower_ids, frames_new = set(), []
        seen = set()
        for fr in tr.frames(1):
            for t in fr.towers:
                tower_ids.add(t['id'])
            if fr.tick < T - 1:
                for k in fr.tasks:
                    seen.add(k['id'] if k['is_projectile'] else -1)
                continue
            new = []
            for k in fr.tasks:
                if k['is_projectile'] and k['id'] not in seen:
                    seen.add(k['id'])
                    new.append((k['owner_tower_id'], float(k['x']) - OX, float(k['y'])))
            if new:
                frames_new.append((fr.tick, new))
        self.volley = {}
        for tick, new in frames_new:
            v = [(x, y) for o, x, y in new if o and o not in tower_ids]
            if v:
                self.volley[tick] = v
        self.ticks = sorted(self.volley)
        self.offset = {}  # aircraft id -> (sim volley mean - aircraft position)
        self.last = {}  # aircraft id -> (tick, x, y) of the last pinned position
        self.pinned = set()
        self.parked = None
        self.n_parked = 0
        orig = air.update_motion
        pinned = self.pinned

        def update_motion(side, gd, ctx, a, st):
            if a.id in pinned:
                return
            return orig(side, gd, ctx, a, st)

        air.update_motion = update_motion
        print(f'airpin: {len(self.ticks)} real aircraft volleys from tick {self.ticks[0] if self.ticks else None}')

    @staticmethod
    def _mean(pts):
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))

    def _trial(self, match, gd, a):
        """One step on a clone: (origins of the aircraft's new projectiles, whether one of its weapons began firing)."""
        from bloonsim.engine.phases import Phase
        from bloonsim.engine.towers import WeaponPhase
        from bloonsim.match.match import Match
        from bloonsim.match.snapshot import clone_state
        side = match.state.sides[1]
        before = set(side.tasks)
        was_windup = [w is not None and w.phase == WeaponPhase.WINDUP for w in a.weapons]
        opts = {}
        rr = match.phase_overrides.get(Phase.APPLY_ACTIONS)
        if rr is not None and not isinstance(rr, str):
            opts['phase_overrides'] = {Phase.APPLY_ACTIONS: copy.deepcopy(rr)}
        tm = Match(clone_state(match.state, drop_events=True), gd, **opts)
        tm.step()
        cs = tm.state.sides[1]
        out = []
        for tid, k in cs.tasks.items():
            if tid in before or getattr(k, 'kind', '') != 'projectile' or getattr(k, 'owner_tower', None) != a.id:
                continue
            out.append((float(k.prev_x), float(k.prev_y)))
        ca = cs.towers.get(a.id)
        began = False
        if ca is not None:
            began = any(w is not None and w.phase == WeaponPhase.WINDUP and not (i < len(was_windup) and was_windup[i])
                        for i, w in enumerate(ca.weapons))
        return out, began

    def _target_pos(self, a, t):
        m = self._mean(self.volley[t])
        k = self.offset.get(a.id, (0.0, 0.0))
        return m, (f32(m[0] - k[0]), f32(m[1] - k[1]))

    def before_step(self, match, gd, t):
        side = match.state.sides[1]
        planes = [a for a in side.towers.values() if a.kind == 'aircraft' and air.state(a).mode == air.FOLLOW_PLAYER]
        self.pinned.clear()
        if not planes:
            return
        a = planes[0]
        self.pinned.add(a.id)
        if t in self.volley:
            m, (a.x, a.y) = self._target_pos(a, t)
            res = None
            for _ in range(2):
                s, _b = self._trial(match, gd, a)
                if not s:
                    break
                n = min(len(s), len(self.volley[t]))
                sm, mm = self._mean(s[:n]), self._mean(self.volley[t][:n])
                res = (mm[0] - sm[0], mm[1] - sm[1])
                p0 = (a.x, a.y)
                a.x, a.y = f32(a.x + res[0]), f32(a.y + res[1])
                self.offset[a.id] = (sm[0] - p0[0], sm[1] - p0[1])
                if abs(res[0]) < 1e-4 and abs(res[1]) < 1e-4:
                    break
            if VERBOSE:
                print(f'airpin t{t}: {len(self.volley[t])} real / pos {a.x + OX:.4f},{a.y:.4f} residual {res}')
            self.last[a.id] = (t, a.x, a.y)
            return
        if t + 1 in self.volley:  # BeginFiring tick of the next volley: stand where the volley will start
            _, (a.x, a.y) = self._target_pos(a, t + 1)
            return
        if a.id not in self.last:
            self.last[a.id] = (t, a.x, a.y)
        i = bisect.bisect_right(self.ticks, t)
        if i < len(self.ticks):
            t1 = self.ticks[i]
            _, p1 = self._target_pos(a, t1)
            t0, x0, y0 = self.last[a.id]
            f = (t - t0) / float(t1 - t0) if t1 > t0 else 1.0
            a.x, a.y = f32(x0 + (p1[0] - x0) * f), f32(y0 + (p1[1] - y0) * f)
        s, began = self._trial(match, gd, a)
        if s or began:
            # the real aircraft did not fire on the next tick although the sim weapon would begin firing now: no
            # bloon was in its real range -> park it out of every range for this tick's weapon pass
            self.parked = (a, a.x, a.y)
            self.n_parked += 1
            a.x, a.y = f32(-5000.0), f32(-5000.0)
            if VERBOSE:
                print(f'airpin t{t}: parked (sim would begin firing, real did not fire)')

    def after_step(self):
        if self.parked is not None:
            a, x, y = self.parked
            a.x, a.y = x, y
            self.parked = None

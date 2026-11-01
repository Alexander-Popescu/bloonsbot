"""Dartling Gun against a real Sandbox trace (round 2).  [VERIFY][tv2-dartling]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, world x - 256 = sim x). Tower 638: placed 22854, 1/0..4/0 (Ray of Doom at 22995); tower 639: placed 23692,
0/1..0/4 (BADS at 23749). Forced-bloon replay: every tick the sim's bloons are replaced by the trace's (same ids), the
tower is placed / upgraded on the trace's ticks with its trace RNG seed. The manual aim point (mouse) is not in the
trace: its direction is derived from the launch position of the tower's tasks born that tick (the tower angle is the
direction to the aim point, CBaseTower::SetManualTargetPosition @0x1002b2430) and set before that tick, except for
tower 638's first two shots, which must come from the placement default aim (pos + (1, 0)).

Pinned fixes:
* CWeapon::Fire 0x10036decb / 0x10036e0df: a manual-mode tower fires along aim - tower position from its launch
  position (not at its weapon's bloon target);
* RotatesToTarget false (CBaseTower+0x261): the Dartling never turns towards its target bloon; its angle (launch
  position) follows SetManualTargetPosition; placement sets the aim to pos + (1, 0) (event 15, 0x10021c6a3);
* CProjectile::FireAt spread on the fire vector in float32 (GetAngleFromVector2 + spread -> GetVector2FromAngle).
Checked: weapon state / timer / shots every tick, tower RNG every tick, every projectile's spawn tick, spawn point,
path (within 2e-3 px: the game integrates in world coordinates, x + 256, so float32 rounding drifts ~1 ulp per few
ticks), pierce and death tick, MultiFire (BADS 3-rocket fan), and the Ray of Doom's hits (damage calls per tick).
"""

from __future__ import annotations

import math

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
#: tower id -> (first tick, last tick, ticks whose aim comes from the placement default)
WINDOWS = {638: (22854, 23060, (22855, 22868)), 639: (23692, 23770, ())}


@pytest.fixture(scope="module")
def frames(game_data_root):
    path = require_trace(trace_path(f"validation/{TRACE}"))
    from bloonsim.trace.reader import Trace

    tr = Trace.open(path)
    want = set()
    for lo, hi, _ in WINDOWS.values():
        want.update(range(lo, hi + 1))
    out = {}
    for fr in tr.frames(1):
        if fr.tick in want:
            out[fr.tick] = fr
        if fr.tick > max(want):
            break
    return out, dict(tr.classes)


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _aims(F, cls, tid, skip):
    seen, out = set(), {}
    for t in sorted(F):
        tw = next((x for x in F[t].towers if x["id"] == tid and not x["removed"]), None)
        for k in F[t].tasks:
            key = (k["vtable"], k["id"], k["ptr"])
            if k["owner_tower_id"] != tid or key in seen:
                continue
            seen.add(key)
            if tw is None or cls.get(k["vtable"]) not in ("11CProjectile", "14CMultiFireTask") or t in skip:
                continue
            rx, ry = k["x"] - tw["x"], k["y"] - tw["y"]
            if abs(math.hypot(rx, ry) - 35.0) < 0.01:
                out.setdefault(t, math.atan2(ry, rx))
    return out


def _replay(F, cls, gd, tid):
    import numpy as np

    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import damage as DM
    from bloonsim.engine import towers as T
    from bloonsim.engine.phases import Phase
    from bloonsim.f32 import f32
    from bloonsim.match.actions import SetAimPoint
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.view import bloon_name

    lo, hi, skip = WINDOWS[tid]
    aims = _aims(F, cls, tid, skip)
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartlingGun",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True,
                      hand_aim="off")  # [dec-aim] a real trace: recorded aims only
    tindex = eb.tables(gd).index
    st = {"sim": None, "prev_hp": {}, "tick": None}
    dmg = []

    def bloons_override(ms, gd_, ctx):
        if ctx.slot != 1:
            return
        side = ms.sides[1]
        fr = F[st["tick"]]
        rt = next((t for t in fr.towers if t["id"] == tid and not t["removed"]), None)
        if rt is not None and st["sim"] is None:
            t = T.create_tower(side, gd, ctx, "DartlingGun", f32(rt["x"] - OX), f32(rt["y"]), owner=1, price_paid=750.0)
            t.rng_state = int(rt["rng"])
            st["sim"] = t.id
        if rt is not None:
            t = side.towers[st["sim"]]
            while (t.p1, t.p2) != (rt["ul0"], rt["ul1"]):
                T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < rt["ul0"] else 1, 0.0)
        rows = []
        prev = st["prev_hp"]
        st["prev_hp"] = {b["id"]: b["health"] for b in fr.bloons if not b["removed"]}
        for b in fr.bloons:
            if b["removed"]:
                continue
            ti = tindex[bloon_name(b["type"])]
            m = b["status_mask"]
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=prev.get(b["id"], b["health"]), max_health=b["max_health"], route=b["path_index"],
                             distance=b["distance"], x=f32(b["x"] - OX), y=f32(b["y"]),
                             camo=bool(m & STATUS_FLAGS["Camo"]), regrow=bool(m & STATUS_FLAGS["Regen"]),
                             sent=False, natural=False))
        rows.sort(key=lambda r: r["id"])
        nb = eb.BloonTable()
        nb.append_rows(rows)
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    orig = DM.apply_damage

    def log_damage(side_, gd_, ctx_, row, amount, dtype, **kw):
        if ctx_.slot == 1:
            dmg.append(st["tick"])
        return orig(side_, gd_, ctx_, row, amount, dtype, **kw)

    DM.apply_damage = log_damage
    try:
        match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
        side = match.state.sides[1]
        ticks, sim_proj = [], {}
        for tick in range(lo, hi + 1):
            st["tick"] = tick
            if st["sim"] is not None and tick in aims:
                tw = side.towers[st["sim"]]
                a = aims[tick]
                match.submit(1, [SetAimPoint(tw.id, f32(tw.x + 100.0 * math.cos(a)), f32(tw.y + 100.0 * math.sin(a)))],
                             at_tick=match.state.tick)
            match.step()
            tw = side.towers[st["sim"]]
            ticks.append((tick, tw.rng_state & 0xFFFFFFFF,
                          {w.slot: (int(w.phase), float(w.timer), w.shots_this_round) for w in tw.weapons if w}))
            for k in side.tasks.values():
                if getattr(k, "kind", "") == "projectile" and k.owner_tower == tw.id:
                    sim_proj.setdefault(k.id, []).append((tick, float(k.x) + OX, float(k.y), k.pierce_left, k.alive))
    finally:
        DM.apply_damage = orig
    return ticks, sim_proj, dmg, aims


def _real_proj(F, cls, tid):
    out = {}
    for t in sorted(F):
        for k in F[t].tasks:
            key = (k["vtable"], k["id"], k["ptr"])
            if cls.get(k["vtable"]) != "11CProjectile":
                continue
            # owner 0: tasks of a weapon replaced by an upgrade (verify1)
            if k["owner_tower_id"] == tid or (k["owner_tower_id"] == 0 and key in out):
                out.setdefault(key, []).append((t, k["x"], k["y"], k["pierce"], not k["dead"]))
    return out


@pytest.mark.parametrize("tid", sorted(WINDOWS))
def test_dartling_matches_trace(frames, sgd, tid):
    F, cls = frames
    lo, hi, _ = WINDOWS[tid]
    ticks, sim_proj, dmg, aims = _replay(F, cls, sgd, tid)
    assert aims
    # weapons and RNG, every tick
    for tick, rng, ws in ticks:
        rt = next(t for t in F[tick].towers if t["id"] == tid)
        assert rt["rng"] == rng, tick
        for w in rt["weapons"]:
            if w["slot"] in (0, 1, 2):
                s = ws[w["slot"]]
                assert (w["state"], w["shots"]) == (s[0], s[2]), (tick, w["slot"])
                assert abs(w["timer"] - s[1]) < 1e-5, (tick, w["slot"])
    # projectiles: spawn tick, path, pierce, death
    real = _real_proj({t: F[t] for t in range(lo, hi + 1)}, cls, tid)
    real = [tr for tr in real.values() if tr[0][0] < hi - 2]
    sim = [tr for tr in sim_proj.values() if tr[0][0] < hi - 2]
    from collections import Counter

    assert Counter(tr[0][0] for tr in real) == Counter(tr[0][0] for tr in sim)
    assert len(real) >= (12 if tid == 638 else 10)

    def death(tr):
        return next((r[0] for r in tr if not r[4]), tr[-1][0] + 1)

    for rt in real:
        if len(rt) == 1:
            continue
        cands = [s for s in sim if s[0][0] == rt[0][0]]
        i = 1 if rt[1][4] else 0  # pair by the first moved position (by the spawn point if it died at once)
        st = min(cands, key=lambda s: math.hypot(s[min(i, len(s) - 1)][1] - rt[i][1],
                                                 s[min(i, len(s) - 1)][2] - rt[i][2]))
        sd = {r[0]: r for r in st}
        if rt[-1][0] < hi:
            assert death(rt) == death(st), rt[0][0]
        for t, x, y, pc, alive in rt:
            if not alive:
                break
            s = sd.get(t)
            assert s is not None and s[4], (rt[0][0], t)
            assert pc == s[3], (rt[0][0], t)
            assert math.hypot(x - s[1], y - s[2]) < 2e-3, (rt[0][0], t)
    # Ray of Doom (638 from 22996): one RayIntersect damage per fire, the same ticks as the game's ApplyDamage tasks
    real_dmg = Counter(t for t in range(lo, hi + 1) for k in F[t].tasks
                       if k["owner_tower_id"] == tid and cls.get(k["vtable"]) == "16CApplyDamageTask")
    assert Counter(dmg) == real_dmg
    if tid == 638:
        rays = [t for t in range(lo, hi + 1) for k in F[t].tasks
                if k["owner_tower_id"] == tid and cls.get(k["vtable"]) == "20CRayIntersectionTask"]
        assert len(rays) >= 20 and all(real_dmg[t] == 1 for t in rays)


def test_aim_point_derived_from_launch_points(sgd):
    """trace.inputs AIM_DERIVERS["ManualPassive"]: a shot's new projectile at the launch point gives the aim
    direction (tower + 100 * direction); an unchanged direction emits nothing; a shot without one (Ray of Doom)
    keeps the aim."""
    from bloonsim.match.actions import PlaceTower, SetAimPoint
    from bloonsim.trace.inputs import derive_actions
    from bloonsim.trace.reader import Frame

    class N:
        def tower(self, flag):
            return "DartlingGun"

    def tw(shots):
        return dict(id=7, type=1, x=300.0, y=200.0, ul0=0, ul1=0, target_mode=0x80, removed=0, rng=5,
                    weapons=[dict(slot=0, manual=0, shots=shots)])

    def proj(pid, x, y, px=None, py=None):
        return dict(vtable=1, id=pid, ptr=pid, owner_tower_id=7, is_projectile=1, x=x, y=y,
                    px=x if px is None else px, py=y if py is None else py)

    frames = [Frame(slot=1, tick=1, frame={}, towers=[tw(0)]),
              Frame(slot=1, tick=2, frame={}, towers=[tw(1)], tasks=[proj(1, 335.0, 200.0)]),  # +x
              Frame(slot=1, tick=3, frame={}, towers=[tw(2)], tasks=[proj(1, 344.0, 200.0, 335.0, 200.0),
                                                                     proj(2, 300.0, 235.0)]),  # straight down
              Frame(slot=1, tick=4, frame={}, towers=[tw(3)], tasks=[proj(2, 300.0, 244.0, 300.0, 235.0),
                                                                     proj(3, 300.0, 235.0)]),  # unchanged
              Frame(slot=1, tick=5, frame={}, towers=[tw(4)], tasks=[])]  # a ray: nothing
    acts, _ = derive_actions(frames, N(), sgd, loadouts=((), ("DartlingGun",)))
    got = [(a.tick, a.action) for a in acts]
    assert isinstance(got[0][1], PlaceTower)
    aims = [(t, (a.x, a.y)) for t, a in got if isinstance(a, SetAimPoint)]
    assert [t for t, _ in aims] == [2, 3]
    assert aims[0][1] == pytest.approx((400.0, 200.0)) and aims[1][1] == pytest.approx((300.0, 300.0))


def test_placement_aim_and_no_rotation(sgd):
    """Placement aim pos + (1, 0) (ManualPassive) and the tower angle that follows SetAimPoint; RotatesToTarget false."""
    from bloonsim.match.actions import SetAimPoint
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartlingGun", "MortarTower"))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=sgd.rules.ruleset, sandbox=True,
                      hand_aim="off")  # [dec-aim] the real game's default aim
    sc = Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                  players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(0.0, 0.0, 100, towers=(
                      TowerSpec("DartlingGun", 200.0, 250.0, ()), TowerSpec("MortarTower", 100.0, 100.0, ())))))
    m = Match.from_state(build_state(sc, sgd), sgd)
    side = m.state.sides[1]
    d, mo = sorted(side.towers.values(), key=lambda t: t.type_name)
    assert d.type_name == "DartlingGun" and mo.type_name == "MortarTower"
    assert d.aim_point == (201.0, 250.0) and d.flags["rot_game"] == 90.0 and d.flags["can_rotate"] is False
    assert mo.aim_point == (100.0, 99.0)
    m.submit(1, [SetAimPoint(d.id, 200.0, 300.0)])
    m.step()
    assert d.flags["rot_game"] == 180.0  # straight down (+y): atan2 90 deg + 90

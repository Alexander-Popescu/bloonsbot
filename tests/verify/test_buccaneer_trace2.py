"""[tv2-bucc] Monkey Buccaneer path 2 (Grape Shot, Crows Nest, Cannon Ship, Monkey Pirates) + 1/4, 2/4 against the
real Sandbox trace btdb_20261017_030424_wattle_resorts (right field, tower 622, ticks 15577..15889).

Fixes pinned here (shared engine code, not Buccaneer-specific):
* Forward movement adds its step to the **world** position (side frame + FIELD_ORIGIN; ``_step_world``, found
  independently by tv2-dart): the trace's grape x grows by exactly 2.292175 per tick (world float32), the side-frame
  sum alternated 2.292145 / 2.292175.
* MultiFire ``Offsets`` (CMultiFireTask::FireShots 0x100417ec5-0x100417f6e): ``a = (local + pi/2) + angle[i]``,
  ``len = sqrtf(x*x + y*y)``, ``origin + len * (cosf a, sinf a)`` in float32, added on the world position.
"""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.f32 import f32

TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/"
             "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace")
TID, T0, T1 = 622, 15570, 15895
OX = 256.0
TOWER = (340.5022888183594, 145.81362915039062)  # world
#: (fire tick, target bloon world position, real dart spawn world position) of the base dart (Offsets [0, -21])
DARTS = [
    (15578, (357.57855224609375, 199.14398193359375), (346.9061584472656, 165.81338500976562)),
    (15640, (328.06103515625, 255.64923095703125), (338.1387023925781, 166.68019104003906)),
    (15702, (316.57012939453125, 57.40318298339844), (335.01519775390625, 125.54315948486328)),
    (15750, (348.6414794921875, 95.2486343383789), (343.839599609375, 125.08050537109375)),
    (15846, (373.5411376953125, 169.59963989257812), (357.54498291015625, 158.08335876464844)),
]
#: still differs: the 15798 dart's spawn y is one world ulp low (offset needs the local angle 1-2 ulp higher; matches
#: when the target bloon's y is 1 ulp higher than recorded -> the bloon position the tower saw, not the offset chain)
KNOWN_SPAWN_ULP = {15798}


def test_world_step_rounds_on_the_world_position():
    from bloonsim.engine.projectiles import _step_world

    side = SimpleNamespace(map_side="right")
    p = SimpleNamespace(x=100.0, y=50.0, private={})
    # 356 + 1e-5 rounds back to 356 on the world ulp (3e-5); the side-frame sum would give 100.00001
    _step_world(side, p, f32(1e-5), 0.0)
    assert (p.x, p.y) == (100.0, 50.0)
    assert f32(100.0 + f32(1e-5)) != 100.0
    # over the other field (world x 25, side frame -231) the world value is kept beside the coarser side value
    q = SimpleNamespace(x=f32(f32(25.123456) - 256.0), y=10.0, private={"wpos": (f32(25.123456), 10.0)})
    _step_world(side, q, f32(0.1), 0.0)
    assert q.private["wpos"][0] == f32(f32(25.123456) + f32(0.1))
    assert q.x == f32(q.private["wpos"][0] - 256.0)
    _step_world(side, q, f32(0.1), 0.0)  # reused while the side value is its rounding
    assert q.private["wpos"][0] == f32(f32(f32(25.123456) + f32(0.1)) + f32(0.1))


def test_multifire_offset_spawn_matches_the_trace_darts():
    from bloonsim.engine.aircraft import _atan2, _wrap_0_2pi
    from bloonsim.engine.tasks.core import _offset_vec

    tx, ty = TOWER
    for t, (bx, by), (rx, ry) in DARTS:
        local = _wrap_0_2pi(_atan2(f32(by - ty), f32(bx - tx)))
        dx, dy = _offset_vec((0, -21), local)
        assert (f32(tx + dx), f32(ty + dy)) == (f32(rx), f32(ry)), t


def _replay():
    """Forced-bloon replay: the sim's BLOONS phase is replaced by the trace's bloons (ids kept); the Buccaneer is
    placed / upgraded / sold at the trace's ticks. Returns per-tick (real, sim) weapon states and projectile tracks."""
    import numpy as np

    from bloonsim.constants import DEFAULT_RULESET, STATUS_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import towers as T
    from bloonsim.engine.phases import Phase
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    tr = Trace.open(TRACE)
    st = trace_setup(tr, load_game_data(), fit_map=False)
    gd = load_game_data(None, st.mode or "Sandbox", st.ruleset or DEFAULT_RULESET)
    loads = [Loadout(tuple(st.towers[i]) or ("DartMonkey",), ()) for i in (0, 1)]
    if "MonkeyBuccaneer" not in loads[1].towers:
        loads[1] = Loadout(loads[1].towers + ("MonkeyBuccaneer",), ())
    cfg = MatchConfig(map_name=st.map_name, loadouts=tuple(loads), seed=0, map_sides=st.map_sides,
                      mode=st.mode or "Sandbox", ruleset=st.ruleset or DEFAULT_RULESET, sandbox=True)
    tindex = eb.tables(gd).index
    S = {"frame": None, "sim": None, "sold": False, "prev_hp": {}}

    def bloons_override(ms, gd_, ctx):
        side = ms.sides[ctx.slot]
        if ctx.slot != 1:
            return
        fr = S["frame"]
        rt = next((t for t in fr.towers if t["id"] == TID and not t["removed"]), None)
        if rt is not None and S["sim"] is None:
            t = T.create_tower(side, gd, ctx, "MonkeyBuccaneer", f32(rt["x"] - OX), f32(rt["y"]), owner=1,
                               price_paid=450.0)
            t.rng_state = int(rt["rng"])
            S["sim"] = t.id
        if S["sim"] is not None and rt is None and not S["sold"]:
            T.remove_tower(side, ctx, S["sim"])
            S["sold"] = True
        if rt is not None:
            t = side.towers[S["sim"]]
            while (t.p1, t.p2) != (rt["ul0"], rt["ul1"]):
                T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < rt["ul0"] else 1, 0.0)
            mode = MODE_BY_FLAG.get(rt["target_mode"])
            if mode and mode != t.targeting:
                t.targeting = mode
        prev = S["prev_hp"]
        S["prev_hp"] = {b["id"]: b["health"] for b in fr.bloons if not b["removed"]}
        rows = []
        for b in fr.bloons:
            if b["removed"]:
                continue
            ti = tindex[bloon_name(b["type"])]
            m = b["status_mask"]
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=prev.get(b["id"], b["health"]), max_health=b["max_health"],
                             route=b["path_index"], distance=b["distance"], x=f32(b["x"] - OX), y=f32(b["y"]),
                             camo=bool(m & STATUS_FLAGS["Camo"]), regrow=bool(m & STATUS_FLAGS["Regen"]),
                             sent=False, natural=False))
        rows.sort(key=lambda r: r["id"])
        routes = eb.field_routes(side, gd, ctx)
        ug = eb.tables(gd).can_go_underground
        for r in rows:
            rr = routes.get(int(r["route"]))
            if rr is not None and rr.underground and ug[r["type_idx"]]:
                r["underground"] = bool(rr.underground_mask(np.array([r["distance"]], dtype=np.float32))[0])
        nb = eb.BloonTable()
        nb.append_rows(rows)
        # hit rings carry over; a new bloon (child) inherits the ring of the parent that vanished this tick
        old = side.bloons
        new_ids = set(nb.id[: nb.n].tolist())
        gone = [(int(old.route[i]), float(old.distance[i]), old.hit_ring[int(old.id[i])]) for i in range(old.n)
                if int(old.id[i]) not in new_ids and int(old.id[i]) in old.hit_ring]
        for r in rows:
            if r["id"] in old.hit_ring:
                nb.hit_ring[r["id"]] = list(old.hit_ring[r["id"]])
            elif r["id"] not in prev and gone:
                cand = [g for g in gone if g[0] == r["route"] and abs(g[1] - r["distance"]) < 40]
                if cand:
                    nb.hit_ring[r["id"]] = list(min(cand, key=lambda g: abs(g[1] - r["distance"]))[2])
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
    ticks, real_p, sim_p, hits = [], {}, {}, []
    hp_before = {}
    for fr in tr.frames(1):
        if fr.tick < T0:
            continue
        if fr.tick > T1:
            break
        S["frame"] = fr
        match.step()
        side = match.state.sides[1]
        tw = side.towers.get(S["sim"]) if S["sim"] is not None else None
        rt = next((t for t in fr.towers if t["id"] == TID and not t["removed"]), None)
        if rt is not None and tw is not None:
            ticks.append((fr.tick,
                          {w["slot"]: (w["state"], round(w["timer"], 4), w["target_id"], w["shots"]) for w in rt["weapons"]},
                          {w.slot: (int(w.phase), round(float(w.timer), 4), w.target or 0, w.shots_this_round)
                           for w in tw.weapons if w is not None}, rt["rng"], tw.rng_state & 0xFFFFFFFF))
        for k in fr.tasks:
            if k["owner_tower_id"] == TID and k["is_projectile"]:
                real_p.setdefault(k["id"], []).append((fr.tick, k["x"], k["y"], k["pierce"], bool(k["dead"])))
        if S["sim"] is not None:
            for k in side.tasks.values():
                if getattr(k, "kind", "") == "projectile" and k.owner_tower == S["sim"]:
                    sim_p.setdefault(k.id, []).append((fr.tick, f32(k.x + OX), k.y, k.pierce_left, not k.alive))
        b = side.bloons
        alive = {x["id"] for x in fr.bloons if not x["removed"]}
        sim_hit = {int(b.id[i]) for i in range(b.n) if int(b.id[i]) in alive and
                   (bool(b.popped[i]) or float(b.health[i]) < hp_before.get(int(b.id[i]), float(b.health[i])))}
        real_hit = {x["id"] for x in fr.bloons if not x["removed"] and
                    (x["flags"][4] or x["health"] < hp_before.get(x["id"], x["health"]))}
        hits.append((fr.tick, real_hit, sim_hit))
        hp_before = {x["id"]: x["health"] for x in fr.bloons if not x["removed"]}
    return ticks, real_p, sim_p, hits


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real Sandbox trace not present (git-ignored)")
def test_path2_buccaneer_matches_the_trace_tick_for_tick():
    ticks, real_p, sim_p, hits = _replay()
    assert len(ticks) == 312
    for t, rw, sw, rr, sr in ticks:
        assert set(rw) == set(sw), t  # slots: 0 dart, 1 grape, 2 cannon, 3 Monkey Pirates, 4 crows nest
        for s in rw:
            assert rw[s] == sw[s], (t, s)
        assert rr == sr, t
    # projectiles: births, spawn, pierce, every position while alive, death tick
    rb, sb = {}, {}
    for pid, tr in real_p.items():
        rb.setdefault(tr[0][0], []).append(tr)
    for pid, tr in sim_p.items():
        sb.setdefault(tr[0][0], []).append(tr)
    assert sorted(rb) == sorted(sb) and len(real_p) == len(sim_p) == 42
    for t in rb:
        assert len(rb[t]) == len(sb[t]), t
        for rt in rb[t]:
            # grapes share their spawn point: pair on the second position
            j = min(1, len(rt) - 1)
            st = min(sb[t], key=lambda s: math.hypot(s[min(j, len(s) - 1)][1] - rt[j][1],
                                                     s[min(j, len(s) - 1)][2] - rt[j][2]))
            sd = {r[0]: r for r in st}
            tol = 3.1e-5 if t in KNOWN_SPAWN_ULP else 0.0
            assert rt[0][3] == st[0][3], t  # pierce at birth
            for tick, x, y, pc, dead in rt:
                if dead:
                    assert tick not in sd or tick == T1, (t, tick)  # the sim drops it in the tick the game flags it
                    break
                s = sd[tick]
                assert abs(s[1] - f32(x)) <= tol and abs(s[2] - f32(y)) <= tol, (t, tick)
                assert s[3] == pc, (t, tick)
    # bloons hit / popped by the Buccaneer each tick (only tower on the field): grapes, darts, cannon AoE (28 targets)
    assert all(r == s for _, r, s in hits)
    assert max(len(r) for _, r, _ in hits) == 28

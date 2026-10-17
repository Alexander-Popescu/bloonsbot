"""Dart Monkey against the real wattle_resorts Sandbox trace (round 2).  [VERIFY][tv2-dart]

Forced-bloon replay (the sim's BLOONS phase is replaced by the trace's bloons of the same tick, ids kept; the tower is
placed / upgraded at the trace's ticks with the trace's RNG): weapons, RNG and every dart compared with the game.

Fixes pinned here (both world-vs-side-frame float32 rounding, SHARED engine code):

* ``CBaseTower::GetLaunchPosition`` @0x1002b25ac adds the rotated FirePosition to the WORLD position
  (0x1002b262e-0x1002b264b), so the launch point (and the aim vector target - launch point) rounds on the world
  float32 grid. Tower 606 at 0/4, tick 2399: the centre dart reaches its 100.625 cut-off after exactly 12 steps
  (travelled 100.62503) only from the world-rounded launch point.
* ``CForwardMovement::Process`` @0x1003f4f3e steps the WORLD position (GetPosition +0x108 ``addps`` step,
  SetPosition +0x58): darts are exact on the world grid (Juggernaut balls drifted up to 8e-4 px in 53 steps), also
  over the other field (world x < 128 on the right field, finer than the side frame can hold).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from bloonsim.f32 import f32

NAME = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
TRACE = Path(__file__).resolve().parents[2] / "game_data" / "traces" / "validation" / NAME
if not TRACE.exists():  # the worktree sits two levels below the repo root
    TRACE = Path(__file__).resolve().parents[4] / "game_data" / "traces" / "validation" / NAME
SLOT, OX = 1, 256.0


def test_world_step_is_exact_over_the_other_field():
    """A right-field dart at world x ~ 27.6 (side-frame x ~ -228.4) moves exactly as the world float32 sum."""
    from types import SimpleNamespace

    from bloonsim.engine.projectiles import _step_world

    side = SimpleNamespace(map_side="right")
    p = SimpleNamespace(x=f32(27.623092651367188 - 256.0), y=f32(100.0), private={})
    wx = f32(27.623092651367188)
    p.private["wpos"] = (wx, f32(100.0))
    p.x = f32(wx - 256.0)
    sx = f32(-4.3956298828125)
    for _ in range(20):
        _step_world(side, p, sx, 0.0)
        wx = f32(wx + sx)
        assert p.private["wpos"][0] == wx
        assert p.x == f32(wx - 256.0)


def _replay(tower_id: int, t_end: int):
    from bloonsim.constants import DEFAULT_RULESET, STATUS_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import towers as T
    from bloonsim.engine.phases import Phase
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    gd = load_game_data(None, "Sandbox", DEFAULT_RULESET)
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",), ()), Loadout(("DartMonkey",), ())),
                      seed=0, map_sides=("left", "right"), mode="Sandbox", ruleset=DEFAULT_RULESET, sandbox=True)
    tindex = eb.tables(gd).index
    st = {"fr": None, "sim": None, "prev_hp": {}}

    def bloons_override(ms, gd_, ctx):
        if ctx.slot != SLOT:
            return
        side = ms.sides[SLOT]
        fr = st["fr"]
        rt = next((t for t in fr.towers if t["id"] == tower_id and not t["removed"]), None)
        if rt is not None:
            if st["sim"] is None:
                t = T.create_tower(side, gd, ctx, "DartMonkey", f32(rt["x"] - OX), f32(rt["y"]), owner=SLOT,
                                   price_paid=200.0)
                t.rng_state = int(rt["rng"])
                st["sim"] = t.id
            t = side.towers[st["sim"]]
            while (t.p1, t.p2) != (rt["ul0"], rt["ul1"]):
                T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < rt["ul0"] else 1, 0.0)
            t.targeting = MODE_BY_FLAG.get(rt["target_mode"]) or t.targeting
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
        routes = eb.field_routes(side, gd, ctx)
        ug = eb.tables(gd).can_go_underground
        for r_ in rows:
            rr = routes.get(int(r_["route"]))
            if rr is not None and rr.underground and ug[r_["type_idx"]]:
                r_["underground"] = bool(rr.underground_mask(np.array([r_["distance"]], dtype=np.float32))[0])
        old = side.bloons
        nb = eb.BloonTable()
        nb.append_rows(rows)
        # children (new ids) inherit the hit ring of the parent that vanished this tick (nearest on the same route)
        ids = {r_["id"] for r_ in rows}
        gone = [(int(old.route[i]), float(old.distance[i]), old.hit_ring[int(old.id[i])]) for i in range(old.n)
                if int(old.id[i]) not in ids and int(old.id[i]) in old.hit_ring]
        for r_ in rows:
            if r_["id"] in old.hit_ring:
                nb.hit_ring[r_["id"]] = list(old.hit_ring[r_["id"]])
            elif r_["id"] not in prev and gone:
                cand = [g for g in gone if g[0] == r_["route"] and abs(g[1] - r_["distance"]) < 40]
                if cand:
                    nb.hit_ring[r_["id"]] = list(min(cand, key=lambda g: abs(g[1] - r_["distance"]))[2])
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
    real, sim, wmis = {}, {}, []
    started = False
    for fr in Trace.open(TRACE).frames(SLOT):
        if fr.tick > t_end:
            break
        rt = next((t for t in fr.towers if t["id"] == tower_id and not t["removed"]), None)
        if rt is None and not started:
            continue
        started = True
        st["fr"] = fr
        match.step()
        side = match.state.sides[SLOT]
        t = side.towers.get(st["sim"])
        if rt is not None and t is not None:
            if (rt["rng"] & 0xFFFFFFFF) != (t.rng_state & 0xFFFFFFFF):
                wmis.append((fr.tick, "rng"))
            for w in rt["weapons"]:
                ws = t.weapons[w["slot"]]
                tgt_ok = w["state"] != 1 or w["target_id"] == (ws.target or 0)
                if w["state"] != int(ws.phase) or abs(w["timer"] - ws.timer) > 1e-6 or not tgt_ok:
                    wmis.append((fr.tick, w["slot"]))
        for k in fr.tasks:
            if k["owner_tower_id"] == tower_id and k["is_projectile"]:
                real.setdefault(k["id"], []).append((fr.tick, k["x"], k["y"], k["pierce"], bool(k["dead"])))
        for k in side.tasks.values():
            if getattr(k, "kind", "") == "projectile" and k.owner_tower == st["sim"]:
                sim.setdefault(k.id, []).append((fr.tick, float(f32(k.x + OX)), float(k.y), k.pierce_left,
                                                 not k.alive))
    return real, sim, wmis


def _compare(real, sim):
    """Pair darts by birth tick + first-step position; (unpaired, per-dart (life real, life sim), max in-flight error)."""
    sims = sorted(sim.items(), key=lambda kv: kv[1][0][0])
    used, lives, err = set(), [], 0.0
    for rid, rtr in sorted(real.items(), key=lambda kv: kv[1][0][0]):
        cands = [(sid, s) for sid, s in sims if sid not in used and s[0][0] == rtr[0][0]]
        assert cands, f"real dart {rid} born {rtr[0][0]} has no sim dart"
        i = min(1, len(rtr) - 1)
        sid, s = min(cands, key=lambda c: math.hypot(c[1][min(i, len(c[1]) - 1)][1] - rtr[i][1],
                                                     c[1][min(i, len(c[1]) - 1)][2] - rtr[i][2]))
        used.add(sid)
        sd = {r[0]: r for r in s}
        for r in rtr:
            q = sd.get(r[0])
            if q is not None and not r[4] and not q[4]:
                err = max(err, math.hypot(r[1] - q[1], r[2] - q[2]))
                assert r[3] == q[3], (rid, r, q)
        life = lambda tr: next((x[0] for x in tr if x[4]), tr[-1][0] + 1) - tr[0][0]  # noqa: E731
        lives.append((rtr[0][0], life(rtr), life(s)))
    return len(sim) - len(used), lives, err


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real wattle_resorts Sandbox trace not present (git-ignored)")
def test_triple_darts_cut_off_from_world_rounded_launch_point():
    """Tower 606: 0/0 -> 0/4 (Triple Darts, Super Monkey Fan Club) -> 2/4; 18 darts in 6 volleys."""
    real, sim, wmis = _replay(606, 2720)
    assert wmis == []
    extra, lives, err = _compare(real, sim)
    assert extra == 0 and len(lives) == 18
    assert all(a == b for _, a, b in lives), [x for x in lives if x[1] != x[2]]
    assert (2399, 12, 12) in lives  # the centre dart that needs the world-rounded aim vector
    assert err <= 1e-4


@pytest.mark.slow
@pytest.mark.skipif(not TRACE.exists(), reason="real wattle_resorts Sandbox trace not present (git-ignored)")
def test_juggernaut_balls_move_on_the_world_grid():
    """Tower 605: 0/0 -> 4/0 (Juggernaut) -> 4/2; 6 Juggernaut balls of 53 ticks, exact positions."""
    real, sim, wmis = _replay(605, 1530)
    assert wmis == []
    extra, lives, err = _compare(real, sim)
    assert extra == 0 and len(lives) == 8
    assert all(a == b for _, a, b in lives)
    # exact in the own field; the ball of tick 1386 crosses into world x < 128 where the side frame is coarser
    assert err <= 6e-5

"""[tv2-ace] Monkey Ace against the real Sandbox trace wattle_resorts (slot 1, right field, world origin (256, 0)):
Ace 623 placed at trace tick 16107 (0/4 by 16588), plane 624. Forced-bloon replay: the sim's BLOONS phase is the
trace's bloons of each tick (ids kept); the Ace is placed / upgraded with match actions at the trace's ticks.

Pins: (1) plane positions are summed in world coordinates (the first volley's MultiFire / dart spawn point is bit
exact); (2) projectiles step in world coordinates (``f32.world_add``): every dart position matches while over or near
the field (world x >= 128); (3) Operation: Dart Storm swaps the plane's weapon: the old darts read owner 0 (detached).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from bloonsim.f32 import f32, world_add

TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/"
             "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace")
OX = 256.0


def test_world_add_rounds_in_world_units_and_falls_back_far_off_field():
    # on the right field: the sum is rounded at the world value's precision (290.57... has ulp 2^-15)
    v, d = f32(34.57559204101562), f32(2.694641)
    assert world_add(v, d, OX) == f32(f32(f32(v + OX) + d) - OX)
    assert world_add(v, d, OX) + OX == f32(f32(v + OX) + d)
    # far off-field (world value below origin / 2) the side-local sum is kept
    v2 = f32(-228.4)
    assert world_add(v2, d, OX) == f32(v2 + d)
    assert world_add(v, d, 0.0) == f32(v + d)


def _replay(t0: int, t1: int):
    from bloonsim.constants import DEFAULT_RULESET, STATUS_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import Phase
    from bloonsim.match import actions as A
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup
    from bloonsim.trace.view import bloon_name

    tr = Trace.open(TRACE)
    st = trace_setup(tr, load_game_data(), fit_map=False)
    gd = load_game_data(None, st.mode or "Sandbox", st.ruleset or DEFAULT_RULESET)
    loads = [Loadout(tuple(st.towers[i]) or ("DartMonkey",), ()) for i in (0, 1)]
    if "MonkeyAce" not in loads[1].towers:
        loads[1] = Loadout(loads[1].towers + ("MonkeyAce",), ())
    cfg = MatchConfig(map_name=st.map_name, loadouts=(loads[0], loads[1]), seed=0, map_sides=st.map_sides,
                      mode=st.mode or "Sandbox", ruleset=st.ruleset or DEFAULT_RULESET, sandbox=True)
    tindex = eb.tables(gd).index
    S = {"frame": None, "hp": {}}

    def bloons_override(ms, gd_, ctx):
        if ctx.slot != 1:
            return
        side = ms.sides[1]
        fr = S["frame"]
        prev, S["hp"] = S["hp"], {b["id"]: b["health"] for b in fr.bloons if not b["removed"]}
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
            rt = routes.get(int(r["route"]))
            if rt is not None and rt.underground and ug[r["type_idx"]]:
                r["underground"] = bool(rt.underground_mask(np.array([r["distance"]], dtype=np.float32))[0])
        old = side.bloons
        nb = eb.BloonTable()
        nb.append_rows(rows)
        for r in rows:
            if r["id"] in old.hit_ring:
                nb.hit_ring[r["id"]] = list(old.hit_ring[r["id"]])
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
    ms = match.state
    sim_id, prev, planes = None, None, set()
    real, sim = {}, {}  # tick -> list of projectile records
    for fr in tr.frames(1):
        if fr.tick < t0:
            continue
        if fr.tick > t1:
            break
        S["frame"] = fr
        rt = next((t for t in fr.towers if t["id"] == 623 and not t["removed"]), None)
        acts = []
        if rt is not None and sim_id is None:
            acts.append(A.PlaceTower("MonkeyAce", f32(rt["x"] - OX), f32(rt["y"])))
        elif rt is not None and prev is not None:
            for path, key in ((0, "ul0"), (1, "ul1")):
                acts += [A.UpgradeTower(sim_id, path)] * (rt[key] - prev[key])
        if acts:
            match.submit(1, acts, at_tick=ms.tick)
        n0 = len(ms.action_results)
        match.step()
        side = ms.sides[1]
        for res in ms.action_results[n0:]:
            if isinstance(res.action, A.PlaceTower) and res.accepted:
                sim_id = res.info["tower_id"]
                side.towers[sim_id].rng_state = int(rt["rng"])
        prev = rt
        if sim_id in side.towers:
            planes |= {c for c in side.towers[sim_id].children if side.towers[c].kind == "aircraft"}
        real[fr.tick] = [(k["ptr"], k["x"], k["y"], k["owner_tower_id"]) for k in fr.tasks
                         if k["is_projectile"] and k["owner_tower_id"] in (0, 624) and not k["dead"]]
        sim[fr.tick] = [(k.id, f32(k.x + OX), k.y, bool(k.private.get("weapon_detached")))
                        for k in side.tasks.values()
                        if getattr(k, "kind", "") == "projectile" and k.owner_tower in planes]
    return real, sim


@pytest.fixture(scope="module")
def replay():
    if not TRACE.exists():
        pytest.skip("real Sandbox trace not present (git-ignored)")
    return _replay(16100, 16600)


def test_first_volley_spawns_at_the_world_rounded_plane_position(replay):
    real, sim = replay
    assert len(real[16108]) == len(sim[16108]) == 8
    assert {(x, y) for _, x, y, _ in sim[16108]} == {(290.5755920410156, 168.59593200683594)}
    assert {(x, y) for _, x, y, _ in real[16108]} == {(290.5755920410156, 168.59593200683594)}


def test_darts_bit_exact_while_over_the_field(replay):
    real, sim = replay
    n = 0
    for t in sorted(real):
        rs = sorted((x, y) for _, x, y, _ in real[t] if x >= 128.0)
        ss = sorted((x, y) for _, x, y, _ in sim[t] if x >= 128.0)
        assert rs == ss, t
        n += len(rs)
    assert n > 3000


def test_dart_storm_detaches_the_old_darts(replay):
    real, sim = replay
    # 0/3 bought at trace tick 16582: the live darts of the 16386 / 16525 volleys read owner 0 from then on
    assert sum(1 for *_, o in real[16581] if o == 0) == 0 and sum(1 for *_, d in sim[16581] if d) == 0
    n_real = sum(1 for *_, o in real[16582] if o == 0)
    assert n_real > 0 and sum(1 for *_, d in sim[16582] if d) == n_real

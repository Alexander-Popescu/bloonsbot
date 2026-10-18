"""Boomerang Thrower against a second real Sandbox trace, whole tower lifetimes.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). The only tower on that field in these windows:

* 611: placed 6781 (0/0), path 1 to 4/0 (Glaive Lord, 6856-6873), then 4/1, 4/2; sold 7152. Covers the 4/0 Glaive
  Lord orbit weapon (slot 1: two pierce -1 glaives, ammo cap 1, a new pair the tick after the old pair expires) and
  the Glaive Ricochet chain (the pierce-1 glaive hits, then a 312.5 px/s GoToTarget glaive with pierce 100).
* 612: placed 7791, path 2 to 0/4 (7840-7862), then 1/4, 2/4 (pierce 12); Turbo Charge used at 8273; sold 8517.

Each test starts the sim from the placement frame (tower position, target mode, RNG; bloons copied with route,
distance, health), applies the upgrades / ability on the ticks the trace shows them, injects the natural-round
bloons the trace spawns, and does NOT copy any pops from the game: with one tower on the field every pop is its own.
On every tick the sim must equal the trace in: each weapon's phase, timer and target; the tower RNG; the set of
live bloons (type, path distance, health). Every projectile: same birth tick, initial pierce, pierce each tick,
death tick, position within 2e-4 px. No Sandbox clear buttons were used in these windows.
"""

from __future__ import annotations

import math

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
LIFE = {611: (6781, 370), 612: (7791, 725)}
FIRST_PATH = {611: 0, 612: 1}  # purchase order: 611 path 1 first, 612 path 2 first


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.trace.reader import Trace

    lo = min(s for s, _ in LIFE.values())
    hi = max(s + n for s, n in LIFE.values())
    out = {tid: {} for tid in LIFE}
    for fr in Trace.open(path).frames(1):
        if fr.tick > hi:
            break
        if fr.tick < lo:
            continue
        for tid in LIFE:
            tw = [t for t in fr.towers if t["id"] == tid]
            if tw:
                out[tid][fr.tick] = {"tower": tw[0], "bloons": fr.bloons,
                                     "tasks": [k for k in fr.tasks if k["owner_tower_id"] == tid and k["is_projectile"]]}
    return out


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _replay(F, gd, tid, S, N, *, sandbox=True, core=None, rnd=0):
    """Run the sim from frame S for N ticks; returns (per-tick mismatches, real births, sim births with tracks)."""
    import numpy as np

    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.actions import UpgradeTower, UseAbility
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name, status_names

    T = F[S]["tower"]
    a, b = FIRST_PATH[tid], 1 - FIRST_PATH[tid]
    ul = (T["ul0"], T["ul1"])
    tw = TowerSpec("BoomerangThrower", T["x"] - OX, T["y"], tuple([a] * ul[a] + [b] * ul[b]),
                   targeting=MODE_BY_FLAG[T["target_mode"]], rng_state=int(T["rng"]))
    live = [x for x in F[S]["bloons"] if not x["removed"]]
    specs = []
    for x in live:
        st = status_names(x["status_mask"])
        specs.append(BloonSpec(bloon_name(x["type"]), int(x["path_index"]), float(x["distance"]), camo="Camo" in st,
                               regrow="Regen" in st, health=float(x["health"])))
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("BoomerangThrower",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=sandbox, core=core)
    ms = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, natural_waves="none", trust_positions=True,
                              players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(1e7, 0.0, 100, towers=(tw,))),
                              bloons=((), tuple(specs))), gd)
    side = ms.sides[1]
    tower = next(iter(side.towers.values()))
    for w in T["weapons"]:
        if w["slot"] != 2:
            tower.weapons[w["slot"]].phase = WeaponPhase(w["state"])
            tower.weapons[w["slot"]].timer = float(w["timer"])
    real_of = {int(side.bloons.id[i]): x["id"] for i, x in enumerate(live)}
    m = Match.from_state(ms, gd)
    side = m.state.sides[1]
    seen_b = {x["id"] for x in F[S]["bloons"]}
    seen_k = {k["id"] for k in F[S]["tasks"]}
    known = set(side.tasks)
    bad, real_births, sim_tracks, objs = [], [], {}, {}
    for t in range(S + 1, S + N + 1):
        a_, c_ = F[t - 1]["tower"], F[t]["tower"]
        for path, key in ((0, "ul0"), (1, "ul1")):
            for _ in range(c_[key] - a_[key]):
                m.submit(1, [UpgradeTower(tower.id, path)], at_tick=m.state.tick)
        aw = {w["slot"]: w for w in a_["weapons"]}
        cw = {w["slot"]: w for w in c_["weapons"]}
        if 2 in aw and 2 in cw and (aw[2]["state"], cw[2]["state"]) == (2, 1):
            m.submit(1, [UseAbility(tower.id, 2)], at_tick=m.state.tick)
        m.step()
        # a native tick (core="cpp_full") exports new TowerState / ProjectileState objects: re-fetch by id
        tower = side.towers.get(tower.id, tower)
        for x in F[t]["bloons"]:  # natural-round spawns (distance 0 on their first frame)
            if x["id"] not in seen_b and x["distance"] < 5 and not x["removed"]:
                cx = StepContext(ms=m.state, gd=gd, tick=m.state.tick)
                st = status_names(x["status_mask"])
                bid = eb.add_bloon(side, gd, cx, bloon_name(x["type"]), sent=False, camo="Camo" in st,
                                   regrow="Regen" in st)
                row = side.bloons.row_of(bid)
                side.bloons.route[row] = int(x["path_index"])
                side.bloons.distance[row] = f32(x["distance"])
                eb._update_positions(side, eb.field_routes(side, gd, cx), np.array([row]),
                                     eb.tables(gd).can_go_underground)
                real_of[bid] = x["id"]
            seen_b.add(x["id"])
        bt = side.bloons
        mapped = set(real_of.values())
        for j in range(bt.n):  # children created in the sim: the real bloon of that type at the same place
            sid = int(bt.id[j])
            if bt.alive[j] and sid not in real_of:
                nm = gd.bloon_order[int(bt.type_idx[j])]
                for x in F[t]["bloons"]:
                    if (x["id"] not in mapped and not x["removed"] and bloon_name(x["type"]) == nm
                            and abs(x["x"] - OX - float(bt.x[j])) < 1e-3 and abs(x["y"] - float(bt.y[j])) < 1e-3):
                        real_of[sid] = x["id"]
                        mapped.add(x["id"])
                        break
        for w in c_["weapons"]:
            ws = tower.weapons[w["slot"]]
            sv = (int(ws.phase), round(float(ws.timer), 5), real_of.get(ws.target, -1) if ws.target else 0)
            if sv != (w["state"], round(w["timer"], 5), w["target_id"]):
                bad.append((t, "weapon", w["slot"], sv))
        if tower.rng_state != c_["rng"]:
            bad.append((t, "rng"))
        bt = side.bloons
        sim_b = sorted((gd.bloon_order[int(bt.type_idx[j])], round(float(bt.distance[j]), 3),
                        round(float(bt.health[j]), 3)) for j in range(bt.n) if bt.alive[j] and not bt.popped[j])
        real_b = sorted((bloon_name(x["type"]), round(x["distance"], 3), round(x["health"], 3)) for x in F[t]["bloons"]
                        if not x["removed"] and not x["flags"][4])
        if sim_b != real_b:
            bad.append((t, "bloons", len(sim_b), len(real_b)))
        for kid, k in side.tasks.items():
            if kid not in known and getattr(k, "kind", "") == "projectile":
                objs[kid], sim_tracks[kid] = k, []
        known |= set(side.tasks)
        for kid, tr in sim_tracks.items():
            if not tr or tr[-1][4]:
                k = side.tasks.get(kid)
                if k is None and objs[kid] is not None and core == "cpp_full" and tr:
                    tr.append((t, tr[-1][1], tr[-1][2], tr[-1][3], False))  # died and dropped in a native tick
                    continue
                k = k if k is not None else objs[kid]
                tr.append((t, float(k.x), float(k.y), k.pierce_left, bool(k.alive)))
        for k in F[t]["tasks"]:
            if k["id"] not in seen_k:
                real_births.append((t, k["id"]))
            seen_k.add(k["id"])
    return bad, real_births, sim_tracks


def _check_projectiles(F, real_births, sim_tracks, end):
    sims = sorted(sim_tracks.items(), key=lambda kv: (kv[1][0][0], kv[0]))
    assert [b for b, _ in real_births] == [tr[0][0] for _, tr in sims]
    for (b, pid), (_, sim) in zip(real_births, sims):
        s = {r[0]: r for r in sim}
        for t in range(b, end + 1):
            ks = [k for k in F[t]["tasks"] if k["id"] == pid] if t in F else []
            if not ks:
                assert t not in s or not s[t][4], (pid, t)
                break
            k = ks[0]
            assert s[t][4] == (not k["dead"]), (pid, t)
            if k["dead"]:
                break
            assert s[t][3] == k["pierce"], (pid, t)
            assert abs(s[t][1] - (k["x"] - OX)) < 2e-4 and abs(s[t][2] - k["y"]) < 2e-4, (pid, t)


def test_glaive_lord_and_ricochet_lifetime(trace, sgd):
    """611 from placement to sale: 0/0 throw, 1/0..4/0 bought mid-cooldown, the Glaive Lord orbit pairs (6874,
    6935, 6996, 7057, 7118: 60-tick life, refilled by the restore-ammo the tick after expiry), the ricochet glaive
    chains (6880 -> 6894, 7065 -> 7077), 4/1 and 4/2; every bloon pop equal."""
    F = trace[611]
    S, N = LIFE[611]
    bad, births, tracks = _replay(F, sgd, 611, S, N)
    assert bad == []
    assert [b for b, _ in births] == [6793, 6874, 6874, 6880, 6894, 6935, 6935, 6996, 6996, 7057, 7057, 7065, 7077,
                                      7118, 7118]
    _check_projectiles(F, births, tracks, S + N)


def test_turbo_charge_lifetime(trace, sgd):
    """612 from placement to sale: 0/1..0/4 (FireDelay ~0, Cooldown 0.3186), 1/4, 2/4 (pierce 12, Cooldown 0.2329),
    Turbo Charge at 8273 (ability slot state too); every bloon pop equal."""
    F = trace[612]
    S, N = LIFE[612]
    bad, births, tracks = _replay(F, sgd, 612, S, N)
    assert bad == []
    assert len(births) == 19
    _check_projectiles(F, births, tracks, S + N)


@pytest.mark.parametrize("tid,S,N,rnd", [(611, 6781, 359, 0), (612, 8200, 255, 1)])
def test_full_engine(trace, sgd, tid, S, N, rnd):
    """The same in the full-tick C++ engine. Sandbox off (the Sandbox flag routes every tick to Python), so the
    windows avoid the normal-match round lifecycle (round 0: the between-rounds end at +360 ticks; round 1, needed
    for Turbo Charge's cooldown timer to run (weapons._round_active): ends before the last bloon pops)."""
    F = trace[tid]
    bad, births, tracks = _replay(F, sgd, tid, S, N, sandbox=False, core="cpp_full", rnd=rnd)
    assert bad == []
    _check_projectiles(F, births, tracks, S + N)

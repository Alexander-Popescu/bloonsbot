"""Monkey Village against a real Sandbox trace, tick by tick.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (local slot 1 = right field, screen x -
256 = sim x). One ZOMG (id 1180) on the field, round not active. Dart Monkey 631 (0/0) from tick 19898; village 632
placed 20057 next to it, 1/0..4/0 (Energy Beacon, target mode None -> First), 4/1, 4/2, sold 20404; village 633
placed 20490, 0/1..0/4 (Call To Arms, never used), 1/4, 2/4, sold 20765.

The sim starts from frame 20056 (dart: position, target mode, RNG, weapon phase/timer; the ZOMG: route, distance,
health) and replays the placements, upgrades and sales on the ticks the trace shows them (a placed tower's clock
seed is synced from the trace). Every tick must match: each tower's RNG, target mode, total spent, every weapon's
phase/timer/target, the ZOMG's health, the dart's dart births (pierce) and the live Energy Beacon chains.

What this covers: the aura re-made at every upgrade (TerminateOnUserUpgrade) and dropped at the sale; Monkey Beacon
range x1.15 (the dart keeps the ZOMG until tick 20339), Jungle Drums x0.8696 on a running wind-up and cooldown,
Monkey Fort pierce +1 (dart pierce 2 from 20186); the Energy Beacon (fires every second tick, 4 plasma + MOAB
MultiLayerDamage, one RNG draw per shot) and its chains outliving the sale (the fix pinned here).
"""

from __future__ import annotations

from collections import Counter

import pytest

TRACE = "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
S, E = 20056, 20800
CHAIN_VT = 0x100C1D858  # CChainWeaponTask


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = game_data_root.parents[1] / "traces" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import Names

    tr = Trace.open(path)
    names = Names.of_trace(tr)
    frames = {}
    for fr in tr.frames(1):
        if S <= fr.tick <= E:
            frames[fr.tick] = {"towers": fr.towers, "bloons": fr.bloons, "tasks": fr.tasks, "player": fr.player}
        if fr.tick > E:
            break
    return frames, {1 << i: n for i, n in enumerate(names.towers)}


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _seq(tw):
    if tw["id"] == 633:  # path 2 bought first
        return tuple([1] * tw["ul1"] + [0] * tw["ul0"])
    return tuple([0] * tw["ul0"] + [1] * tw["ul1"])


def _build(F, TN, gd):
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name, status_names

    fr = F[S]
    specs = [TowerSpec(TN[t["type"]], t["x"] - OX, t["y"], _seq(t), targeting=MODE_BY_FLAG.get(t["target_mode"]),
                       rng_state=int(t["rng"]), total_spent=float(t["spent"])) for t in fr["towers"]]
    live = [b for b in fr["bloons"] if not b["removed"]]
    bl = [BloonSpec(bloon_name(b["type"]), int(b["path_index"]), float(b["distance"]),
                    camo="Camo" in status_names(b["status_mask"]), health=float(b["health"])) for b in live]
    cfg = MatchConfig(map_name="wattle_resorts",
                      loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey", "MonkeyVillage"))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    sc = Scenario(config=cfg, round=0, time_into_round=0.0,
                  players=(PlayerSpec(0.0, 0.0, 100),
                           PlayerSpec(float(fr["player"]["cash"]), 0.0, 100, towers=tuple(specs))),
                  bloons=((), tuple(bl)), natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    side = ms.sides[1]
    tmap = {}
    for st, rt in zip(list(side.towers.values()), fr["towers"]):
        tmap[st.id] = rt["id"]
        for w in rt["weapons"]:
            st.weapons[w["slot"]].phase = WeaponPhase(w["state"])
            st.weapons[w["slot"]].timer = float(w["timer"])
    bmap = {int(side.bloons.id[i]): b["id"] for i, b in enumerate(live)}
    return Match.from_state(ms, gd), tmap, bmap


def _real(fr):
    from bloonsim.trace.view import MODE_BY_FLAG

    return {t["id"]: (t["rng"], MODE_BY_FLAG.get(t["target_mode"]), float(t["spent"]),
                      tuple((w["slot"], w["state"], round(w["timer"], 4),
                             w["target_id"] if w["slot_enabled"] and w["enabled"] else None) for w in t["weapons"]))
            for t in fr["towers"]}


def _sim(side, tmap, bmap):
    return {tmap[t.id]: (t.rng_state, t.targeting, float(t.total_spent),
                         tuple((w.slot, int(w.phase), round(float(w.timer), 4),
                                (bmap.get(w.target, -1) if w.target is not None else 0) if w.enabled else None)
                               for w in t.weapons if w is not None))
            for t in side.towers.values()}


@pytest.fixture(scope="module")
def run(trace, sgd):
    from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower

    F, TN = trace
    m, tmap, bmap = _build(F, TN, sgd)
    side = m.state.sides[1]
    out = []
    for t in range(S + 1, E + 1):
        A = {x["id"]: x for x in F[t - 1]["towers"]}
        C = {x["id"]: x for x in F[t]["towers"]}
        inv = {v: k for k, v in tmap.items()}
        acts, placed = [], []
        for rid, x in C.items():
            if rid not in A:
                acts.append(PlaceTower(TN[x["type"]], x["x"] - OX, x["y"]))
                placed.append(rid)
                continue
            for path, key in ((0, "ul0"), (1, "ul1")):
                acts += [UpgradeTower(inv[rid], path)] * (x[key] - A[rid][key])
        acts += [SellTower(inv[rid]) for rid in A if rid not in C]
        if acts:
            m.submit(1, acts, at_tick=m.state.tick)
        m.step()
        for st in side.towers.values():
            if st.id not in tmap:
                tmap[st.id] = placed.pop(0)
                st.rng_state = int(C[tmap[st.id]]["rng"])  # clock seed
        real_b = [(b["id"], b["health"]) for b in F[t]["bloons"] if not b["removed"]]
        sim_b = [(bmap.get(int(side.bloons.id[j]), -1), float(side.bloons.health[j]))
                 for j in range(side.bloons.n) if side.bloons.alive[j]]
        real_ch = sum(1 for k in F[t]["tasks"] if k["vtable"] == CHAIN_VT and not k["dead"])
        sim_ch = sum(1 for k in side.tasks.values() if getattr(k, "kind", "") == "chain" and k.alive)
        sim_proj = Counter(int(k.pierce_left) for k in side.tasks.values()
                           if getattr(k, "kind", "") == "projectile" and k.alive)
        out.append((t, _real(F[t]), _sim(side, tmap, bmap), real_b, sim_b, real_ch, sim_ch, sim_proj))
    return out


@pytest.mark.needs_game_data
def test_towers_and_zomg_match_every_tick(run):
    bad = [(t, r, s) for t, r, s, *_ in run if r != s]
    assert not bad, bad[:3]
    bad = [(t, rb, sb) for t, _, _, rb, sb, *_ in run if rb != sb]
    assert not bad, bad[:3]


@pytest.mark.needs_game_data
def test_energy_beacon_chains_outlive_the_sale(run):
    # chains are not copied into the start state: compare once the first ones fired in the sim have ended
    rows = {t: (rc, sc) for t, *_, rc, sc, _ in run}
    assert rows[20404] == (21, 21)  # the sale tick: no chain terminated
    assert rows[20407] == (19, 19)
    bad = [(t, rc, sc) for t, (rc, sc) in rows.items() if t >= 20180 and rc != sc]
    assert not bad, bad[:5]
    assert rows[20446][0] == 0 and rows[20446][1] == 0


@pytest.mark.needs_game_data
def test_monkey_fort_pierce(run):
    by_t = {t: p for t, *_, p in run}
    assert set(by_t[20137]) == {1}  # fired at 20135, before Monkey Fort (20155)
    assert set(by_t[20188]) == {2}  # fired at 20186 with Monkey Fort

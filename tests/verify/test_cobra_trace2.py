"""COBRA (CobraMonkey) against the second real Sandbox trace, whole tower lifetimes.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). The only towers and the only bloon on that field in this window:

* 665: placed 35077 (0/0), path 1 to 4/0 (Wired Funds 35133, Bloon Adjustment 35144, Monkey Stim 35154, Offensive
  Push 35164: second gun in slot 1, FiresWeaponsInSequence), 4/1 (35190, Double Tap: both guns 0.5556 s), 4/2
  (35199, Attrition); sold 35911.
* 666: placed 35478, path 2 to 0/4 (0/1 35522 second gun, 0/2 Attrition, 0/3 35532 Finish Him! removes slot 1,
  0/4 35538 Misdirection), then 1/4, 2/4 (35581); sold 35825.
* one ZOMG (id 5805) crawling the track, hit by both COBRAs (Piercing 2 + MultiLayerDamage, expired at once: the
  status shows in the hit frame only).

The sim starts from frame 35076 (the ZOMG copied with route, distance, health; no natural waves), places, upgrades
and sells through actions on the trace's ticks, and simulates everything else itself (bloon movement, damage,
statuses). On every tick it must equal the trace in: every weapon slot's phase, timer, target and shot counter
(slot 0/1 guns in sequence; the MaxShots-1 BoostReducer / BloonAdjustment slots that toggle idle/cooldown every
tick; Wired Funds waiting for a round start; Attrition and Misdirection counting down from StartsOnCooldown, the
Sandbox gate passing as a round in progress); the number of weapon slots; the tower RNG; the ZOMG (distance,
health, statuses). Not observable in this window: Attrition / Misdirection never come off cooldown (15 s), no
power is used (BoostReducer), no natural bloon spawns on either field (BloonAdjustment), no round start.
"""

from __future__ import annotations

import pytest

TRACE = "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
TIDS = (665, 666)
S, E = 35076, 35915


@pytest.fixture(scope="module")
def frames(game_data_root):
    path = game_data_root.parents[1] / "traces" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    out = {}
    for fr in Trace.open(path).frames(1):
        if fr.tick > E:
            break
        if fr.tick >= S:
            out[fr.tick] = fr
    return out


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _replay(F, gd, events=None):
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.match import actions as A
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, build_state
    from bloonsim.trace.view import bloon_name, status_names

    inv = {v: k for k, v in STATUS_FLAGS.items()}
    live = [x for x in F[S].bloons if not x["removed"]]
    specs = tuple(BloonSpec(bloon_name(x["type"]), int(x["path_index"]), float(x["distance"]),
                            camo="Camo" in status_names(x["status_mask"]),
                            regrow="Regen" in status_names(x["status_mask"]), health=float(x["health"]))
                  for x in live)
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("CobraMonkey",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                              players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(1e7, 0.0, 100)), bloons=((), specs)), gd)
    real_of = {int(ms.sides[1].bloons.id[i]): x["id"] for i, x in enumerate(live)}
    m = Match.from_state(ms, gd)
    simid, bad = {}, []
    for t in range(S + 1, E + 1):
        pa = {tw["id"]: tw for tw in F[t - 1].towers if tw["id"] in TIDS}
        pc = {tw["id"]: tw for tw in F[t].towers if tw["id"] in TIDS}
        for tid, tw in pc.items():
            if tid not in pa:
                m.submit(1, [A.PlaceTower("CobraMonkey", tw["x"] - OX, tw["y"])], at_tick=m.state.tick)
            else:
                for path, key in ((0, "ul0"), (1, "ul1")):
                    for _ in range(tw[key] - pa[tid][key]):
                        m.submit(1, [A.UpgradeTower(simid[tid], path)], at_tick=m.state.tick)
        for tid in pa:
            if tid not in pc:
                m.submit(1, [A.SellTower(simid[tid])], at_tick=m.state.tick)
        before = set(m.state.sides[1].towers)
        m.step()
        side = m.state.sides[1]
        for tid, tw in pc.items():
            if tid not in pa:
                (new,) = [i for i in side.towers if i not in before]
                simid[tid] = new
                side.towers[new].rng_state = int(tw["rng"])  # the trace's tower RNG after the placement tick
        for tid in pa:
            if tid not in pc and simid[tid] in side.towers:
                bad.append((t, tid, "not sold"))
        for tid, tw in pc.items():
            st = side.towers[simid[tid]]
            if st.rng_state != tw["rng"]:
                bad.append((t, tid, "rng"))
            if sum(1 for ws in st.weapons if ws is not None) != len(tw["weapons"]):
                bad.append((t, tid, "slots"))
            for w in tw["weapons"]:
                ws = st.weapons[w["slot"]] if w["slot"] < len(st.weapons) else None
                sv = None if ws is None else (int(ws.phase), round(float(ws.timer), 5),
                                              real_of.get(ws.target, -1) if ws.target else 0, ws.shots_this_round)
                if sv != (w["state"], round(w["timer"], 5), w["target_id"], w["shots"]):
                    bad.append((t, tid, "weapon", w["slot"], sv))
            if events is not None:
                events.setdefault(tid, {})[t] = (dict(st.flags), m.state.players[1].send_unlock_reducers)
        bt = side.bloons
        sim_b = sorted((gd.bloon_order[int(bt.type_idx[j])], round(float(bt.distance[j]), 3),
                        round(float(bt.health[j]), 3),
                        tuple(sorted(inv.get(k, k) for k in bt.statuses.get(int(bt.id[j]), {}))))
                       for j in range(bt.n) if bt.alive[j] and not bt.popped[j])
        real_b = sorted((bloon_name(x["type"]), round(x["distance"], 3), round(x["health"], 3),
                         tuple(sorted(inv.get(s["type"], s["type"]) for s in x["statuses"])))
                        for x in F[t].bloons if not x["removed"] and not x["flags"][4])
        if sim_b != real_b:
            bad.append((t, "bloons", real_b, sim_b))
    return bad, m


def test_cobra_lifetimes_match_the_trace(frames, sgd):
    """Both COBRAs from placement to sale, every tier change of both paths, tick for tick."""
    events = {}
    bad, m = _replay(frames, sgd, events)
    assert bad == []
    # the ZOMG took 2 damage per hit: 32 hits by the two towers
    assert [x["health"] for x in frames[E].bloons if x["id"] == 5805] == [1936.0]
    # hard-coded upgrade effects held by the towers while alive and dropped with them
    f665 = events[665][35910]
    assert f665[0]["bloon_adjustment"] == 1 and f665[0]["boost_reducer"] == {"Tower": 5.0}
    assert f665[0]["bloon_round_reducer"] and f665[1] == 1
    assert events[666][35824][0]["boost_reducer"] == {"Bloon": 10.0}
    assert events[666][35824][0]["bloon_adjustment"] == 1
    assert m.state.players[1].send_unlock_reducers == 0  # Offensive Push removed with the sale (35911)


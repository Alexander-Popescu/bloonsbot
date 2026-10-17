"""ChainTasks Attack skips underground bloons: Monkey Apprentice against a real Battles TV trace.  [fix-chain]

Trace ``battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace`` (mine, Arena; the map's tunnels are underground links),
slot 0 (left field, screen x - 16 = sim x). Tower id 933: MonkeyApprentice placed 0/0 at tick 591, upgraded 1/0 at
2183 and 2/0 (Lightning Bolt) at 3368. At tick 3385 its Lightning Bolt chain hops only between bloons above ground;
before the fix the sim's chain (``CChainWeaponTask::Attack`` candidates searched with underground bloons eligible)
struck Red 261 and others inside the tunnel at x 195 (sim id 231 in the full diff).

Forced-bloon replay (as ``test_apprentice_trace2``): the sim's BLOONS phase is replaced by the trace's bloons of the
same tick (health of the previous frame, underground flag from the sim's own routes), and the tower is placed /
upgraded on the trace's ticks. Only the Apprentice is simulated, so a bloon the real game popped may have been
popped by another tower; the pinned direction is the other one: every bloon the sim damages in a tick is damaged
in the real game in that tick, and the chain never strikes an underground bloon.
"""

from __future__ import annotations

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace"
TID, SLOT, OX = 933, 0, 16.0
T0, T1 = 3369, 3400  # the 2/0 Lightning Bolt from its upgrade tick (3368) past the chain at 3385


@pytest.fixture(scope="module")
def frames(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.trace.reader import Trace

    out = {}
    for fr in Trace.open(path).frames(SLOT):
        if fr.tick < 591:
            continue
        if fr.tick > T1:
            break
        tw = [t for t in fr.towers if t["id"] == TID]
        out[fr.tick] = {"tower": tw[0] if tw else None, "bloons": fr.bloons}
    return out


@pytest.fixture(scope="module")
def replay(frames, game_data_root):
    import numpy as np

    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import towers as T
    from bloonsim.engine.phases import Phase
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    gd = load_game_data(game_data_root, "Arena", "Default")
    name = "MonkeyApprentice"
    cfg = MatchConfig(map_name="mine", loadouts=(Loadout((name,), ()), Loadout(("DartMonkey",), ())), seed=0,
                      map_sides=("left", "right"), mode="Arena", ruleset=gd.rules.ruleset, sandbox=True)
    tab = eb.tables(gd)
    st = {"t": None, "id": None, "prev_hp": {}}
    # the tower RNG is copied from the previous frame up to T0 (round reseeds and the mirror's upgrade value are not
    # modelled in this replay): the 2/0 window from T0 on is pinned exactly
    rng_sync = set(range(591, T0 + 1))

    def bloons_override(ms, gd_, ctx):
        if ctx.slot != SLOT:
            return
        side = ms.sides[SLOT]
        fr = frames[st["t"]]
        rt = fr["tower"]
        if rt is not None and st["id"] is None:
            t = T.create_tower(side, gd, ctx, name, f32(rt["x"] - OX), f32(rt["y"]), owner=SLOT,
                               price_paid=float(gd.towers[name].base_cost))
            t.rng_state = int(rt["rng"])
            t.targeting = MODE_BY_FLAG.get(rt["target_mode"]) or t.targeting
            st["id"] = t.id
        if rt is not None:
            t = side.towers[st["id"]]
            while (t.p1, t.p2) != (rt["ul0"], rt["ul1"]):
                T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < rt["ul0"] else 1, 0.0)
            if st["t"] in rng_sync:  # the previous frame's value: the state this tick starts from
                t.rng_state = int(frames[st["t"] - 1]["tower"]["rng"]) if frames.get(st["t"] - 1, {}).get(
                    "tower") else t.rng_state
        routes = eb.field_routes(side, gd, ctx)
        old, nb, rows = side.bloons, eb.BloonTable(), []
        prev = st["prev_hp"]
        st["prev_hp"] = {b["id"]: b["health"] for b in fr["bloons"] if not b["removed"]}
        for b in fr["bloons"]:
            if b["removed"]:
                continue
            ti = tab.index[bloon_name(b["type"])]
            m = b["status_mask"]
            r = routes[b["path_index"]]
            ug = bool(tab.can_go_underground[ti]) and bool(r.underground_mask(np.array([b["distance"]]))[0])
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=prev.get(b["id"], b["health"]), max_health=b["max_health"],
                             route=b["path_index"], distance=b["distance"], x=f32(b["x"] - OX), y=f32(b["y"]),
                             camo=bool(m & STATUS_FLAGS["Camo"]), regrow=bool(m & STATUS_FLAGS["Regen"]),
                             sent=False, natural=False, underground=ug))
        rows.sort(key=lambda r: r["id"])
        nb.append_rows(rows)
        for r in rows:
            if r["id"] in old.hit_ring:
                nb.hit_ring[r["id"]] = list(old.hit_ring[r["id"]])
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
    ms = match.state
    out = {"hp": {}, "ug": {}, "rng": []}
    first = min(t for t, f in frames.items() if f["tower"] is not None)
    for t in sorted(frames):
        if t < first:
            continue
        st["t"] = t
        match.step()
        side = ms.sides[SLOT]
        b = side.bloons
        out["ug"][t] = {int(b.id[j]) for j in range(b.n) if b.underground[j]}
        out["hp"][t] = ({x["id"]: x["health"] for x in frames[t]["bloons"] if not x["removed"]},
                        {int(b.id[j]): float(b.health[j]) for j in range(b.n) if b.alive[j]})
        tw = side.towers.get(st["id"])
        if t >= T0 and tw is not None:
            out["rng"].append((t, int(frames[t]["tower"]["rng"]), tw.rng_state & 0xFFFFFFFF))
    return out


def test_chain_never_strikes_underground_bloons(replay):
    hp = replay["hp"]
    ticks = sorted(hp)
    assert ticks[-1] == T1
    tunnel_hits = []
    extra = []
    # children born in the window are left out of the second check: the game copies the parent's hit ring (the chain
    # id) to them in PopBloon, which a forced bloon table cannot know, so the replayed chain may strike them
    old = set(hp[T0][0])
    for a, t in zip(ticks, ticks[1:]):
        if t < T0:
            continue
        real, sim = hp[t]
        before = hp[a][0]
        for bid, h in sim.items():
            if bid in before and h < before[bid]:
                if bid in replay["ug"][t]:
                    tunnel_hits.append((t, bid))
                if bid in old and real.get(bid, before[bid]) >= before[bid]:
                    extra.append((t, bid))
    assert not tunnel_hits
    assert not extra, f"bloons the sim damaged but the real game did not: {extra}"


def test_tick_3385_chain(replay):
    real, sim = replay["hp"][3385]
    before = replay["hp"][3384][0]
    assert 261 in replay["ug"][3385]  # the Red the old chain struck lies in the tunnel
    assert sim[261] == real[261] == before[261] == 1.0
    popped_sim = {bid for bid, h in sim.items() if bid in before and h < before[bid]}
    assert popped_sim and not popped_sim & replay["ug"][3385]


def test_tower_rng_in_the_lightning_window(replay):
    # ProduceNoise draws (2 per jittered mid point) follow the chain's hops: a wrong hop changes the draw count
    assert replay["rng"] and all(r == s for _, r, s in replay["rng"]), [x for x in replay["rng"] if x[1] != x[2]][:3]

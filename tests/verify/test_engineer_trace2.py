"""Monkey Engineer (and its sentries) against a real Sandbox trace, tick by tick.  [tv2-engineer]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). Engineer 648 placed at tick 29740 and bought 4/0 then 4/2; engineer 651 placed at
30172 and bought 0/4 then 2/4; 651's Overclock was picked on 648 at the end of tick 30417; a single ZOMG walks the
track. The sim's BLOONS phase is replaced by the trace's bloons of each tick (ids kept); the towers (and the Dart
Monkey 631) are placed / upgraded at the trace's ticks with the trace's RNG state.

Pinned (each was wrong before tv2-engineer):
* a disabled weapon slot runs its timers (SpawnTurret counts its StartsOnCooldown cooldown from placement);
* an Effect with sub-tasks fires them when its sprite animation (StageLength - 0.005) or its Duration ends: sentry
  27 ticks after the SpawnTurret shot, foam puddle 18 ticks after the foam lands, Bloon Trap 12 ticks after the shot;
* the sentry is built at the RandomFire point + (0, -1) (the Effect's direction), keeps RNG 1, gets the parent's
  tiers path 0 first, and joins the tower vector after the TOWERS pass (first processed next tick, draw-sorted).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

TRACE = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
LO, HI = 29739, 30530
OVERCLOCK = (30417, 651, 648)  # tick whose late actions pick the target, caster, target
#: 651 slot 4: the target screen opened by the tap at 30351 (shots + 1, one tick of cooldown) is not an action of
#: the sim (UseAbility is the pick); excluded
SCREEN = range(30351, 30418)


def _run(path):
    from bloonsim.constants import DEFAULT_RULESET, STATUS_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import towers as T
    from bloonsim.engine.abilities import use_ability
    from bloonsim.engine.phases import Phase, StepContext
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup
    from bloonsim.trace.view import MODE_BY_FLAG, Names, bloon_name

    tr = Trace.open(path)
    st = trace_setup(tr, load_game_data(), fit_map=False)
    mode = st.mode or "Sandbox"
    gd = load_game_data(None, mode, st.ruleset or DEFAULT_RULESET)
    names = Names.of_trace(tr)
    loads = (Loadout(tuple(st.towers[0]) or ("DartMonkey",), ()),
             Loadout(tuple(dict.fromkeys(tuple(st.towers[1]) + ("MonkeyEngineer", "DartMonkey"))), ()))
    cfg = MatchConfig(map_name=st.map_name or "wattle_resorts", loadouts=loads, seed=0, map_sides=st.map_sides,
                      mode=mode, ruleset=st.ruleset or DEFAULT_RULESET, sandbox=True)
    tindex = eb.tables(gd).index
    S = {"frame": None, "map": {}}

    def bloons_override(ms, gd_, ctx):
        if ctx.slot != 1:
            return
        side = ms.sides[1]
        fr = S["frame"]
        present = {t["id"]: t for t in fr.towers if not t["removed"]}
        placed = False
        for rid, rt in present.items():
            name = names.tower(rt["type"])
            if rid in S["map"] or name.startswith("MonkeyEngineerSentry"):
                continue
            t = T.create_tower(side, gd, ctx, name, f32(rt["x"] - OX), f32(rt["y"]), owner=1,
                               price_paid=float(gd.towers[name].base_cost))
            t.rng_state = int(rt["rng"])
            S["map"][rid] = t.id
            placed = True
        if placed:
            T.draw_sort_towers(side, gd)
        for rid, sid in S["map"].items():
            rt, t = present.get(rid), side.towers.get(sid)
            if rt is None or t is None:
                continue
            while (t.p1, t.p2) != (rt["ul0"], rt["ul1"]):
                T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < rt["ul0"] else 1, 0.0)
            m = MODE_BY_FLAG.get(rt["target_mode"])
            if m and m != t.targeting:
                t.targeting = m
        rows = []
        prev = S.get("hp", {})
        S["hp"] = {b["id"]: b["health"] for b in fr.bloons if not b["removed"]}
        for b in fr.bloons:
            if b["removed"]:
                continue
            ti = tindex[bloon_name(b["type"])]
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=prev.get(b["id"], b["health"]), max_health=b["max_health"], route=b["path_index"],
                             distance=b["distance"], x=f32(b["x"] - OX), y=f32(b["y"]),
                             camo=bool(b["status_mask"] & STATUS_FLAGS["Camo"]),
                             regrow=bool(b["status_mask"] & STATUS_FLAGS["Regen"]), sent=False, natural=False))
        rows.sort(key=lambda r: r["id"])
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
    out = []
    for fr in tr.frames(1):
        if fr.tick < LO:
            continue
        if fr.tick > HI:
            break
        S["frame"] = fr
        match.step()
        side = ms.sides[1]
        if fr.tick == OVERCLOCK[0]:
            c2 = StepContext(ms=ms, gd=gd, tick=ms.tick, slot=1)
            assert use_ability(ms, gd, c2, 1, S["map"][OVERCLOCK[1]], 4,
                               target_tower_id=S["map"][OVERCLOCK[2]]) is None
        real = {t["id"]: t for t in fr.towers if not t["removed"]}
        sim = {sid: t for sid, t in side.towers.items()}
        rtasks = [dict(k) for k in fr.tasks if k["is_projectile"] and k["id"] and not k["dead"]]
        stasks = [k for k in side.tasks.values() if getattr(k, "kind", "") == "projectile" and k.alive]
        out.append((fr.tick, real, {sid: (t.type_name, float(t.x), float(t.y), t.rng_state & 0xFFFFFFFF,
                                          t.p1, t.p2, t.parent_id,
                                          {w.slot: (int(w.phase), float(w.timer), w.target or 0) for w in t.weapons
                                           if w is not None}) for sid, t in sim.items()},
                    [t["id"] for t in fr.towers if not t["removed"]], list(sim),
                    [(k["owner_tower_id"], k["pierce"], round(k["x"] - OX, 3), round(k["y"], 3)) for k in rtasks],
                    [(k.owner_tower, k.pierce_left, float(k.x), float(k.y)) for k in stasks]))
    return out, dict(S["map"])


@pytest.fixture(scope="module")
def replay(game_data_root):
    path = game_data_root.parents[1] / "traces" / "validation" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    return _run(path)


def _id_map(out, emap):
    """real tower id -> sim id: engineers from the placement map, sentries by creation order."""
    m = dict(emap)
    seen_r, seen_s = [], []
    for _t, real, sim, *_ in out:
        for rid, t in real.items():
            if rid not in m and rid not in seen_r:
                seen_r.append(rid)
        for sid, s in sim.items():
            if s[6] is not None and sid not in seen_s:
                seen_s.append(sid)
    m.update(zip(seen_r, seen_s))
    return m, seen_r


def test_sentries_spawn_tick_position_rng(replay):
    out, emap = replay
    m, sentries = _id_map(out, emap)
    assert len(sentries) == 4  # 10650 (30067), 10653 (30368), 10656 (30499, of 651), 10657 (30520)
    first = {}
    for t, real, sim, *_ in out:
        for rid in sentries:
            if rid in real and rid not in first:
                first[rid] = t
                s = sim.get(m[rid])
                assert s is not None, (rid, t)
                r = real[rid]
                assert abs(s[1] - (r["x"] - OX)) < 1e-4 and abs(s[2] - r["y"]) < 1e-4, (rid, s[1:3], r["x"], r["y"])
                assert s[3] == r["rng"] == 1
                assert (s[4], s[5]) == (r["ul0"], r["ul1"])
    assert sorted(first.values()) == [30067, 30368, 30499, 30520]


def test_weapons_every_tick(replay):
    out, emap = replay
    m, _ = _id_map(out, emap)
    bad = []
    for t, real, sim, rorder, sorder, *_ in out:
        for rid, r in real.items():
            if rid not in m or m[rid] not in sim:
                continue
            s = sim[m[rid]]
            if s[0] == "DartMonkey":
                continue
            if r["rng"] != s[3]:
                bad.append((t, rid, "rng", r["rng"], s[3]))
            for w in r["weapons"]:
                if rid == OVERCLOCK[1] and w["slot"] == 4 and t in SCREEN:
                    continue
                sw = s[7].get(w["slot"])
                got = (w["state"], round(float(w["timer"]), 4), w["target_id"])
                exp = sw and (sw[0], round(sw[1], 4), sw[2])
                if got != exp:
                    bad.append((t, rid, w["slot"], got, exp))
        so = [x for x in sorder if x in {m.get(r) for r in rorder}]
        if [m.get(r) for r in rorder if r in m] != so:
            bad.append((t, "order", rorder, sorder))
    assert bad == [], bad[:5]


def test_projectiles_every_tick(replay):
    """Every live projectile of the engineers and sentries (nails, foam, puddles, trap): same count, owner, pierce and
    position (4 ulps of 512 per integration step, the screen vs side-local float32 grid)."""
    out, emap = replay
    m, _ = _id_map(out, emap)
    seen = set()
    for t, real, sim, _ro, _so, rk, sk in out:
        eng = {rid for rid in real if rid in m}
        r = sorted((m[o], p, x, y) for o, p, x, y in rk if o in eng)
        s = sorted((o, p, x, y) for o, p, x, y in sk if o in set(m.values()))
        seen.update((sim[q[0]][0], q[1]) for q in s if q[0] in sim)
        assert len(r) == len(s), (t, r, s)
        for a, b in zip(sorted(r, key=lambda q: (q[0], q[2], q[3])), sorted(s, key=lambda q: (q[0], q[2], q[3]))):
            assert a[0] == b[0] and a[1] == b[1], (t, a, b)
            assert math.hypot(a[2] - b[2], a[3] - b[3]) < 2e-3, (t, a, b)
    # nails (8), foam flight / trap (-1), puddles (30), sentry nails (2) were all compared
    assert {("MonkeyEngineer", 8), ("MonkeyEngineer", -1), ("MonkeyEngineer", 30), ("MonkeyEngineerSentry", 2)} <= seen


def test_effect_animation_end_before_duration():
    """Bloon Trap spawn Effect: animation 0.2 s - 0.005 ends on the 12th tick, its Duration 0.2 only on the 13th."""
    from bloonsim.data.sprite_sizes import EFFECT_STAGE_LENGTH

    f = np.float32
    dt = f(1.0) / f(60.0)
    end = f(f(EFFECT_STAGE_LENGTH["engineer_trap_spawn.json"]) + f(-0.004999999888241291))
    acc, n = f(0.0), 0
    while not acc >= end:
        acc, n = f(acc + dt), n + 1
    rem, k = f(0.2), 0
    while not f(0.0) >= rem:
        rem, k = f(rem - dt), k + 1
    assert (n, k) == (12, 13)

"""Monkey Apprentice against a real Sandbox trace, tick by tick.  [VERIFY] [tv2-apprentice]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x), tower id 628: placed 0/0 at tick 18040, upgraded 0/1..0/4 (Fireball, Monkey Sense,
Dragon's Breath, Summon Phoenix), 1/4, 2/4 (Intense Magic, Lightning Bolt), Summon Phoenix used at 18237 (its plane,
id 629, is not in the tower list: only its flames), sold at 18574. One ZOMG (id 1180) is on the field throughout.

Forced-bloon replay: the sim's BLOONS phase is replaced by the trace's bloons of the same tick (health of the previous
frame, so the damage of the tick is the sim's own), the tower is placed / upgraded / sold and the ability used on the
trace's ticks. Pinned: every weapon slot's phase / timer / target / shot count and the tower RNG on every tick, the
birth tick of every projectile (the tower's and the Phoenix's), the damage dealt to the ZOMG on every tick, and the
projectile paths. Fixes pinned here:

* Summon Phoenix's flames start one tick earlier than with the old LATE ability application: the button only calls
  BeginFiring, TOWERS fires it and the plane is processed in that tick's AIRCRAFT phase (``abilities.use_ability``).
* an expiring Phoenix flame deals its terminate MOABMauler damage to its target (``projectiles.terminate``).
* the disabled SeekingBolt slot 6 still runs FindTarget (``weapons._process_weapon``).

Still differs (not pinned exactly): projectile positions drift by up to ~2e-3 px over a flight. The spawn point is
off by one world-frame float32 ulp (3e-5 at x ~ 434) because the sim computes in side-local coordinates (x - 256)
while the game uses world coordinates; generic, not tower specific.
"""

from __future__ import annotations

import math
from collections import Counter

import numpy as np
import pytest

TRACE = "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
TID, PHOENIX, SLOT, OX = 628, 629, 1, 256.0
T0, T1 = 18035, 18620


@pytest.fixture(scope="module")
def frames(game_data_root):
    path = game_data_root.parents[1] / "traces" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    out = {}
    for fr in Trace.open(path).frames(SLOT):
        if fr.tick < T0:
            continue
        if fr.tick > T1:
            break
        tw = [t for t in fr.towers if t["id"] == TID]
        out[fr.tick] = {"tower": tw[0] if tw else None, "bloons": fr.bloons,
                        "tasks": [k for k in fr.tasks if k["owner_tower_id"] in (TID, PHOENIX)]}
    return out


@pytest.fixture(scope="module")
def replay(frames, game_data_root):
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import towers as T
    from bloonsim.engine.phases import Phase
    from bloonsim.f32 import f32
    from bloonsim.match.actions import UseAbility
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    gd = load_game_data(game_data_root, "Sandbox", "ClassicRules")
    name = "MonkeyApprentice"
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",), ()), Loadout((name,), ())),
                      seed=0, map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    tindex = eb.tables(gd).index
    st = {"t": None, "id": None, "sold": False, "prev_hp": {}}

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
        if st["id"] is not None and rt is None and not st["sold"]:
            T.remove_tower(side, ctx, st["id"])
            st["sold"] = True
        if rt is not None:
            t = side.towers[st["id"]]
            while (t.p1, t.p2) != (rt["ul0"], rt["ul1"]):
                T.apply_upgrade(side, gd, ctx, t, 0 if t.p1 < rt["ul0"] else 1, 0.0)
        old, nb, rows = side.bloons, eb.BloonTable(), []
        prev = st["prev_hp"]
        st["prev_hp"] = {b["id"]: b["health"] for b in fr["bloons"] if not b["removed"]}
        for b in fr["bloons"]:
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
        nb.append_rows(rows)
        for r in rows:
            if r["id"] in old.hit_ring:
                nb.hit_ring[r["id"]] = list(old.hit_ring[r["id"]])
        side.bloons = nb
        eb._grid_hook(ms, side, gd, ctx)

    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
    ms = match.state
    out = {"w": [], "hp": {}, "real": {}, "sim": {}}
    air: set[int] = set()
    first = min(t for t, f in frames.items() if f["tower"] is not None)
    for t in sorted(frames):
        if t < first:
            continue
        fr, st["t"] = frames[t], t
        rt = fr["tower"]
        prev = frames.get(t - 1, {}).get("tower")
        if rt is not None and prev is not None and st["id"] is not None:
            pw = {w["slot"]: w["state"] for w in prev["weapons"]}
            for w in rt["weapons"]:
                if w["manual"] and pw.get(w["slot"]) == 2 and w["state"] != 2:
                    match.submit(SLOT, [UseAbility(st["id"], w["slot"])], at_tick=ms.tick)
        match.step()
        side = ms.sides[SLOT]
        tw = side.towers.get(st["id"])
        air |= {i for i, a in side.towers.items() if a.parent_id == st["id"]}
        if rt is not None and tw is not None:
            out["w"].append((t, rt["rng"], tw.rng_state & 0xFFFFFFFF,
                             {w["slot"]: (w["state"], w["timer"], w["target_id"], w["shots"]) for w in rt["weapons"]},
                             {w.slot: (int(w.phase), float(w.timer), w.target or 0, w.shots_this_round)
                              for w in tw.weapons if w is not None}))
        b = side.bloons
        out["hp"][t] = ({x["id"]: x["health"] for x in fr["bloons"] if not x["removed"]},
                        {int(b.id[j]): float(b.health[j]) for j in range(b.n) if b.alive[j]})
        for k in fr["tasks"]:
            if k["is_projectile"]:
                out["real"].setdefault(k["id"], []).append((t, k["owner_tower_id"] == TID, k["x"], k["y"], k["dead"]))
        for k in side.tasks.values():
            if getattr(k, "kind", "") == "projectile" and (k.owner_tower == st["id"] or k.owner_tower in air):
                out["sim"].setdefault(k.id, []).append((t, k.owner_tower == st["id"], float(k.x) + OX, float(k.y),
                                                        int(not k.alive)))
    return out


def test_weapons_and_rng_every_tick(replay):
    assert len(replay["w"]) > 500
    seen_slots = set()
    for t, rr, sr, rw, sw in replay["w"]:
        assert rr == sr, f"rng at {t}"
        for slot, (state, timer, target, shots) in rw.items():
            seen_slots.add(slot)
            s = sw.get(slot)
            assert s is not None, f"slot {slot} missing at {t}"
            assert (s[0], s[2], s[3]) == (state, target, shots) and abs(s[1] - timer) < 1e-5, (t, slot, rw[slot], s)
    assert seen_slots == {0, 1, 3, 4, 5, 6}  # bolt, lightning, fireball, dragon's breath, phoenix, seeking bolt


def _births(P):
    return Counter((tr[0][0], tr[0][1]) for tr in P.values())


def test_projectile_births_incl_phoenix(replay):
    rb, sb = _births(replay["real"]), _births(replay["sim"])
    assert rb == sb
    phoenix = sorted(t for (t, main), n in rb.items() if not main)
    assert phoenix[0] == 18239 and len(phoenix) == 84  # first flame two ticks after the click (18237)


def test_damage_to_the_zomg_every_tick(replay):
    hp = replay["hp"]
    ticks = sorted(hp)
    for a, t in zip(ticks, ticks[1:]):
        r, s = hp[t]
        for bid, h in r.items():
            if bid in hp[a][0] and bid in s:
                assert hp[a][0][bid] - h == pytest.approx(hp[a][0][bid] - s[bid]), f"damage at {t}"


def test_projectile_paths(replay):
    def key(P):
        q = {}
        for pid, tr in P.items():
            q.setdefault((tr[0][0], tr[0][1]), []).append(pid)
        return q

    rq, sq = key(replay["real"]), key(replay["sim"])
    worst = 0.0
    for k, rids in rq.items():
        for rid, sid in zip(sorted(rids), sorted(sq[k])):
            s = {r[0]: r for r in replay["sim"][sid]}
            assert (max(r[0] for r in replay["real"][rid] if not r[4])
                    == max(r[0] for r in replay["sim"][sid] if not r[4])), f"lifetime of {rid}"
            for t, _, x, y, dead in replay["real"][rid]:
                if dead or t not in s or s[t][4]:
                    continue
                worst = max(worst, math.hypot(x - s[t][2], y - s[t][3]))
    assert worst < 2e-3  # side-local vs world float32 frame, see the module docstring
    assert np.isfinite(worst)

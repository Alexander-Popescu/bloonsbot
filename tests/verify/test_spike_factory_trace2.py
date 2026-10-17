"""Spike Factory against a real Sandbox trace, tick by tick.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). Tower 640: placed 24475, 1/0..4/0 (24648-24691), 4/1, 4/2 (24792, 24803), sold 25400.
Tower 641: placed 25531, 0/1..0/4 (25579-25596), 1/4, 2/4 (25643, 25655), sold 26786. Spike Storm is not used.

Forced-bloon replay: the sim's BLOONS phase is replaced by the trace's bloons of the same frame (ids kept, health
from the previous frame), the tower is placed / upgraded / sold by Match actions on the trace's ticks and its RNG
state is copied once, at placement. Then, until the last spike is gone:

* weapon phase / timer / shot count of every slot and the tower RNG equal the trace on every tick (cooldowns
  2.29 / 1.725 / 1.0 s minus Faster / Even Faster Production, the weapon swaps at 3/0, 4/0 (slot 0 -> 2) and 0/3
  (slot 0 -> 1) restart the cycle and fire on the next tick, one RNG draw per spike);
* every spike: birth tick, the MotionCurve flight to the random path point (Scale by distance) to a few float32
  ulps, initial pierce (5, 10 with Bigger Stacks on MOAB-SHREDR, 20 Spiked Balls, 16 Spiked Mines: Bigger Stacks
  does not reach slot 2), pierce on every tick, and the death tick (pierce out or the 20 s LimitedDuration). Spikes
  outlive the tower (sold) and a weapon swap (the trace then records owner 0);
* Spiked Mines: the AreaOfEffect (86.25 scaled to 53.9, MaxTargets 40, Plasma 5 + MultiLayerDamage + Napalm) fires
  at the mine on the tick it terminates (pierce out and lifetime end alike), on every bloon the game set burning;
* damage per hit against the trace's health: Piercing 1, Plasma 1 after White Hot Spikes, + Juggernaut 2 (Spiked
  Balls), + MOABMauler 3 (MOAB-SHREDR, i.e. 4 per hit on a ZOMG/BFB).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

TRACE = "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
T0, T1 = 24470, 27980


@pytest.fixture(scope="module")
def frames(game_data_root):
    path = game_data_root.parents[1] / "traces" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    tr = Trace.open(path)
    F = {}
    for fr in tr.frames(1):
        if fr.tick > T1:
            break
        if fr.tick >= T0:
            F[fr.tick] = fr
    return F, dict(tr.classes)


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _replay(F, CLS, gd, tid, monkeypatch):
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import damage as DM
    from bloonsim.engine.phases import Phase
    from bloonsim.engine.tasks import core as TC
    from bloonsim.f32 import f32
    from bloonsim.match import actions as A
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.view import bloon_name

    log, cur = [], [0]
    orig_aoe, orig_dmg = TC._aoe_apply, DM.apply_damage

    def aoe(task, tctx, center):
        b = tctx.side.bloons
        rows = TC._aoe_rows(task, tctx, center)
        log.append(("aoe", cur[0], (round(float(center[0]) + OX, 3), round(float(center[1]), 3)),
                    {int(b.id[int(r)]) for r in rows}, task.params.get("MaxTargets"),
                    [(c.type, c.params.get("DamageType") or c.params.get("Status")) for c in task.children]))
        return orig_aoe(task, tctx, center)

    def dmg(side, gd_, ctx, row, amount, dtype, **kw):
        bid, h0 = int(side.bloons.id[row]), float(side.bloons.health[row])
        r = orig_dmg(side, gd_, ctx, row, amount, dtype, **kw)
        j = side.bloons.row_of(bid)
        log.append(("dmg", cur[0], bid, amount, dtype, h0, float(side.bloons.health[j]) if j is not None else None))
        return r

    monkeypatch.setattr(TC, "_aoe_apply", aoe)
    monkeypatch.setattr(DM, "apply_damage", dmg)
    tindex = eb.tables(gd).index
    st = {"fr": None, "hp": {}}

    def bloons_phase(ms, gd_, ctx):
        if ctx.slot != 1:
            return
        side, fr = ms.sides[1], st["fr"]
        prev_hp, st["hp"] = st["hp"], {b["id"]: b["health"] for b in fr.bloons if not b["removed"]}
        rows = []
        for b in fr.bloons:
            if b["removed"]:
                continue
            ti = tindex[bloon_name(b["type"])]
            m = b["status_mask"]
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=prev_hp.get(b["id"], b["health"]), max_health=b["max_health"],
                             route=b["path_index"], distance=b["distance"], x=f32(b["x"] - OX), y=f32(b["y"]),
                             camo=bool(m & STATUS_FLAGS["Camo"]), regrow=bool(m & STATUS_FLAGS["Regen"]),
                             sent=False, natural=False))
        rows.sort(key=lambda r: r["id"])
        routes = eb.field_routes(side, gd_, ctx)
        for r in rows:
            rt = routes.get(int(r["route"]))
            if rt is not None and rt.underground and eb.tables(gd_).can_go_underground[r["type_idx"]]:
                r["underground"] = bool(rt.underground_mask(np.array([r["distance"]], dtype=np.float32))[0])
        nb = eb.BloonTable()
        nb.append_rows(rows)
        for r in rows:
            if r["id"] in side.bloons.hit_ring:
                nb.hit_ring[r["id"]] = list(side.bloons.hit_ring[r["id"]])
        side.bloons = nb
        eb._grid_hook(ms, side, gd_, ctx)

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("SpikeFactory",))),
                      mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_phase})
    ms = match.state
    side = ms.sides[1]
    sim_id, prev = None, None
    ticks, real_p, sim_p, real_aoe, live = [], {}, {}, {}, set()
    for t in sorted(F):
        rt = next((x for x in F[t].towers if x["id"] == tid and not x["removed"]), None)
        if rt is None and sim_id is None:
            continue
        if rt is not None and sim_id is None:
            match.submit(1, [A.PlaceTower("SpikeFactory", float(f32(rt["x"] - OX)), float(f32(rt["y"])))],
                         at_tick=ms.tick)
        elif rt is not None:
            for path, key in ((0, "ul0"), (1, "ul1")):
                for _ in range(rt[key] - prev[key]):
                    match.submit(1, [A.UpgradeTower(sim_id, path)], at_tick=ms.tick)
        elif prev is not None:
            match.submit(1, [A.SellTower(sim_id)], at_tick=ms.tick)
        st["fr"], cur[0] = F[t], t
        n0 = len(ms.action_results)
        match.step()
        for res in ms.action_results[n0:]:
            assert res.accepted, res
            if isinstance(res.action, A.PlaceTower):
                sim_id = res.info["tower_id"]
                side.towers[sim_id].rng_state = int(rt["rng"])
        tw = side.towers.get(sim_id)
        if rt is not None:
            ticks.append((t, rt["rng"], {w["slot"]: (w["state"], round(w["timer"], 5), w["shots"]) for w in rt["weapons"]},
                          tw.rng_state & 0xFFFFFFFF,
                          {w.slot: (int(w.phase), round(float(w.timer), 5), w.shots_this_round) for w in tw.weapons
                           if w is not None}))
        now = set()
        for k in F[t].tasks:
            if k["is_projectile"] and (k["id"] in live or (k["owner_tower_id"] == tid and k["id"] not in real_p)):
                real_p.setdefault(k["id"], []).append((t, k["x"], k["y"], k["pierce"], bool(k["dead"])))
                if not k["dead"]:
                    now.add(k["id"])
            elif k["owner_tower_id"] == tid and CLS.get(k["vtable"]) == "17CAreaOfEffectTask":
                real_aoe.setdefault((round(k["x"], 3), round(k["y"], 3)), t)
        live = now
        for k in side.tasks.values():
            if getattr(k, "kind", "") == "projectile" and k.owner_tower == sim_id:
                sim_p.setdefault(k.id, []).append((t, float(f32(k.x + OX)), float(k.y), k.pierce_left, not k.alive))
        prev = rt
        if rt is None and not live and not any(k["owner_tower_id"] == tid for k in F[t].tasks):
            break
    return ticks, real_p, sim_p, real_aoe, log


def _check(frames, sgd, tid, monkeypatch):
    F, CLS = frames
    ticks, real_p, sim_p, real_aoe, log = _replay(F, CLS, sgd, tid, monkeypatch)
    for t, rrng, rw, srng, sw in ticks:
        assert (t, rrng, rw) == (t, srng, sw)
    rp = sorted(real_p.values(), key=lambda tr: tr[0][0])
    sp = sorted(sim_p.values(), key=lambda tr: tr[0][0])
    assert len(rp) == len(sp) >= 25 and len(ticks) > 900
    for rtr, stt in zip(rp, sp):
        assert rtr[0][0] == stt[0][0]  # birth tick
        sd = {r[0]: r for r in stt}
        for t, x, y, pierce, dead in rtr:
            if dead:  # the game shows the spike dead on its last tick; the sim has dropped it
                assert t not in sd or sd[t][4], t
                break
            s = sd[t]
            assert abs(s[1] - x) < 2e-4 and abs(s[2] - y) < 2e-4 and s[3] == pierce, (t, s, (x, y, pierce))
        else:
            assert stt[-1][0] == rtr[-1][0]
    return F, rp, real_aoe, log


def _health_checks(F, log, kinds):
    """sim damage of this tower on a bloon == the trace's health change (only bloons no other tower touched)."""
    n = 0
    by = {}
    for e in log:
        if e[0] == "dmg":
            by.setdefault((e[1], e[2]), []).append(e)
    for (t, bid), es in by.items():
        if {(e[3], e[4]) for e in es} != kinds or t - 1 not in F:
            continue
        pb = {b["id"]: b for b in F[t - 1].bloons}
        rb = {b["id"]: b for b in F[t].bloons if not b["removed"]}
        if bid not in pb or bid not in rb or es[-1][6] is None:
            continue
        if abs((pb[bid]["health"] - rb[bid]["health"]) - (es[0][5] - es[-1][6])) < 1e-4:
            n += 1
    return n


def test_640_spiked_mines_path(frames, sgd, monkeypatch):
    F, rp, real_aoe, log = _check(frames, sgd, 640, monkeypatch)
    assert [tr[0][3] for tr in rp[:4]] == [5, 5, 20, 16]
    aoes = [e for e in log if e[0] == "aoe"]
    assert len(aoes) == len(real_aoe) == 22
    from bloonsim.constants import STATUS_FLAGS

    nap = STATUS_FLAGS["Napalm"]
    for _, t, c, ids, mx, ch in aoes:
        assert real_aoe[c] == t  # explosion tick and centre
        assert mx == 40 and ch == [("Damage", "Plasma"), ("StatusEffect", "MultiLayerDamage"), ("StatusEffect", "Napalm")]
        pm = {b["id"]: b["status_mask"] for b in F[t - 1].bloons}
        burnt = {b["id"] for b in F[t].bloons if b["status_mask"] & nap and b["id"] in pm and not pm[b["id"]] & nap}
        assert burnt <= ids
    assert _health_checks(F, log, {(1, "Plasma"), (2, "Juggernaut")}) >= 1


def test_641_moab_shredr_path(frames, sgd, monkeypatch):
    F, rp, _, log = _check(frames, sgd, 641, monkeypatch)
    assert {tr[0][3] for tr in rp} == {5, 10}
    assert _health_checks(F, log, {(1, "Plasma"), (3, "MOABMauler")}) >= 200

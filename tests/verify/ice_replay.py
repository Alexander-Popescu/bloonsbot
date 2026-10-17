"""Forced-bloon replay of the two IceTowers (ids 618, 619) of the wattle_resorts Sandbox trace (slot 1).  [tv2-ice]

Each tick the sim's BLOONS phase is replaced by the trace's bloons of that tick (ids kept, health of the previous
frame). The sim's own statuses are carried per bloon id and run through ``status.tick_statuses`` in vector order,
with the positions before the move except for the bloons already processed (CBloonManager::Process: statuses then
move, bloon by bloon). Pops: a new bloon is matched to the vanished bloon (same path, nearest distance, direct
child type); the parent is processed in its pop tick, then ``status.on_pop`` copies its statuses to the children.
New bloons without a parent get the trace's statuses. Only the two ice towers act in this window.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from bloonsim.constants import STATUS_FLAGS
from bloonsim.data.gamedata import load_game_data
from bloonsim.engine import bloons as eb
from bloonsim.engine import status as STS
from bloonsim.engine import towers as T
from bloonsim.engine import weapons as W
from bloonsim.engine.phases import Phase
from bloonsim.f32 import f32
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import Match
from bloonsim.trace.view import MODE_BY_FLAG, bloon_name
from tests.conftest import trace_path

TRACE = str(trace_path("validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"))
SLOT = 1
OX = 256.0
TIDS = (618, 619)
VIRAL = STATUS_FLAGS["ViralFrost"]


def load_frames(lo: int = 10880, hi: int = 12780) -> dict[int, Any]:
    from bloonsim.trace.reader import Trace

    tr = Trace.open(TRACE)
    out = {}
    for fr in tr.frames(SLOT):
        if fr.tick < lo:
            continue
        if fr.tick > hi:
            break
        out[fr.tick] = fr
    return out


def _trace_statuses(b: dict) -> dict[int, Any]:
    out = {}
    for s in b["statuses"]:
        bit = int(s["type"])
        inst = STS.StatusInstance(bit=bit, remaining=f32(s["remaining"]), layers_left=int(s["layers"]),
                                  duration=f32(s["duration"]), permanent=float(s["duration"]) < 0)
        if bit in STS._WEAPON_STATUS_SLOT:  # unknown internals: plausible values
            inst.permanent = False
            inst.params = {"wse": {"fire_mode": 8 if bit == VIRAL else 0x41, "delay": 0,
                                   "max_re": -1 if bit == VIRAL else 2, "popped_at_apply": False,
                                   "expired": False, "depth": 49}}
        if bit == STATUS_FLAGS["DiminishingReturns"]:
            inst.params = {"timers": {STATUS_FLAGS["Ice"]: f32(s["remaining"])}, "counts": {STATUS_FLAGS["Ice"]: 1}}
        out[bit] = inst
    return out


def run(F: dict[int, Any], t0: int = 10900, t1: int = 12770) -> dict[str, Any]:
    gd = load_game_data(None, "Sandbox", "ClassicRules")
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",), ()), Loadout(("IceTower",), ())),
                      seed=0, map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    tindex = eb.tables(gd).index
    children = {n: set(d.children) for n, d in gd.bloons.items()}
    st: dict[str, Any] = {"frame": None, "prev": None, "sim": {}, "new_ids": set(), "t": None}
    inherited: set[tuple[int, int]] = set()
    fires: list[tuple] = []
    removes: list[tuple] = []
    orig_ffb = W.fire_from_bloon
    orig_rr = STS._run_remove

    def ffb(side, gd_, ctx, tower, slot, row, **kw):  # noqa: ANN001, ANN202
        b = side.bloons
        fires.append((st["t"], slot, int(b.id[row]), round(float(b.x[row]) + OX, 2), round(float(b.y[row]), 2)))
        return orig_ffb(side, gd_, ctx, tower, slot, row, **kw)

    def rr(side, gd_, ctx, row, inst):  # noqa: ANN001, ANN202
        # [fix-popremove] IceShards Remove calls: (tick, bloon, popped, layers left)
        if inst.bit == STATUS_FLAGS["IceShards"]:
            b = side.bloons
            removes.append((st["t"], int(b.id[row]), bool(b.popped[row]), int(inst.layers_left)))
        return orig_rr(side, gd_, ctx, row, inst)

    def bloons_override(ms, gd_, ctx):  # noqa: ANN001, ANN202
        if ctx.slot != SLOT:
            return
        side = ms.sides[SLOT]
        fr, pf = st["frame"], st["prev"]
        for tid in TIDS:
            rt = next((x for x in fr.towers if x["id"] == tid and not x["removed"]), None)
            sid = st["sim"].get(tid)
            if rt is not None and sid is None:
                tw = T.create_tower(side, gd, ctx, "IceTower", f32(rt["x"] - OX), f32(rt["y"]), owner=SLOT,
                                    price_paid=300.0)
                tw.rng_state = int(rt["rng"])
                st["sim"][tid] = sid = tw.id
            if sid is not None and rt is None and sid in side.towers:
                gone = T.remove_tower(side, ctx, sid)
                STS.on_tower_removed(side, sid, ctx=ctx, tower=gone)
            if rt is not None:
                tw = side.towers[sid]
                while (tw.p1, tw.p2) != (rt["ul0"], rt["ul1"]):
                    T.apply_upgrade(side, gd, ctx, tw, 0 if tw.p1 < rt["ul0"] else 1, 0.0)
                mode = MODE_BY_FLAG.get(rt["target_mode"])
                if mode and mode != tw.targeting:
                    tw.targeting = mode
        old = side.bloons
        nb = eb.BloonTable()
        prev_b = {b["id"]: b for b in pf.bloons if not b["removed"]} if pf else {}
        rows = []
        for b in fr.bloons:
            if b["removed"]:
                continue
            ti = tindex[bloon_name(b["type"])]
            m = b["status_mask"]
            rows.append(dict(id=b["id"], alive=True, popped=False, type_idx=ti, spawned_type_idx=ti,
                             health=prev_b[b["id"]]["health"] if b["id"] in prev_b else b["health"],
                             max_health=b["max_health"], route=b["path_index"], distance=b["distance"],
                             x=f32(b["x"] - OX), y=f32(b["y"]), camo=bool(m & STATUS_FLAGS["Camo"]),
                             regrow=bool(m & STATUS_FLAGS["Regen"]), sent=False, natural=False))
        cur_ids = {b["id"] for b in fr.bloons if not b["removed"]}
        vanished = [pb for pid, pb in prev_b.items() if pid not in cur_ids]
        fam: dict[int, list[int]] = {}
        orphans = []
        for b in fr.bloons:
            if b["removed"] or b["id"] in prev_b:
                continue
            cname = bloon_name(b["type"])
            cand = [pb for pb in vanished if pb["path_index"] == b["path_index"]
                    and abs(pb["distance"] - b["distance"]) < 40 and cname in children[bloon_name(pb["type"])]]
            if cand:
                par = min(cand, key=lambda pb: abs(pb["distance"] - b["distance"]))
                fam.setdefault(par["id"], []).append(b["id"])
            else:
                orphans.append(b["id"])
        for pid in fam:
            pb = prev_b[pid]
            ti = tindex[bloon_name(pb["type"])]
            rows.append(dict(id=pid, alive=True, popped=True, type_idx=ti, spawned_type_idx=ti, health=0.0,
                             max_health=pb["max_health"], route=pb["path_index"], distance=pb["distance"],
                             x=f32(pb["x"] - OX), y=f32(pb["y"]), camo=False, regrow=False, sent=False,
                             natural=False))
        rows.sort(key=lambda r: r["id"])
        nb.append_rows(rows)
        new_ids = [r["id"] for r in rows if r["id"] not in prev_b]
        for r in rows:
            if r["id"] in prev_b and r["id"] in old.statuses:
                nb.statuses[r["id"]] = old.statuses[r["id"]]
        side.bloons = nb
        active = np.ones(nb.n, dtype=np.bool_)
        for bid in new_ids:
            active[nb.row_of(bid)] = False
            nb.alive[nb.row_of(bid)] = False
        cur_pos = {}
        for i in range(nb.n):
            bid = int(nb.id[i])
            if bid in prev_b:
                cur_pos[i] = (nb.x[i], nb.y[i], nb.distance[i])
                pb = prev_b[bid]
                nb.x[i], nb.y[i], nb.distance[i] = f32(pb["x"] - OX), f32(pb["y"]), f32(pb["distance"])
        eb._grid_hook(ms, side, gd, ctx)
        moved = 0
        for i in STS.iter_status_ids(nb, nb.n, active):
            for j in range(moved, i):  # the bloons before this one in the vector have moved already
                if j in cur_pos:
                    nb.x[j], nb.y[j], nb.distance[j] = cur_pos[j]
            moved = max(moved, i)
            STS.tick_statuses(side, gd, ctx, i)
        for i, (x_, y_, d_) in cur_pos.items():
            nb.x[i], nb.y[i], nb.distance[i] = x_, y_, d_
        for bid in new_ids:
            nb.alive[nb.row_of(bid)] = True
        for pid in sorted(fam):
            if pid in nb.statuses:
                STS.on_pop(side, pid, sorted(fam[pid]), gd=gd, ctx=ctx)
                for cid in fam[pid]:
                    inherited.update((cid, bit) for bit in (nb.statuses.get(cid) or {}))
            nb.alive[nb.row_of(pid)] = False
        for bid in orphans:
            b = next(x for x in fr.bloons if x["id"] == bid and not x["removed"])
            s = _trace_statuses(b)
            if s:
                nb.statuses[bid] = s
        st["new_ids"] = set(orphans)
        eb._grid_hook(ms, side, gd, ctx)

    W.fire_from_bloon = ffb
    STS._run_remove = rr
    try:
        match = Match.new(cfg, gd, phase_overrides={Phase.BLOONS: bloons_override})
        ms = match.state
        out: dict[str, Any] = {"weapons": [], "rng": [], "status": [], "health": [], "fires": fires,
                               "removes": removes}
        prev = None
        for t in range(t0, t1 + 1):
            fr = F[t]
            prev_ids = {b["id"] for b in prev.bloons if not b["removed"]} if prev else set()
            st["frame"], st["prev"], st["t"] = fr, prev, t
            match.step()
            side = ms.sides[SLOT]
            for tid in TIDS:
                rt = next((x for x in fr.towers if x["id"] == tid and not x["removed"]), None)
                stw = side.towers.get(st["sim"].get(tid)) if st["sim"].get(tid) is not None else None
                if rt is None or stw is None:
                    continue
                sw = {w.slot: (int(w.phase), round(float(w.timer), 5), w.target or 0, w.shots_this_round)
                      for w in stw.weapons if w is not None}
                for w in rt["weapons"]:
                    rw = (w["state"], round(w["timer"], 5), w["target_id"], w["shots"])
                    s_ = sw.get(w["slot"])
                    if w["slot"] in (3, 4) and s_ is not None:  # disabled slots: the target field is not modelled
                        rw, s_ = rw[:2] + rw[3:], s_[:2] + s_[3:]
                    if rw != s_:
                        out["weapons"].append((t, tid, w["slot"], rw, s_))
                if rt["rng"] != stw.rng_state & 0xFFFFFFFF:
                    out["rng"].append((t, tid))
            sb = side.bloons
            srow = {int(sb.id[i]): i for i in range(sb.n)}
            for b in fr.bloons:
                if b["removed"] or b["id"] not in srow:
                    continue
                bid = b["id"]
                if bid in prev_ids and abs(float(sb.health[srow[bid]]) - b["health"]) > 1e-4:
                    out["health"].append((t, bid))
                if bid in st["new_ids"]:
                    continue
                real = {int(s["type"]): (round(s["remaining"], 4), -1 if s["layers"] == 0 else int(s["layers"]))
                        for s in b["statuses"]}
                sim = {}
                for bit, x in (sb.statuses.get(bid) or {}).items():
                    lay = int(x.layers_left)
                    if (bid, bit) in inherited and bit in real:
                        lay = real[bit][1]  # the trace shows +0x68 (NumPersists), the sim the layers left
                    sim[bit] = (round(float(x.remaining), 4) if not x.permanent else -1.0, lay)
                if real != sim:
                    out["status"].append((t, bid, real, sim))
            prev = fr
    finally:
        W.fire_from_bloon = orig_ffb
        STS._run_remove = orig_rr
    return out


def real_viral_spreads(F: dict[int, Any]) -> set[tuple[int, int]]:
    """(tick, bloon) where a bloon gets ViralFrost passed on (CViralFrostStatusEffect created by the slot-4 weapon:
    duration 0)."""
    out, had = set(), set()
    for t in sorted(F):
        now = set()
        for b in F[t].bloons:
            if b["removed"]:
                continue
            for s in b["statuses"]:
                if s["type"] == VIRAL:
                    now.add(b["id"])
                    if b["id"] not in had and abs(s["duration"]) < 1e-6:
                        out.add((t, b["id"]))
        had = now
    return out


def real_shard_sources(F: dict[int, Any]) -> dict[int, list[tuple[float, float]]]:
    """Ice Shards bursts per tick: the trace keeps each MultiFire's shards (one shared id) as tasks; spawn point."""
    out: dict[int, list[tuple[float, float]]] = {}
    seen = set()
    for t in sorted(F):
        for k in F[t].tasks:
            if k["owner_tower_id"] == 619 and k["is_projectile"] and k["id"] not in seen:
                seen.add(k["id"])
                out.setdefault(t, []).append((round(k["px"], 2), round(k["py"], 2)))
    return {t: sorted(v) for t, v in out.items()}

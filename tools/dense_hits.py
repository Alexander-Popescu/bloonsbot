"""How towers hit a dense bloon group: a live ``.btrace`` against the sim run from one of its frames.

  dense_hits.py TRACE SLOT AT [N] [--scan T0 T1] [--detail TOWER] [--power NAME TICK]

Real: the slot's frames AT+1..AT+N. Sim: the live loop's import of every frame up to AT (``live.importer.Importer``,
then ``live.state.fork_base``), run N ticks with no input (``--power``: one power cast) on the Python engine with
the C++ hot loops (``core="cpp"``; ``--core py`` the pure Python reference); its own natural / sent spawns are cleared each tick and every bloon that enters the real track
(distance < 5) is added after the sim's step of the tick it appears in, at that frame's distance and position
(``engine.bloons.add_bloon``; first targetable in the next tick, as in the game), so both fields get the same inflow. The
weapon fires per (tower, slot) are the ticks a weapon enters or restarts its cooldown (an aircraft's weapons under the
aircraft's game id, ``Importer.aircraft_ids``; its position at +1 / +30 / +60 / +120 / +170). Both are read the
same way per tick: per projectile (task record / sim projectile) its owner tower, pierce in its first frame, pierce
used, lifetime, the bloons that left the track within (bloon radius + MARGIN) of its path that tick (each to the
nearest projectile), and whether a bloon it popped was a child of a bloon the same projectile popped (child = a new
bloon further than 5 px along the track, parent = the nearest bloon gone that tick); per tower: shots (ticks it
spawned projectiles), shots per second, pops per projectile, rank of the shot's target among the bloons in range by
track distance (0 = furthest along); per field at +100 / +200 / +300: bloons, layers (type RBE) and lives.
``--scan T0 T1``: per real tick the slot's bloon count and new projectiles per tower (to pick AT).
"""
import argparse
import math
import statistics as S
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.constants import BLOON_TYPE_FLAGS, DT, STATUS_FLAGS, TARGET_MODE_FLAGS  # noqa: E402

MARGIN = 10.0
CORE = "cpp"  # MatchConfig.core of every fork (--core)
CHILD_PX = 15.0  # _entries: a new bloon this near (track distance) a bloon that left the same tick is its child
BL_AT = (1, 30, 60, 120, 170, 300)  # --farms: the bloons on the field compared at these ticks after the fork
_BNAME = {v: k for k, v in BLOON_TYPE_FLAGS.items()}
_SNAME = {v: k for k, v in STATUS_FLAGS.items()}
_HELD = {STATUS_FLAGS[k] for k in ("BloonChipperSuck", "ShredBloon", "MoveOnCurve")}
_BOOST = STATUS_FLAGS["BloonSpeedBoost"]
_CHIPPED = {STATUS_FLAGS[k] for k in ("BloonChipperSuck", "ShredBloon")}  # a Bloonchipper's bloon (no projectile)


def _fork(imp):
    """``live.state.fork_base`` with ``MatchConfig.core`` = CORE; every tower with an imported aim point keeps it
    (``flags["hand_aimed"]``: the player's recorded aim, as with no input in the real game; the "auto" hand-aim
    stand-in, ``engine.weapons.wants_auto_aim``, would re-aim it at every shot)."""
    from dataclasses import replace

    from bloonsim.live.state import fork_base
    f = fork_base(imp)
    f.config = replace(f.config, core=CORE)
    for side in f.sides:
        for t in side.towers.values():
            if t.aim_point is not None:
                t.flags["hand_aimed"] = True
    return f


def _fate(seq, ids):
    """``seq``: [(tick, {id: (type, held statuses)})] from the fork tick on -> per id of ``ids`` its states at the
    fork and every change after it ((tick, type, statuses) or (tick, 'gone'))."""
    out = {}
    for i in ids:
        ev, last = [], None
        for t, m in seq:
            v = m.get(i, "gone")
            if v != last:
                ev.append((t, v) if v == "gone" else (t, *v))
                last = v
            if v == "gone":
                break
        out[i] = ev
    return out
_MNAME = {v: k for k, v in TARGET_MODE_FLAGS.items()}


def _real_tick(fr, tr):
    """(bloons {id: (type, x, y, dist, hp)}, projectiles {(task pointer, hit id): (owner, x, y, px, py, pierce, hits,
    target, elapsed, lifetime)} (the projectiles of one MultiFire share the hit id), lives, towers {id: (name, tiers,
    mode, shots, x, y, range)})."""
    bl = {b["id"]: (_BNAME.get(b["type"], str(b["type"])), b["x"], b["y"], b["distance"], b["health"],
                    any(int(s["type"]) in _CHIPPED for s in b["statuses"]))
          for b in fr.bloons if not b["removed"] and not b["flags"][4]}
    pj = {(t["ptr"], t["id"]): (t["owner_tower_id"], t["x"], t["y"], t["px"], t["py"], t["pierce"], t["hits"], t["target_id"],
                    t["elapsed"], t["lifetime"]) for t in fr.tasks if t["is_projectile"] and not t["dead"]}
    tw = {t["id"]: (tr.tower_name(t["type"]), (t["ul0"], t["ul1"]), _MNAME.get(t["target_mode"], t["target_mode"]),
                    t["shots"], t["x"], t["y"], max((w["range"] for w in t["weapons"]), default=0.0))
          for t in fr.towers if not t["removed"]}
    tw.update({a["id"]: (f"aircraft of {a['parent_id']}", None, None, a["shots"], a["x"], a["y"],
                         max((w["range"] for w in a["weapons"]), default=0.0))
               for a in fr.aircraft or () if not a["removed"]})
    return bl, pj, int(fr.player["lives"]) if fr.player else None, tw


def _entries(fr, seen, prev):
    """The bloons of frame ``fr`` that enter the track this tick: first seen (id not in ``seen``), alive, distance
    < 5, and not a child: no bloon alive in the frame before (``prev``: {id: distance}) left within CHILD_PX track
    distance this tick (a bloon popped at the entrance leaves its children there, at distance < 5)."""
    alive = {b["id"] for b in fr.bloons if not b["removed"] and not b["flags"][4]}
    left = [d for i, d in prev.items() if i not in alive]
    return [b for b in fr.bloons if b["id"] not in seen and b["id"] in alive and float(b["distance"]) < 5
            and not any(abs(float(b["distance"]) - d) <= CHILD_PX for d in left)]


def _alive_dist(fr):
    return {b["id"]: float(b["distance"]) for b in fr.bloons if not b["removed"] and not b["flags"][4]}


def _real_weapons(fr):
    """{(tower or aircraft id, slot): (state, timer)} of a real frame (the input of :func:`_fires`)."""
    return {(t["id"], w["slot"]): (int(w["state"]), float(w["timer"])) for t in (*fr.towers, *(fr.aircraft or ()))
            if not t["removed"] for w in t.get("weapons", ())}


def _inv(imp, slot):
    """engine tower / aircraft id -> game id."""
    return {e: g for d in (imp.tower_ids[slot], imp.aircraft_ids[slot]) for g, e in d.items()}


def _sim_tick(ms, slot, gd, inv):
    side = ms.sides[slot]
    b = side.bloons
    order = gd.bloon_order
    bl = {int(b.id[i]): (order[int(b.type_idx[i])], float(b.x[i]), float(b.y[i]), float(b.distance[i]),
                         float(b.health[i]), bool(_CHIPPED & set(b.statuses.get(int(b.id[i])) or ())))
          for i in range(b.n) if b.alive[i] and not b.popped[i]}
    pj = {}
    for t in side.tasks.values():
        if getattr(t, "kind", None) == "projectile" and t.alive:
            pj[int(t.id)] = (inv.get(int(t.owner_tower), -int(t.owner_tower)), t.x, t.y, t.prev_x, t.prev_y,
                             int(t.pierce_left), None, t.target_bloon, float(t.elapsed),
                             t.private.get("lifetime"))
    return bl, pj, int(ms.players[slot].lives)


def _fires(seq):
    """``seq``: [(tick, {(tower, slot): (state, timer)})] -> {(tower, slot): [fire ticks]}: the ticks a weapon enters
    its cooldown (state 1, ``WeaponPhase.COOLDOWN``) or restarts it (timer lower than the frame before)."""
    out, prev = defaultdict(list), {}
    for t, ws in seq:
        for k, (s, tm) in ws.items():
            p = prev.get(k)
            if s == 1 and p is not None and (p[0] != 1 or tm < p[1]):
                out[k].append(t)
        prev = ws
    return out


def _sim_weapons(side, inv):
    """{(real tower id, slot): (phase, timer)} of the sim field (the input of :func:`_fires`)."""
    return {(inv.get(t.id, -t.id), j): (int(w.phase), float(w.timer)) for t in side.towers.values()
            for j, w in enumerate(t.weapons) if w is not None}


def _statuses(fr, tr):
    """The frame's status records other than Camo / Regen: (bloon, type, popped, health, distance, status, class,
    duration, remaining, layers, expired)."""
    return [(b["id"], _BNAME.get(b["type"]), b["flags"][4], round(float(b["health"]), 2), round(float(b["distance"]), 1),
             _SNAME.get(int(s["type"]), hex(int(s["type"]))), tr.classes.get(s["vtable"], "?"),
             round(float(s["duration"]), 4), round(float(s["remaining"]), 4), s["layers"], s["expired"])
            for b in fr.bloons if not b["removed"] for s in b["statuses"]
            if int(s["type"]) not in (STATUS_FLAGS["Camo"], STATUS_FLAGS["Regen"])]


def _unmatched(a, b, tol=0.5):
    """(type, distance) of ``a`` with no bloon of the same type within ``tol`` track distance in ``b`` (each ``b``
    bloon pairs once; the ids of bloons spawned after a fork differ between the game and the sim)."""
    left, out = sorted(b), []
    for v in sorted(a):
        j = next((k for k, w in enumerate(left) if w[0] == v[0] and abs(w[1] - v[1]) <= tol), None)
        if j is None:
            out.append(v)
        else:
            left.pop(j)
    return out


def _seg_d(x, y, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    ll = dx * dx + dy * dy
    u = 0.0 if ll == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / ll))
    return math.hypot(x - (ax + u * dx), y - (ay + u * dy))


def analyse(ticks, towers, radius, rbe, xy=lambda x, y: (x, y)):
    """``ticks``: [(tick, bloons, projs, lives)]. Per projectile and per tower stats (module doc). A bloon gone while
    a Bloonchipper holds it (``_CHIPPED``) is a pop of the nearest Bloonchipper of ``towers`` (positions through
    ``xy`` into the field's coordinates), under one projectile entry per tower and tick."""
    P = {}  # id -> dict
    chips = {i: xy(v[4], v[5]) for i, v in towers.items() if v[0] == "Bloonchipper"}
    parent, popper = {}, {}
    prev_b, prev_p = None, {}
    per_tick_lay = []
    for k, (t, bl, pj, lives) in enumerate(ticks):
        per_tick_lay.append((t, len(bl), sum(int(rbe.get(v[0], 0)) for v in bl.values()), lives))
        for pid, v in pj.items():
            q = P.get(pid)
            if q is None:
                P[pid] = q = {"owner": v[0], "first": t, "pierce0": v[5], "pierce": v[5], "hits": v[6], "last": t,
                              "lifetime": v[9], "target": v[7], "pops": [], "child_same": 0}
            if q["last"] == q["first"] + 1 or (q["first"] == t and "dir" not in q):  # the flight direction (degrees)
                q["dir"] = round(math.degrees(math.atan2(float(v[2]) - float(v[4]), float(v[1]) - float(v[3]))), 1)
            q["pierce"], q["last"] = v[5], t
            q.setdefault("xy0", (float(v[1]), float(v[2])))
            q["xyl"] = (float(v[1]), float(v[2]))
            if v[6] is not None:
                q["hits"] = v[6]
        if prev_b is not None:
            gone = {i: v for i, v in prev_b.items() if i not in bl}
            new = {i: v for i, v in bl.items() if i not in prev_b and v[3] > 5}
            for i, v in new.items():
                if gone:
                    parent[i] = min(gone, key=lambda g: abs(gone[g][3] - v[3]))
            for g, v in gone.items():
                if v[5] and chips:
                    c = min(chips, key=lambda i: math.hypot(chips[i][0] - v[1], chips[i][1] - v[2]))
                    q = P.setdefault(("chip", c, t), {"owner": c, "first": t, "pierce0": None, "pierce": None,
                                                      "hits": None, "last": t, "lifetime": None, "target": None,
                                                      "pops": [], "child_same": 0})
                    q["pops"].append(g)
                    q.setdefault("pop_at", []).append((t, g, v[0]))
                    popper[g] = ("chip", c, t)
                    continue
                best, bd = None, None
                for pid, w in pj.items():
                    a = prev_p.get(pid, w)[1:3] if pid in prev_p else (w[3], w[4])
                    d = _seg_d(v[1], v[2], a[0], a[1], w[1], w[2])
                    if d <= radius.get(v[0], 8.0) + MARGIN and (bd is None or d < bd):
                        best, bd = pid, d
                for pid, w in prev_p.items():  # a projectile that died this tick (pierce spent)
                    if pid in pj:
                        continue
                    d = math.hypot(v[1] - w[1], v[2] - w[2])
                    if d <= radius.get(v[0], 8.0) + MARGIN and (bd is None or d < bd):
                        best, bd = pid, d
                if best is not None:
                    P[best]["pops"].append(g)
                    P[best].setdefault("pop_at", []).append((t, g, v[0]))
                    popper[g] = best
                    if parent.get(g) is not None and popper.get(parent[g]) == best:
                        P[best]["child_same"] += 1
        prev_b, prev_p = bl, pj
    by_t = defaultdict(list)
    for pid, q in P.items():
        by_t[q["owner"]].append(q)
    out = {}
    n_ticks = len(ticks)
    for own, qs in by_t.items():
        shots = len({q["first"] for q in qs if q["pierce0"] is not None})  # not the Bloonchipper pop entries
        pops = [len(q["pops"]) for q in qs]
        used = [q["pierce0"] - q["pierce"] for q in qs if q["pierce0"] is not None and q["pierce0"] >= 0]
        out[own] = {"shots": shots, "proj": len(qs), "sps": shots / (n_ticks * float(DT)),
                    "pops_per_proj": S.mean(pops) if pops else 0.0, "pops_dist": dict(sorted(Counter(pops).items())),
                    "pops_per_shot": sum(pops) / shots if shots else 0.0,
                    "pierce0": dict(Counter(q["pierce0"] for q in qs)), "pierce_used": S.mean(used) if used else None,
                    "hits": S.mean([q["hits"] for q in qs if q["hits"] is not None])
                    if any(q["hits"] is not None for q in qs) else None,
                    "life_ticks": S.median([q["last"] - q["first"] + 1 for q in qs]),
                    "lifetime": qs[0]["lifetime"], "child_same": sum(q["child_same"] for q in qs),
                    "shot_ticks": sorted({q["first"] for q in qs})}
    return out, per_tick_lay, P


def _ranks(ticks, P, tw_pos):
    """Per tower: Counter of the shot target's rank among the bloons in range (track distance, 0 = furthest)."""
    out = defaultdict(Counter)
    at = {t: bl for t, bl, _pj, _l in ticks}
    for q in P.values():
        pos = tw_pos.get(q["owner"])
        bl = at.get(q["first"])
        if pos is None or bl is None or q["target"] is None or q["target"] not in bl:
            out[q["owner"]]["-"] += 1
            continue
        x, y, rng = pos
        inr = sorted((v[3] for v in bl.values() if math.hypot(v[1] - x, v[2] - y) <= rng + 8), reverse=True)
        d = bl[q["target"]][3]
        out[q["owner"]][inr.index(d) if d in inr else "out"] += 1
    return out


def farms(trace, slot, ats, n=600):
    """Per fork tick in ``ats`` (one import pass, ``live.state.fork_base`` at each): per farm weapon of field ``slot``
    the next four fire ticks (:func:`_fires`) real against the sim run ``n`` ticks with no input, and the bananas
    it spawned in those ``n`` ticks (real: new ``CCollectableTask`` records of that tower; sim: new collectables) with
    the sim's banana value (``CollectableState.value * money_multiplier``) as cash; the round starts seen."""
    from dataclasses import replace

    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.state import fork_base
    from bloonsim.match.match import Match
    from bloonsim.trace import dataset as DS
    tc = DS.open_context(trace)
    tr, gd = tc.trace, tc.gd
    imp = Importer(LiveContext.from_trace_context(tc))
    forks, rws, rban, seen, rnd, starts, tiers, names = {}, [], defaultdict(list), set(), None, [], {}, {}
    rflow, rend, rtl, rbl, rhold = [], {}, set(), {}, {}
    end = max(ats) + n
    for snap in snapshots_of(tr.frames()):
        if snap.tick > end:
            break
        imp.update(snap)
        fr = snap.frames.get(slot)
        if fr is None:
            continue
        for s_, f_ in snap.frames.items():  # the round flow: each field's round_end flag rise, the timer list
            e_ = int(f_.frame.get("round_end") or 0)
            if e_ and not rend.get(s_):
                rflow.append((snap.tick, f"field {s_} clear"))
            rend[s_] = e_
        f0_ = snap.frames.get(0)
        if f0_ is not None:
            tl = tuple((int(t["round"]), round(float(t["threshold"]), 3)) for t in f0_.timers)
            for x in tl:
                if x not in rtl:
                    rflow.append((snap.tick, f"timer {x} elapsed "
                                  f"{[round(float(t['elapsed']), 3) for t in f0_.timers if int(t['round']) == x[0]]}"))
            rtl = set(tl)
        if any(0 <= snap.tick - x <= n for x in ats):
            rhold[snap.tick] = {b["id"]: (_BNAME.get(b["type"]), tuple(sorted(
                _SNAME.get(int(s["type"]), "?") for s in b["statuses"] if int(s["type"]) in _HELD)))
                for b in fr.bloons if not b["removed"] and not b["flags"][4]}
        if any(snap.tick - x in BL_AT for x in ats):
            rbl[snap.tick] ={b["id"]: (_BNAME.get(b["type"], b["type"]), round(float(b["distance"]), 1))
                              for b in fr.bloons if not b["removed"] and not b["flags"][4]}
        r = int((fr.round or {}).get("round") or 0)
        if r != rnd:
            starts.append((r, snap.tick))
            rnd = r
        farm_ids = {t["id"] for t in fr.towers if tr.tower_name(t["type"]) == "BananaFarm"}
        for t in fr.towers:
            if t["id"] in farm_ids and any(snap.tick in (x, x + n) for x in ats):
                tiers[(t["id"], snap.tick)] = (t["ul0"], t["ul1"])
        rws.append((snap.tick, _real_weapons(fr)))
        names.update({t["id"]: (tr.tower_name(t["type"]), t["ul0"], t["ul1"]) for t in fr.towers})
        cur = set()
        for t in fr.tasks:
            if tr.classes.get(t["vtable"], "").endswith("CCollectableTask"):
                cur.add(t["ptr"])
                if t["ptr"] not in seen and t["owner_tower_id"] in farm_ids:  # new since the frame before
                    rban[t["owner_tower_id"]].append(snap.tick)
        seen = cur
        if snap.tick in ats:
            print(f"fork at {snap.tick}: real statuses other than Camo / Regen (bloon, type, popped, health, distance, "
                  f"status, class, duration, remaining, layers, expired):", _statuses(fr, tr))
            f = fork_base(imp)
            f.config = replace(f.config, core=CORE)
            forks[snap.tick] = (Match.from_state(f, gd), _inv(imp, slot))
    print("round starts (round, trace tick):", starts)
    rf = _fires(rws)
    for at, (m, inv) in sorted(forks.items()):
        side = m.state.sides[slot]
        b0 = side.bloons
        print(f"fork at {at}: popped rows at the fork (id, type, health, statuses):",
              [(int(b0.id[i]), gd.bloon_order[int(b0.type_idx[i])], float(b0.health[i]),
                [_SNAME.get(k, k) for k in (b0.statuses.get(int(b0.id[i])) or {})]) for i in range(b0.n)
               if b0.popped[i]])
        sws, sban, sval, ids =[(at, _sim_weapons(side, inv))], defaultdict(list), defaultdict(list), set()

        def shold():
            b = side.bloons
            return {int(b.id[i]): (gd.bloon_order[int(b.type_idx[i])], tuple(sorted(
                _SNAME[k] for k in (b.statuses.get(int(b.id[i])) or {}) if k in _HELD)))
                for i in range(b.n) if b.alive[i] and not b.popped[i]}
        held = sorted(i for i, v in rhold.get(at, {}).items() if v[1])
        print(f"fork at {at}: bloon stores at the fork (real tower: ids):",
              {inv.get(t.id, t.id): w.private["bloon_store"] for t in side.towers.values() for w in t.weapons
               if w is not None and "bloon_store" in w.private})
        shs = [(at, shold())]
        rs_ = m.state.round
        sflow, sdone, stl = [], {0: m.state.sides[0].round.completed_at, 1: m.state.sides[1].round.completed_at}, set()
        print(f"fork at {at}: sim timers at the fork {[(t.round, round(float(t.threshold), 3), round(float(t.elapsed), 3), t.reason) for t in rs_.timers]} "
              f"completed {sdone} host/guest completed_at {rs_.host_completed_at} {rs_.guest_completed_at}")
        for k in range(n):
            m.step(1)
            t_ = at + 1 + k
            for s_ in (0, 1):
                c_ = m.state.sides[s_].round.completed_at
                if c_ is not None and sdone.get(s_) is None:
                    sflow.append((t_, f"field {s_} clear"))
                sdone[s_] = c_
            for t in m.state.round.timers:
                x = (t.round, round(float(t.threshold), 3), t.reason)
                if x not in stl:
                    stl.add(x)
                    sflow.append((t_, f"timer {x}"))
            sws.append((t_, _sim_weapons(side, inv)))
            if held:
                shs.append((t_, shold()))
            if k + 1 in BL_AT:
                b = side.bloons
                sb = {int(b.id[i]): (gd.bloon_order[int(b.type_idx[i])], round(float(b.distance[i]), 1))
                      for i in range(b.n) if b.alive[i] and not b.popped[i]}
                rb = rbl.get(t_, {})
                print(f"  bloons at +{k + 1}: real {dict(Counter(v[0] for v in rb.values()))} sim "
                      f"{dict(Counter(v[0] for v in sb.values()))} | only real (type, distance) "
                      f"{_unmatched(rb.values(), sb.values())[:8]} | only sim "
                      f"{_unmatched(sb.values(), rb.values())[:8]} | sim natural list "
                      f"{side.round.natural_alive} {[(int(b.id[i]), *sb[int(b.id[i])]) for i in range(b.n) if b.natural[i] and int(b.id[i]) in sb][:8]}")
            for c in side.tasks.values():
                if getattr(c, "kind", None) == "collectable" and c.id not in ids:
                    ids.add(c.id)
                    g = inv.get(c.owner_tower, -c.owner_tower)
                    sban[g].append(t_)
                    sval[g].append(float(c.value) * float(c.money_multiplier))
        sf = _fires(sws)
        print(f"fork at {at} (round {max((r for r, t in starts if t <= at), default=0)}):")
        rfa = _fate(sorted((t, v) for t, v in rhold.items() if at <= t <= at + n), held)
        sfa = _fate(shs, held)
        for i in held:
            print(f"  held bloon {i}: real {rfa[i]} | sim {sfa[i]}")
        fs = {}
        for k in set(sf) | set(rf):
            r1 = next((x for x in rf.get(k, []) if at < x <= at + n), None)
            s1 = (sf.get(k) or [None])[0]
            if r1 is not None or s1 is not None:
                fs[f"{k[0]}/{k[1]} {names.get(k[0], ('?',))[0]}"] = (r1, s1) if r1 != s1 else r1
        print("  first shot (tower/slot: real tick, or (real, sim) when they differ):", dict(sorted(fs.items())))
        print("  round flow real:", [x for x in rflow if at - 200 < x[0] <= at + n])
        print("  round flow sim :", sflow)
        for k in sorted(set(sf) | {kk for kk in rf if any(at < x <= at + n for x in rf[kk])}, key=str):
            re_ = [x for x in rf.get(k, []) if at < x <= at + n]
            if names.get(k[0], ("",))[0] != "BananaFarm":  # other towers: only a first-four mismatch > 2 ticks
                s4 = sf.get(k, [])[:4]
                if (len(s4) != len(re_[:4]) or any(abs(x - y) > 2 for x, y in zip(re_[:4], s4))
                        or names.get(k[0], ("",))[0] == "Bloonchipper"):
                    print(f"  tower {k} {names.get(k[0])}: next fires real {re_[:4]} sim {s4}")
                continue
            v = sval.get(k[0]) or [0.0]
            nb_r = sum(1 for x in rban.get(k[0], []) if at < x <= at + n)
            nb_s = len(sban.get(k[0], []))
            print(f"  farm {k} tiers real {tiers.get((k[0], at))}..{tiers.get((k[0], at + n))}: next fires real "
                  f"{re_[:4]} sim {sf.get(k, [])[:4]} | bananas {nb_r} / {nb_s} cash at {S.mean(v):.1f} each: "
                  f"{nb_r * S.mean(v):.0f} / {sum(v):.0f} | banana ticks real "
                  f"{[x for x in rban.get(k[0], []) if at < x <= at + n]} sim {sban.get(k[0], [])}")


def placements(tr, slot, wait=600):
    """Per tower placement / upgrade of ``slot`` (the first frame the tower / tier appears): its weapons' (slot,
    state, timer, cooldown) in that frame (an upgrade: also in the frame before), the first tick its ``shots`` counter
    rises, the first tick a bloon is within the largest weapon range and whether one stays in range from then to the
    shot; per type and kind the delays appear -> shot and in range -> shot (min, median, max)."""
    seen, prevw, open_, rows, every = {}, {}, {}, [], set()
    for fr in tr.frames(slot):
        every.add(fr.frame.get("recorded_every"))
        bl = [(b["x"], b["y"]) for b in fr.bloons if not b["removed"] and not b["flags"][4]]
        cur = {}
        for t in fr.towers:
            if t["removed"]:
                continue
            i, tiers = t["id"], (t["ul0"], t["ul1"])
            ws = [(w["slot"], int(w["state"]), round(float(w["timer"]), 3), round(float(w["cooldown"]), 3))
                  for w in t["weapons"]]
            cur[i] = ws
            if seen.get(i) != tiers:
                kind = "place" if i not in seen else "upgrade"
                open_[i] = {"id": i, "type": tr.tower_name(t["type"]), "kind": kind, "tiers": tiers, "t0": fr.tick,
                            "w0": ws, "wprev": prevw.get(i) if kind == "upgrade" else None, "shots0": t["shots"],
                            "inr": None, "cont": True, "shot": None, "trail": []}
                seen[i] = tiers
            e = open_.get(i)
            if e is None:
                continue
            rng = max((float(w["range"]) for w in t["weapons"]), default=0.0)
            inr = any(math.hypot(x - t["x"], y - t["y"]) <= rng for x, y in bl)
            if inr and e["inr"] is None:
                e["inr"] = fr.tick
            elif not inr and e["inr"] is not None:
                e["cont"] = False
            if len(e["trail"]) < 8:
                e["trail"].append((fr.tick, ws[:2]))
            if t["shots"] > e["shots0"]:
                e["shot"] = fr.tick
            if e["shot"] is not None or fr.tick - e["t0"] > wait:
                rows.append(open_.pop(i))
        prevw = cur
    rows += open_.values()
    print("recorded_every", every)
    agg = defaultdict(lambda: ([], []))
    for e in rows:
        d1 = None if e["shot"] is None else e["shot"] - e["t0"]
        d2 = None if e["shot"] is None or e["inr"] is None or not e["cont"] else e["shot"] - max(e["t0"], e["inr"])
        print(f"{e['kind']} t{e['t0']} id {e['id']} {e['type']} {e['tiers']} weapons (slot state timer cooldown) "
              f"{e['w0']}" + (f" before {e['wprev']}" if e["wprev"] is not None else "") + f" | in range from "
              f"{e['inr']} (stays {e['cont']}) | first shot {e['shot']} | appear->shot {d1} in-range->shot {d2}"
              f" | trail {e['trail'][:4]}")
        if d1 is not None:
            agg[(e["type"], e["kind"])][0].append(d1)
        if d2 is not None:
            agg[(e["type"], e["kind"])][1].append(d2)
    for k, (a1, a2) in sorted(agg.items()):
        f = (lambda v: f"{min(v)} / {S.median(v)} / {max(v)} (n {len(v)})" if v else "-")
        print(f"  {k}: appear->shot {f(a1)} | in range (stays) ->shot {f(a2)}")


def exits(tr, slot):
    """Bloons of ``slot`` that leave the field: per bloon its last frame (tick, distance, path_index) and whether the
    lives dropped in the next frame; per path the largest last distance (the exit), and the gap exit - last distance
    of the bloons that left on a lives drop (leaks) and of those that left within 20 px of the exit with no drop."""
    last, lives_prev, out = {}, None, []
    prev_ids = set()
    for fr in tr.frames(slot):
        lv = int(fr.player["lives"]) if fr.player else None
        ids = {}
        for b in fr.bloons:
            if not b["removed"] and not b["flags"][4]:
                ids[b["id"]] = (fr.tick, float(b["distance"]), int(b["path_index"]), _BNAME.get(b["type"], b["type"]))
        drop = lives_prev is not None and lv is not None and lv < lives_prev
        for i in prev_ids - set(ids) if lv else ():  # lives 0: no drop can show any more
            out.append((*last[i], drop, fr.tick))
        last.update(ids)
        prev_ids, lives_prev = set(ids), lv
    end = defaultdict(float)
    for t, d, p, typ, drop, gone in out:
        end[p] = max(end[p], d)
    print("path exits (largest last distance):", {p: round(v, 2) for p, v in end.items()})
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine.paths import side_routes
    from bloonsim.trace.setup import trace_setup
    from bloonsim.unknowns import UnknownsConfig
    gd = load_game_data()
    st = trace_setup(tr, gd, fit_map=False)
    u = UnknownsConfig()
    for ms in gd.map(st.map_name).sides:
        rs = side_routes(gd, st.map_name, ms, u.link_flag_underground_bit, underground_span=u.underground_span)
        print(f"sim route lengths {st.map_name} map side {ms}:", {k: round(float(v.length), 3) for k, v in rs.items()})
    lk = [round(end[p] - d, 2) for t, d, p, typ, drop, gone in out if drop and end[p] - d < 30]
    for p in sorted(end):
        v = sorted((round(d, 2), typ) for t, d, pp, typ, drop, gone in out if pp == p and drop and end[p] - d < 30)
        print(f"path {p} leaks' last-frame distances (n {len(v)}): min {v[:3]} max {v[-3:]}")
    pn = [(t, typ, round(end[p] - d, 2)) for t, d, p, typ, drop, gone in out if not drop and end[p] - d < 20]
    print(f"leaks (left on a lives drop within 30 px of the exit): n {len(lk)}; exit - last distance: "
          f"{sorted(Counter(lk).items())[:30]}")
    print(f"left within 20 px of the exit with no lives drop (popped near the exit): n {len(pn)}:", pn[:30])


def map_routes(gd, name):
    """Per map side of ``name``: spawn nodes, spawn pattern, send path node and the sim's route lengths."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.unknowns import UnknownsConfig
    u = UnknownsConfig()
    out = {}
    for ms, msd in gd.map(name).sides.items():
        rs = side_routes(gd, name, ms, u.link_flag_underground_bit, underground_span=u.underground_span)
        out[ms] = msd
        print(f"sim map {name} side {ms}: spawn_nodes {list(msd.spawn_nodes)} spawn_pattern {msd.spawn_pattern} "
              f"bloon_send_path {msd.bloon_send_path} routes (start node: length) "
              f"{ {k: round(float(v.length), 3) for k, v in rs.items()} }")
    return out


def paths(tr, slot, n=80):
    """The path_index of every bloon entering ``slot``'s track (first seen at distance < 5; sent = the sent queue
    lost a bloon that tick) in order, with its round; children (first seen further in) against the nearest bloon gone
    that tick; beside the sim's rule (``engine.bloons.natural_spawn_node`` / ``_advance_pattern`` /
    ``reset_pattern_on_round_end``, sends on ``bloon_send_path``) emulated on the same entries per map side."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.setup import trace_setup
    gd = load_game_data()
    st = trace_setup(tr, gd, fit_map=False)
    sides = map_routes(gd, st.map_name)
    ent, kids, prev, qprev = [], Counter(), {}, None
    for fr in tr.frames(slot):
        q = sum(int(w["count"]) for w in fr.waves if w["queue"] == 0)
        sent_now, qprev = qprev is not None and q < qprev, q
        rnd = int((fr.round or {}).get("round") or 0)
        cur = {b["id"]: (float(b["distance"]), int(b["path_index"])) for b in fr.bloons if not b["removed"]}
        gone = {i: v for i, v in prev.items() if i not in cur}
        for i, (d, p) in cur.items():
            if i in prev:
                continue
            if d < 5:
                ent.append((fr.tick, rnd, "sent" if sent_now else "round", _BNAME.get(
                    next(b["type"] for b in fr.bloons if b["id"] == i), "?"), p))
            elif gone:
                g = min(gone, key=lambda k: abs(gone[k][0] - d))
                kids["same" if gone[g][1] == p else "other"] += 1
        prev = cur
    print(f"real entries (tick, round, origin, type, path_index), first {n}:", ent[:n])
    for o in ("round", "sent"):
        print(f"real {o} path sequence:", "".join(str(e[4]) for e in ent if e[2] == o)[:200])
    print("real children path_index against the nearest bloon gone that tick:", dict(kids))
    for ms, msd in sides.items():
        pat, pos, prnd, last_r, seq = msd.spawn_pattern, 0, 0, None, []
        for t, r, o, typ, p in ent:
            if last_r is not None and r != last_r and pat:
                prnd, pos = r % len(pat), 0  # reset_pattern_on_round_end: pattern[(round+1) % n][0] for round r+1
            last_r = r
            if o == "sent":
                node = msd.bloon_send_path
            else:
                node = msd.spawn_nodes[pat[prnd % len(pat)][pos % len(pat[prnd % len(pat)])]] if pat else \
                    msd.spawn_nodes[0]
            if pat:
                pos = (pos + 1) % len(pat[prnd % len(pat)])
            seq.append((node, p))
        print(f"sim rule on the same entries, map side {ms}: (sim start node, real path_index) counts",
              dict(Counter(seq)), "first 40", seq[:40])


SURVEY_EVERY, SURVEY_N = 600, 300


def survey_trace(path):
    """One trace, both slots: forks every SURVEY_EVERY ticks from 60 ticks after the first tower appears, each run
    SURVEY_N ticks with the real inflow (as the single fork of :func:`main`); per fork and real tower one row: type,
    tiers, real / sim shots and pops (:func:`analyse` on both), and the field at +SURVEY_N (bloons, layers)."""
    from bloonsim.engine.bloons import add_bloon
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.targeting import bloon_static
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.match.match import Match
    from bloonsim.trace import dataset as DS
    tc = DS.open_context(path)
    tr, gd = tc.trace, tc.gd
    st = bloon_static(gd)
    radius = {n: float(r) for n, r in zip(st.names, st.radius)}
    rbe = {n: int(r) for n, r in zip(st.names, st.rbe)}
    imp = Importer(LiveContext.from_trace_context(tc))
    seen, qprev, nxt, cur, rows, prev_alive = defaultdict(set), {}, None, None, [], {}
    for snap in snapshots_of(tr.frames()):
        imp.update(snap)
        roots = defaultdict(list)
        for s, fr in snap.frames.items():
            q = sum(int(w["count"]) for w in fr.waves if w["queue"] == 0)
            sent_now, qprev[s] = qprev.get(s) is not None and q < qprev[s], q
            for b in _entries(fr, seen[s], prev_alive.get(s, {})):
                m_ = int(b["status_mask"])
                roots[s].append((_BNAME[b["type"]], sent_now, bool(m_ & STATUS_FLAGS["Camo"]),
                                 bool(m_ & STATUS_FLAGS["Regen"]), float(b["distance"]),
                                 imp.ctx.xy(s, float(b["x"]), float(b["y"]))))
            seen[s].update(b["id"] for b in fr.bloons)
            prev_alive[s] = _alive_dist(fr)
            if nxt is None and any(not t["removed"] for t in fr.towers):
                nxt = snap.tick + 60
        if cur is not None and cur["at"] < snap.tick <= cur["at"] + SURVEY_N:
            m = cur["m"]
            for s in (0, 1):
                sp = m.state.sides[s].spawner
                sp.natural_waves, sp.send_queue, sp.self_queue = [], [], []
            m.step(1)
            for s in (0, 1):  # after the step, at the real frame's distance and position (as main)
                side = m.state.sides[s]
                for typ, sent, camo, regrow, dist, (x_, y_) in roots.get(s, ()):
                    bid_ = add_bloon(side, gd, StepContext(ms=m.state, gd=gd, tick=m.state.tick), typ, sent=sent,
                                     camo=camo, regrow=regrow)
                    r_ = side.bloons.row_of(bid_)
                    side.bloons.distance[r_], side.bloons.x[r_], side.bloons.y[r_] = dist, x_, y_
            for s, fr in snap.frames.items():
                bl, pj, lives, tw = _real_tick(fr, tr)
                cur["real"][s].append((snap.tick, bl, pj, lives))
                cur["towers"][s].update(tw)
                for i, v in tw.items():
                    cur["tiers0"][s].setdefault(i, v[1])
                for t_ in fr.towers:  # a hand-aimed tower whose manual target moves: re-aimed (input) in the window
                    if "manual_x" in t_ and t_["manual_x"] == t_["manual_x"] and cur["aim0"][s].setdefault(t_["id"], (t_["manual_x"], t_["manual_y"])) != (
                            t_["manual_x"], t_["manual_y"]):
                        cur["reaimed"][s].add(t_["id"])
                cur["now"][s] = set(tw)
                cur["powers"].add((s, tuple((p["key"], p["uses"]) for p in fr.powers)))
                cur["sim"][s].append((snap.tick, *_sim_tick(m.state, s, gd, cur["inv"][s])))
            for s in (0, 1):  # new bananas per farm: real = the importer's pickups, sim = new collectables
                for lab, cs in (("r", [c for c, _b in imp.pickups[s].values()]),
                                ("s", [c for c in m.state.sides[s].tasks.values()
                                       if getattr(c, "kind", None) == "collectable"])):
                    for c in cs:
                        if c.id not in cur["ban_seen"][lab, s]:
                            cur["ban_seen"][lab, s].add(c.id)
                            b_ = cur["ban"][lab, s][cur["inv"][s].get(c.owner_tower, -c.owner_tower)]
                            b_[0] += 1
                            b_[1] += float(c.value) * float(c.money_multiplier or 1.0)
            if snap.tick == cur["at"] + SURVEY_N:  # a power used inside the window (no input in the sim): no rows
                used = len({s_ for s_, _p in cur["powers"]}) != len(cur["powers"])
                if used:
                    print(f"  {Path(path).name} fork at {cur['at']}: a power used inside the window, left out")
                for s in (0, 1) if not used else ():
                    R, rl, _ = analyse(cur["real"][s], cur["towers"][s], radius, rbe)
                    Sx, sl, _ = analyse(cur["sim"][s], cur["towers"][s], radius, rbe,
                                        xy=lambda x, y, s=s: imp.ctx.xy(s, float(x), float(y)))
                    fld = (rl[-1][1:3] if rl else None, sl[-1][1:3] if sl else None)
                    for own, tw in cur["towers"][s].items():
                        if (own not in cur["inv"][s].values() or own not in cur["now"].get(s, ())
                                or cur["tiers0"][s][own] != tw[1] or own in cur["reaimed"][s]):
                            continue  # placed, upgraded, sold or re-aimed inside the window: the sim, with no input, has not
                        r, x = R.get(own, {}), Sx.get(own, {})
                        par = cur["towers"][s].get(int(tw[0].split()[-1])) if tw[1] is None else None
                        rows.append({"trace": Path(path).name, "slot": s, "at": cur["at"], "tower": own,
                                     "type": f"{par[0]} aircraft" if par else tw[0],  # an aircraft: its tower's
                                     "tiers": list((par or tw)[1]) if (par or tw)[1] else None,
                                     "rshots": r.get("shots", 0), "sshots": x.get("shots", 0),
                                     "rpops": sum(k * v for k, v in r.get("pops_dist", {}).items()),
                                     "spops": sum(k * v for k, v in x.get("pops_dist", {}).items()), "field": fld,
                                     "rban": cur["ban"]["r", s][own], "sban": cur["ban"]["s", s][own]})
                cur = None
        if nxt is not None and snap.tick == nxt:
            nxt += SURVEY_EVERY
            try:
                f = _fork(imp)
                cur = {"at": snap.tick, "m": Match.from_state(f, gd), "inv": {s: _inv(imp, s) for s in (0, 1)},
                       "real": defaultdict(list), "sim": defaultdict(list), "towers": defaultdict(dict),
                       "tiers0": defaultdict(dict), "now": {}, "powers": set(), "aim0": defaultdict(dict),
                       "reaimed": defaultdict(set),
                       "ban": defaultdict(lambda: defaultdict(lambda: [0, 0.0])), "ban_seen": {
                           (lab, s): {c.id for c in cs} for s in (0, 1) for lab, cs in (
                               ("r", [c for c, _b in imp.pickups[s].values()]),
                               ("s", [c for c in f.sides[s].tasks.values()
                                      if getattr(c, "kind", None) == "collectable"]))}}
            except Exception as e:  # noqa: BLE001 - a fork that cannot be built is reported and skipped
                print(f"  {Path(path).name} fork at {snap.tick}: {type(e).__name__}: {e}", flush=True)
                cur = None
    return rows


def survey(folder, out, part):
    """Every ``*/traces/validation/*.btrace`` under ``folder`` (``part`` K/N: every N-th from the K-th): the rows
    of :func:`survey_trace` written to ``out`` (JSON lines) after each trace."""
    import json
    files = sorted(Path(folder).rglob("traces/validation/*.btrace"))
    if part:
        k, n = (int(x) for x in part.split("/"))
        files = files[k::n]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as fh:
        for f in files:
            try:
                rows = survey_trace(str(f))
            except Exception as e:  # noqa: BLE001
                print(f"{f.name}: {type(e).__name__}: {e}", flush=True)
                continue
            for r in rows:
                fh.write(json.dumps(r) + "\n")
            fh.flush()
            print(f"{f.name}: {len(rows)} rows", flush=True)


BOT_TYPES = ("MonkeyApprentice", "Bloonchipper", "BananaFarm")


def _pops(r):
    """(real, sim) of a survey row: pops; a Banana Farm's bananas dropped."""
    return (r["rban"][0], r["sban"][0]) if r["type"] == "BananaFarm" else (r["rpops"], r["spops"])


def _off(r):
    """The row's pops differ by more than 10 % and at least 5."""
    a, b = _pops(r)
    return abs(b - a) >= 5 and abs(b - a) > 0.1 * max(a, b)


def survey_table(spec, table_out=None):
    """The rows of the ``+``-joined files (tower-forks with a shot or a banana) -> markdown, written to
    survey_table.md beside the first file: (2) the bot's types' rows, (1) every type and tier pair (forks, real / sim
    shots, real / sim pops (a farm: bananas and cash), sim / real, forks off (:func:`_off`), worst three by |sim -
    real| (trace, slot, fork tick, real, sim), mean field layers sim - real at +SURVEY_N) sorted by |sim - real| /
    max(real, 1) of the totals; (3) per type over the forks with real or sim pops >= 5: ``agrees on N of M forks``
    when at least 90 % are within 10 %, else ``differs`` with the direction of the sim's total."""
    import json
    rows = [json.loads(ln) for p in spec.split("+") for ln in Path(p).read_text().splitlines() if ln.strip()]
    agg, typ = defaultdict(list), defaultdict(list)
    for r in rows:
        if r["rshots"] or r["sshots"] or any(_pops(r)):
            agg[(r["type"], tuple(r["tiers"]) if r["tiers"] else None)].append(r)
            typ[r["type"]].append(r)
    out = []
    for k, rs in agg.items():
        rp, sp = (sum(_pops(r)[i] for r in rs) for i in (0, 1))
        worst = sorted(rs, key=lambda r: -abs(_pops(r)[1] - _pops(r)[0]))[:3]
        fd = [r["field"][1][1] - r["field"][0][1] for r in rs if r["field"] and r["field"][0] and r["field"][1]]
        cash = (f" (cash {sum(r['rban'][1] for r in rs):.0f} / {sum(r['sban'][1] for r in rs):.0f})"
                if k[0] == "BananaFarm" else "")
        out.append((abs(sp - rp) / max(rp, 1), f"| {k[0]} {list(k[1]) if k[1] else '-'} | {len(rs)} | "
                    f"{'yes' if len(rs) >= 5 else 'no'} | {sum(r['rshots'] for r in rs)} / "
                    f"{sum(r['sshots'] for r in rs)} | {rp} / {sp}{cash} | {sp / rp if rp else float('inf'):.3f} | "
                    f"{abs(sp - rp) / max(rp, 1):.3f} | {sum(map(_off, rs))} | " + "; ".join(
                        f"{w['trace'].removeprefix('btdb_').removesuffix('.btrace')} s{w['slot']} t{w['at']} "
                        f"{_pops(w)[0]}/{_pops(w)[1]}" for w in worst) + (f" | {S.mean(fd):+.1f} |" if fd else " | - |")))
    out.sort(key=lambda x: -x[0])
    head = ["| type tiers | forks | forks >= 5 | real / sim shots | real / sim pops (farm: bananas) | sim / real | "
            "rel. error | forks off | worst three (trace, slot, fork tick, real/sim) | field layers sim - real |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    lines = ["## (2) The bot's towers", ""] + head + [x[1] for x in out if x[1].split()[1] in BOT_TYPES]
    lines += ["", "## (1) Every tower type and tier pair", ""] + head + [x[1] for x in out]
    lines += ["", "## (3) Per tower type", ""]
    for t, rs in sorted(typ.items()):
        en = [r for r in rs if max(_pops(r)) >= 5]
        ok = sum(1 for r in en if not abs(_pops(r)[1] - _pops(r)[0]) > 0.1 * max(_pops(r)))
        rp, sp = (sum(_pops(r)[i] for r in en) for i in (0, 1))
        lines.append(f"- {t}: " + ("no fork with >= 5 pops" if not en else f"agrees on {ok} of {len(en)} forks"
                                   if ok >= 0.9 * len(en) else f"differs: sim pops {'more' if sp > rp else 'fewer'} "
                                   f"({sp} sim / {rp} real over {len(en)} forks, {ok} within 10 %)"))
    dst = Path(table_out) if table_out else Path(spec.split("+")[0]).with_name("survey_table.md")
    old = dst.read_text().split("## (2)")[0] if dst.exists() else ""  # a doc's own text above the tables is kept
    dst.write_text(old + "\n".join(lines) + "\n")
    print(f"{len(rows)} rows, {len(out)} type / tier rows; written to {dst}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("trace")
    ap.add_argument("slot", type=int)
    ap.add_argument("at", type=int, nargs="?")
    ap.add_argument("n", type=int, nargs="?", default=300)
    ap.add_argument("--scan", nargs=2, type=int)
    ap.add_argument("--detail", type=int, help="a real tower id: its projectiles one by one")
    ap.add_argument("--power", nargs=2, help="NAME TICK: the sim activates this power so that it acts in trace tick "
                                             "TICK (a real cast inside the window)")
    ap.add_argument("--bloon", type=int, help="with --scan: this bloon's records per frame")
    ap.add_argument("--statuses", action="store_true",
                    help="with --scan: per frame the status records other than Camo / Regen")
    ap.add_argument("--farms", help="AT,AT,...: the farms' next fires and bananas after a fork at each tick")
    ap.add_argument("--placements", action="store_true", help="per placement / upgrade: the delay to the first shot")
    ap.add_argument("--exits", action="store_true", help="the track distance of bloons in their last frame")
    ap.add_argument("--paths", action="store_true", help="the path index of the bloons entering, against the sim rule")
    ap.add_argument("--weapon", type=int, help="a real tower id: its weapons' state / timer per tick near each fire")
    ap.add_argument("--towers", action="store_true", help="the tower types per slot and the tick each first appears")
    ap.add_argument("--map", action="store_true", help="TRACE is a map name: its spawn pattern and the sim's routes")
    ap.add_argument("--survey", help="OUT: TRACE is a folder; the survey rows of every trace under it (survey_trace)")
    ap.add_argument("--part", help="with --survey: K/N, every N-th trace from the K-th")
    ap.add_argument("--survey-table", help="OUT[+OUT...]: the survey aggregate per tower type and tiers")
    ap.add_argument("--table-out", help="with --survey-table: the markdown file (its text above '## (2)' is kept)")
    ap.add_argument("--core", default="cpp", choices=("py", "cpp"), help="the forks' MatchConfig.core")
    a = ap.parse_args()
    global CORE
    CORE = a.core
    if a.survey_table:
        survey_table(a.survey_table, a.table_out)
        return
    if a.survey:
        survey(a.trace, a.survey, a.part)
        return
    if a.map:
        from bloonsim.data.gamedata import load_game_data
        map_routes(load_game_data(), a.trace)
        return
    if a.towers:
        from bloonsim.trace.reader import Trace
        p = Path(a.trace)
        for f in sorted(p.rglob("*.btrace")) if p.is_dir() else [p]:  # a folder: every trace under it
            tr, first = Trace.open(str(f)), {}
            for fr in tr.frames():
                for t in fr.towers:
                    first.setdefault((fr.slot, tr.tower_name(t["type"])), fr.tick)
            print(f.name, "tower types (slot, type: first tick):", dict(sorted(first.items())), flush=True)
        return
    if a.placements or a.exits or a.paths:
        from bloonsim.trace.reader import Trace
        tr = Trace.open(a.trace)
        (placements if a.placements else exits if a.exits else paths)(tr, a.slot)
        return
    if a.farms:
        farms(a.trace, a.slot, [int(x) for x in a.farms.split(",")])
        return
    from bloonsim.engine.targeting import bloon_static
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace import dataset as DS
    tc = DS.open_context(a.trace)
    tr = tc.trace
    gd = tc.gd
    st = bloon_static(gd)
    radius = {n: float(r) for n, r in zip(st.names, st.radius)}
    rbe = {n: int(r) for n, r in zip(st.names, st.rbe)}
    if a.scan:
        prev = set()
        for fr in tr.frames(a.slot):
            if fr.tick < a.scan[0]:
                continue
            if fr.tick > a.scan[1]:
                break
            bl, pj, lives, tw = _real_tick(fr, tr)
            if a.bloon == -3:  # the power records (key, uses, elapsed) and tower-modifier tasks, when uses / tasks change
                pw = ([(p["key"], p["uses"]) for p in fr.powers],
                      sum(1 for t in fr.tasks if tr.classes.get(t["vtable"], "").endswith("ApplyTowerModifierTask")))
                if pw != prev:
                    print(fr.tick, [(p["key"], p["uses"], round(p["elapsed"], 2)) for p in fr.powers], pw[1])
                prev = pw
                continue
            if a.bloon == -2:  # every bloon: (id, type, distance, path index, removed, popped, statuses)
                print(fr.tick, [(b["id"], _BNAME.get(b["type"]), round(float(b["distance"]), 1), b["path_index"],
                                 b["removed"], b["flags"][4], [_SNAME.get(int(s["type"])) for s in b["statuses"]])
                                for b in fr.bloons])
                continue
            if a.bloon is not None:
                print(fr.tick, [b for b in fr.bloons if b["id"] == a.bloon or (a.bloon < 0 and b["flags"][4])])
                continue
            if a.statuses:
                sts = _statuses(fr, tr)
                if sts:
                    print(fr.tick, sts)
                continue
            newp = Counter(v[0] for i, v in pj.items() if i not in prev)
            prev = set(pj)
            print(fr.tick, "lives", lives, "bloons", len(bl), dict(Counter(v[0] for v in bl.values())), "new proj",
                  {f"{o}:{tw.get(o, ('?',))[0]}": c for o, c in newp.items()}, "powers",
                  [(p["key"], p["uses"], round(p["elapsed"], 2)) for p in fr.powers], "other tasks",
                  dict(Counter(tr.classes.get(t["vtable"], t["vtable"]) for t in fr.tasks if not t["is_projectile"])),
                  [{k: v for k, v in t.items() if k not in ("vtable", "pad")} for t in fr.tasks
                   if tr.classes.get(t["vtable"], "").endswith("RandomFireTask")])
        return
    ctx = LiveContext.from_trace_context(tc)
    imp = Importer(ctx)
    real, towers, roots, shots0, rws, sws, rair, sair, aims = [], {}, defaultdict(list), {}, [], [], {}, {}, []
    seen, qprev, prev_alive = set(), None, {}
    drop, ptrs = None, set()  # --power: a placed power's drop point (the cast frame's new owner-less pile)
    for snap in snapshots_of(tr.frames()):
        if snap.tick <= a.at:
            imp.update(snap)
        fr = snap.frames.get(a.slot)
        if fr is None:
            continue
        if a.power and snap.tick == int(a.power[1]):
            from bloonsim.trace.inputs import _new_track_power_piles

            piles = _new_track_power_piles(fr, ptrs)
            drop = imp.ctx.xy(a.slot, *piles[0]) if piles else None
            print("power drop point (sim coordinates):", drop)
        ptrs = {k.get("ptr") for k in fr.tasks if not k["dead"]}  # a dead task's pointer can come back (inputs)
        if snap.tick == a.at:
            fr_at = fr
        q = sum(int(w["count"]) for w in fr.waves if w["queue"] == 0)
        sent_now, qprev = qprev is not None and q < qprev, q
        if a.at < snap.tick <= a.at + a.n:
            bl, pj, lives, tw = _real_tick(fr, tr)
            real.append((snap.tick, bl, pj, lives))
            towers.update(tw)
            for i, v in tw.items():
                shots0.setdefault(i, v[3])
            rws.append((snap.tick, _real_weapons(fr)))
            for t_ in fr.towers if a.detail is not None else ():  # the detail tower's manual target when it moves
                if t_["id"] == a.detail and "manual_x" in t_:
                    p_ = (round(float(t_["manual_x"]), 1), round(float(t_["manual_y"]), 1))
                    if not aims or aims[-1][1] != p_:
                        aims.append((snap.tick, p_))
            if snap.tick - a.at in BL_AT:
                rair[snap.tick] = {x["id"]: imp.ctx.xy(a.slot, float(x["x"]), float(x["y"]))
                                   for x in fr.aircraft or () if not x["removed"]}
            for b in _entries(fr, seen, prev_alive):  # the bloons entering the track: injected into the sim
                m_ = int(b["status_mask"])
                boost_ = next((float(s["remaining"]) for s in b["statuses"] if int(s["type"]) == _BOOST), None)
                roots[snap.tick].append((_BNAME[b["type"]], sent_now, bool(m_ & STATUS_FLAGS["Camo"]),
                                         bool(m_ & STATUS_FLAGS["Regen"]), float(b["distance"]),
                                         imp.ctx.xy(a.slot, float(b["x"]), float(b["y"])), b["id"], boost_))
        seen.update(b["id"] for b in fr.bloons)
        prev_alive = _alive_dist(fr)
        if snap.tick > a.at + a.n:
            break
    from bloonsim.match.match import Match
    fork = _fork(imp)
    print("import notes:", [n for n in imp.ctx.notes if n.startswith("fork")][-6:])
    print("projectile records at the fork (imported / dropped by reason):", imp.proj_counts[a.slot])
    print("tower modifiers at the fork:", {t.id: [(getattr(md, "name", None) or type(md).__name__) for md in
                                                  t.modifiers] for t in fork.sides[a.slot].towers.values()})
    seeded = defaultdict(set)  # sim projectile hit id -> the bloons whose hit ring holds it at the fork
    for bid, ring in fork.sides[a.slot].bloons.hit_ring.items():
        for h in ring:
            seeded[int(h)].add(int(bid))
    m = Match.from_state(fork, gd)
    inv = _inv(imp, a.slot)
    stw = {inv.get(t.id): t for t in fork.sides[a.slot].towers.values()}
    print("weapons at the fork (tower, slot): real state timer cooldown shots | sim phase timer cooldown_override shots")
    for t in (*fr_at.towers, *(fr_at.aircraft or ())):
        for w in t["weapons"]:
            s_ = stw.get(t["id"])
            ws = s_.weapons[w["slot"]] if s_ is not None and w["slot"] < len(s_.weapons) else None
            nm = f"aircraft of {t['parent_id']}" if "parent_id" in t else tr.tower_name(t["type"])
            print(f"  ({t['id']}, {w['slot']}) {nm}: {w['state']} {w['timer']:.4f} "
                  f"{w['cooldown']:.4f} {w['shots']} | " + (f"{int(ws.phase)} {ws.timer:.4f} {ws.cooldown_override} "
                                                             f"{ws.shots_this_round}" if ws else "-"))
    sim_tw = {inv.get(t.id, -t.id): (float(t.x), float(t.y)) for t in fork.sides[a.slot].towers.values()}
    from bloonsim.engine.bloons import add_bloon
    from bloonsim.engine.phases import StepContext
    sim = []
    sim0 = (a.at, *_sim_tick(m.state, a.slot, gd, inv))  # the fork's own frame
    side = m.state.sides[a.slot]
    pairs = {}  # real id of an injected bloon -> (sim id, entry tick, real / sim BloonSpeedBoost remaining at entry)
    if a.power:
        from bloonsim.match.actions import ActivatePower
        pd_ = gd.powers[a.power[0]]
        if pd_.targeting_side == "Opponent":
            # TRACE's SLOT is the target's field (the caster's mirror of it): the other slot casts one tick early, and
            # the message (transit 1) reaches SLOT in the NETWORK phase of the tick of frame TICK, the frame that
            # first shows the caster's use (the client fires its own cast on its mirror at once, ES 9.3)
            m.submit(1 - a.slot, [ActivatePower(a.power[0], transit_ticks=1)],
                     at_tick=imp.engine_tick(int(a.power[1])) - 2)
        elif drop is None:
            m.submit(a.slot, [ActivatePower(power=a.power[0])], at_tick=imp.engine_tick(int(a.power[1])) - 1)
        else:
            # a placed power: frame TICK first shows the pile (full pierce) and its first hit is in the next frame
            # (the game creates it after the tick's phases, ES 9.1 [s-late]); the sim's cast in that next tick fires
            # it before that tick's phases
            m.submit(a.slot, [ActivatePower(a.power[0], *drop)], at_tick=imp.engine_tick(int(a.power[1])))
    for k in range(a.n):
        sp = side.spawner  # the sim spawns nothing itself: the real entries are injected (same inflow)
        sp.natural_waves, sp.send_queue, sp.self_queue = [], [], []
        m.step(1)
        for typ, sent, camo, regrow, dist, (x_, y_), rid, rboost in roots.get(a.at + 1 + k, ()):
            # after the step, at the real frame's distance and position: first targetable next tick, as in the game
            bid_ = add_bloon(side, gd, StepContext(ms=m.state, gd=gd, tick=m.state.tick), typ, sent=sent, camo=camo,
                             regrow=regrow)
            r_ = side.bloons.row_of(bid_)
            side.bloons.distance[r_], side.bloons.x[r_], side.bloons.y[r_] = dist, x_, y_
            sb_ = (side.bloons.statuses.get(bid_) or {}).get(_BOOST)
            pairs[rid] = (bid_, a.at + 1 + k, rboost, None if sb_ is None else float(sb_.remaining), typ, sent)
        bl, pj, lives = _sim_tick(m.state, a.slot, gd, inv)
        sim.append((a.at + 1 + k, bl, pj, lives))
        sws.append((a.at + 1 + k, _sim_weapons(side, inv)))
        if k + 1 in BL_AT:
            sair[a.at + 1 + k] = {inv.get(t.id, -t.id): (float(t.x), float(t.y)) for t in side.towers.values()
                                  if t.kind == "aircraft"}
    rf, sf = _fires(rws), _fires(sws)
    if a.weapon is not None:  # per tick near each fire of that tower: real (state, timer) | sim (phase, timer)
        near = {x + d for k, v in (*rf.items(), *sf.items()) if k[0] == a.weapon for x in v for d in range(-14, 2)}
        sw = dict(sws)
        for t_, ws in rws:
            if t_ in near:
                print(f"  weapon {a.weapon} t{t_}:", {k[1]: (v[0], round(v[1], 4), sw.get(t_, {}).get(k))
                                                     for k, v in ws.items() if k[0] == a.weapon})
    for t_ in sorted(set(rair) | set(sair)):
        print(f"aircraft at +{t_ - a.at} (id: real x y | sim x y):",
              {i: (tuple(round(v, 1) for v in rair.get(t_, {}).get(i, ())),
                   tuple(round(v, 1) for v in sair.get(t_, {}).get(i, ())))
               for i in set(rair.get(t_, {})) | set(sair.get(t_, {}))})
    print("weapon fires (tower, slot): real n / sim n | real ticks | sim ticks")
    for k in sorted(set(rf) | set(sf), key=str):
        print(f"  {k} {towers.get(k[0], ('?',))[0]}: {len(rf.get(k, []))} / {len(sf.get(k, []))} | "
              f"{rf.get(k, [])[:16]} | {sf.get(k, [])[:16]}")
    R, rl, RP = analyse(real, towers, radius, rbe)
    Sx, sl, SP = analyse(sim, towers, radius, rbe, xy=lambda x, y: imp.ctx.xy(a.slot, float(x), float(y)))
    rr = _ranks(real, RP, {i: (v[4], v[5], v[6]) for i, v in towers.items()})
    sr = _ranks(sim, SP, {i: (sim_tw[i][0], sim_tw[i][1], towers[i][6]) for i in sim_tw if i in towers})
    print(f"trace {Path(a.trace).name} slot {a.slot} at {a.at} n {a.n} (engine tick {imp.engine_tick(a.at + 1)})")
    for own in sorted(set(R) | set(Sx), key=str):
        tw = towers.get(own, ("?", None, None, None, None, None, None))
        for lab, D, rk in (("real", R, rr), ("sim ", Sx, sr)):
            d = D.get(own)
            if d is None:
                print(f"  tower {own} {tw[0]} {tw[1]} {tw[2]} {lab}: no projectiles")
                continue
            print(f"  tower {own} {tw[0]} {tw[1]} {tw[2]} {lab}: shots {d['shots']} ({d['sps']:.2f}/s) proj "
                  f"{d['proj']} pierce0 {d['pierce0']} used {d['pierce_used'] and round(d['pierce_used'], 2)} hits "
                  f"{d['hits'] and round(d['hits'], 2)} life {d['life_ticks']} (lifetime {d['lifetime']}) pops/proj "
                  f"{d['pops_per_proj']:.2f} {d['pops_dist']} pops/shot {d['pops_per_shot']:.2f} child-same "
                  f"{d['child_same']} target rank {dict(rk.get(own, {}))}\n      shot ticks {d['shot_ticks']}")
    if a.detail is not None:
        for lab, PP in (("real", RP), ("sim ", SP)):
            print(f"  {lab} projectiles of tower {a.detail} (first, last, pierce first..last, pops, child-same, "
                  f"direction deg, last x y (as recorded), distance first..last frame):",
                  [(q["first"], q["last"], f"{q['pierce0']}..{q['pierce']}", len(q["pops"]), q["child_same"],
                    q.get("dir"), tuple(round(float(c), 1) for c in q["xyl"]),
                    round(math.dist(q["xy0"], q["xyl"]), 1))
                   for q in PP.values() if q["owner"] == a.detail])
        print(f"  real manual target of tower {a.detail} (tick, game x y; each change):", aims[:40])
    real0 = (a.at, *_real_tick(fr_at, tr)[:3])
    print("  sim hit rings seeded at the fork (projectile hit id: bloons):", {k: sorted(v) for k, v in seeded.items()})
    for lab, (_, lay0, PP) in (("real", analyse([real0] + real[:2], towers, radius, rbe)),
                               ("sim ", analyse([sim0] + sim[:2], towers, radius, rbe,
                                                xy=lambda x, y: imp.ctx.xy(a.slot, float(x), float(y))))):  # the first two ticks' pops
        print(f"  {lab} field at +0/+1/+2 {lay0}; pops at +1/+2 (tick, bloon, type, projectile, owner, seeded at the "
              f"fork):",
              sorted((t, g, ty, pid, q["owner"], g in seeded.get(pid, ()) if lab == "sim " else None)
                     for pid, q in PP.items() for t, g, ty in q.get("pop_at", ()) if t <= a.at + 2))
    for lab, tl in (("real", rl), ("sim ", sl)):
        print(f"  {lab} field (tick, bloons, layers, lives):",
              [x for x in tl if (x[0] - a.at) in (1, 30, 60, 120, 200, 300)])
    nroot = 0
    for (t_, rb, _p, _l), (_t, sb, _q, _m) in zip(real, sim):
        nroot += len(roots.get(t_, ()))
        if t_ - a.at in BL_AT:
            print(f"  field at +{t_ - a.at} (bloons entered so far {nroot}): real {dict(Counter(v[0] for v in rb.values()))}"
                  f" sim {dict(Counter(v[0] for v in sb.values()))}; sim held by a chipper "
                  f"{sum(1 for v in sb.values() if v[5])}, real {sum(1 for v in rb.values() if v[5])}")
    print("  real towers (id: name tiers mode, shots counter first..last frame, x y range):",
          {i: (v[0], v[1], v[2], f"{shots0.get(i)}..{v[3]}", round(v[4]), round(v[5]), round(v[6])) for i, v in
           towers.items()})
    if a.power and pairs:  # each injected bloon against its real one while both are unpopped: track distance, speed
        rd, sd = {t: b for t, b, _p, _l in real}, {t: b for t, b, _p, _l in sim}
        print("  entered bloons (real id/sim id type sent-flag entry tick: BloonSpeedBoost remaining at entry real | "
              "sim; ticks both alive; max |real - sim distance|; px per tick real / sim):")
        for rid, (sid, t0, rb, sb, typ, sent) in pairs.items():
            dd, vr, vs, prev = [], [], [], None
            for t in range(t0, a.at + a.n + 1):
                r_, s_ = rd.get(t, {}).get(rid), sd.get(t, {}).get(sid)
                if r_ is None or s_ is None:
                    break
                dd.append(abs(r_[3] - s_[3]))
                if prev is not None:
                    vr.append(r_[3] - prev[0])
                    vs.append(s_[3] - prev[1])
                prev = (r_[3], s_[3])
            print(f"    {rid}/{sid} {typ} {int(sent)} t{t0}: {rb and round(rb, 4)} | {sb and round(sb, 4)}; {len(dd)}; "
                  f"{max(dd, default=0):.3f}; {S.mean(vr) if vr else 0:.4f} / {S.mean(vs) if vs else 0:.4f}")


if __name__ == "__main__":
    main()

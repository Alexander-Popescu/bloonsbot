"""Base validity games (both seats replayed) against their records.

  sim_late_probe.py --base OUT.json                         the pool records' base games, survive agreement per band
  sim_late_probe.py --seats OUT.json                        every seat's towers and lives lost sim - record per round
  sim_late_probe.py --file OUT.json [--band 11-15]          worst base seats of a band
  sim_late_probe.py --match MID                             one base game round by round
  sim_late_probe.py --match MID --events SLOT R0 R1 [Q]     record lives steps beside sim leaks, per Q ticks
  sim_late_probe.py --match MID --watch SLOT T0 T1 STEP     the field's bloons and weapons every STEP ticks
  sim_late_probe.py --match MID --acts T0 T1 [--all]        the record's actions, boards, lives
  sim_late_probe.py --match MID --cash SLOT                 the record-cash sync beside the seat's banks
  sim_late_probe.py --match MID --trace TRACE SLOT [T0 [IGNORE ...]]   the base game against the recorder trace its
      record was built from (tools/build_dataset.py --out DIR --ingest TRACE --no-sim), frame by frame: first difference
  --dataset DIR   the records dataset folder (default paths.PRO_RECORDS_DATASET);  --lag N   send lag (a trace record: 0)
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.league import paths, validity as V  # noqa: E402
from bloonsim.players.pro import load_records  # noqa: E402


def _rec(mid):
    return load_records(str(paths.records_dataset(mid)))[mid]


def base_all(out, every=False, part=None, only=None):
    """Base games of every pool record (``every``: every record of the dataset; ``part`` "K/N": the K-th of N slices
    of that list), in this process; writes {"detail": [...]} and prints the band table."""
    from bloonsim.league.pool import load_pool
    ids = sorted(load_records(str(paths.records_dir()))) if every else V.pool_records(load_pool())
    if only:
        ids = only.split(",")
    if part:
        k, n = (int(x) for x in part.split("/"))
        ids = ids[k::n]
    res = []
    for mid in ids:
        g = V.run_match(_rec(mid), "base")
        print(mid, g["end"], g["lives"], g["wall_s"], (g["crash"] or "")[-200:], flush=True)
        res.append(g)
        Path(out).write_text(json.dumps({"detail": res}, default=str))
    by = {}
    for g in res:
        for s in (0, 1):
            for c in V.seat_cells(g, s):
                if "censored" not in c:
                    by.setdefault(c["band"], []).append(c)
    for b, cs in by.items():
        a = V._agg(cs)
        print(b, "survive", a["survive_agreement"], a["counts"]["survive_agree"], "/", a["counts"]["survive"],
              "death", a["death_agreement"], a["counts"]["died_agree"], "/", a["counts"]["died"],
              "lives_err", a["lives_error"])


def from_file(path, band):
    doc = json.loads(Path(path).read_text())
    rows = []
    for g in doc["detail"]:
        if g["mode"] != "base" or g.get("crash"):
            if g.get("crash"):
                print("CRASH", g["match_id"], g["mode"], str(g["crash"])[:200])
            continue
        rec = _rec(g["match_id"])
        gd = V._gd_of(rec)
        g = dict(g)
        g["record"] = {}
        for s in (0, 1):
            rr = V.recorded_rounds(rec, s, gd)
            g["record"][str(s)] = {"rounds": rr, **V.record_outcome(rec, s, rr)}
        for s in (0, 1):
            pr = V.part_round(g, s)
            for c in V.seat_cells(g, s):
                if c["band"] != band:
                    continue
                pro = (g.get("pro") or [None, None])[s] or {}
                rows.append((V._badness(c), g["match_id"], s, rec.get("map"), c, pr, pro, g["end"], g["lives"]))
    rows.sort(key=lambda x: -x[0])
    n = len([r for r in rows if "censored" not in r[4]])
    ag = len([r for r in rows if r[4].get("agree")])
    print(f"band {band}: {len(rows)} cells, {n} counted, {ag} agree")
    for b, mid, s, mp, c, pr, pro, end, lives in rows:
        if b < 5 and "censored" not in c:
            continue
        print(f"{mid}/{s} {mp} bad {b:.0f} {c}")
        print(f"    part {pr}")
        print(f"    end {end} lives {lives} dropped {pro.get('dropped_by')} refused {pro.get('refused_by')} "
              f"unplayed {pro.get('unplayed')}")


#: [edge] a leak stamped this many ticks or fewer from a round's end may fall on either side of it (stamp jitter)
EDGE_TICKS = 5


def seats(path):
    """Every seat of a --base file: the towers he placed, the per-round lives lost sim - record (rounds both played),
    and the sum of their absolute values; the towers placed before round 7 with rounds 1-6 lives lost sim/record;
    last lines: the seats with a rounds 1-6 difference per round, and [edge] the seats whose running total of lives lost
    differs at a round's end (rounds 1-6) by more than the record's lives lost stamped within EDGE_TICKS of that
    round's end."""
    from bloonsim.players.pro import record_round_starts
    n6 = a6 = ne = 0
    for g in json.loads(Path(path).read_text())["detail"]:
        rec = _rec(g["match_id"])
        rst = record_round_starts(dict(rec))
        r7 = rst.get(7, 1 << 60)
        off = int(rec.get("tick_offset") or 0)
        for s in (0, 1):
            tw = sorted({str(a.get("tower_type")) for a in rec.get("actions") or ()
                         if a.get("type") == "PlaceTower" and int(a.get("p", -1)) == s})
            tw6 = sorted({str(a.get("tower_type")) for a in rec.get("actions") or ()
                          if a.get("type") == "PlaceTower" and int(a.get("p", -1)) == s and int(a["tick"]) < r7})
            sim = {int(x[0]): x for x in g["rounds"][s]}
            d = [(int(x["r"]), int(sim[int(x["r"])][2] or 0) - int(x["lost"] or 0))
                 for x in g["record"][str(s)]["rounds"] if int(x["r"]) in sim]
            l6 = [(int(x["r"]), int(sim[int(x["r"])][2] or 0), int(x["lost"] or 0))
                  for x in g["record"][str(s)]["rounds"] if int(x["r"]) in sim and int(x["r"]) <= 6]
            e6 = sum(abs(a - b) for _r, a, b in l6)
            n6 += e6 > 0
            a6 += e6
            steps, prev = [], None
            for t, v in (rec.get("lives") or {}).get(str(s)) or ():
                if prev is not None and v is not None and int(v) < prev:
                    steps.append((int(t) - off, prev - int(v)))
                prev = prev if v is None else int(v)
            cs = cr = 0
            edge = False
            for r, a, b in l6:
                cs, cr = cs + a, cr + b
                end = rst.get(r + 1)
                slack = 0 if end is None else sum(n for t, n in steps if abs(t - int(end)) <= EDGE_TICKS)
                edge |= abs(cs - cr) > slack
            ne += edge
            print(f"{g['match_id']}/{s} {rec.get('map')} {','.join(tw)} abs {sum(abs(v) for _r, v in d)} "
                  + " ".join(f"{r}:{v:+d}" for r, v in d if v)
                  + f" | r1-6 towers {','.join(tw6)} lost sim/rec " + " ".join(f"{r}:{a}/{b}" for r, a, b in l6)
                  + (" | edge-diff" if edge else ""))
    print(f"seats with a rounds 1-6 lives difference: {n6}; summed |sim - rec| rounds 1-6: {a6}")
    print(f"[edge] seats whose rounds 1-6 running lives lost differs beyond the leaks within {EDGE_TICKS} ticks of a "
          f"round end: {ne}")


#: the bot's two defence towers (league.game.BOT_TOWERS without the farm)
BOT_DEF = ("Bloonchipper", "MonkeyApprentice")


def mid_rounds(files, r0=7, r1=12, big=5):
    """--base files: per seat, rounds r0..r1 lives lost sim/record; the seat's defence at round r1+1's start (the
    record's board, non-eco towers) and the share of its value in BOT_DEF; the seats by first round with
    |sim - rec| > big; the summed |sim - rec| per round; the seats whose defence is only BOT_DEF ([only]) or at
    least half BOT_DEF by value ([half])."""
    from bloonsim.league.reference import ECO_TOWERS, board_value
    from bloonsim.players.pro import record_round_starts
    first, tot, n_seat, crash, rows = {}, {r: 0 for r in range(r0, r1 + 1)}, 0, [], []
    for f in files:
        for g in json.loads(Path(f).read_text())["detail"]:
            if g.get("crash"):
                crash.append(g["match_id"])
                continue
            rec = _rec(g["match_id"])
            gd = V._gd_of(rec)
            t_end = record_round_starts(dict(rec)).get(r1 + 1, int((rec.get("ticks") or [0, 1 << 60])[1]))
            for s in (0, 1):
                board = {}
                for a in sorted(rec.get("actions") or (), key=lambda a: int(a["tick"])):
                    if int(a.get("p", -1)) != s or a.get("tower") is None or int(a["tick"]) > t_end:
                        continue
                    k, typ = int(a["tower"]), a.get("type")
                    if typ == "PlaceTower":
                        board[k] = [str(a.get("tower_type")), 0, 0]
                    elif typ == "UpgradeTower" and k in board and a.get("path") in (0, 1):
                        board[k][1 + int(a["path"])] += 1
                    elif typ == "SellTower":
                        board.pop(k, None)
                dv = [v for v in board.values() if v[0] not in ECO_TOWERS]
                tv = board_value(gd, dv)
                bv = board_value(gd, [v for v in dv if v[0] in BOT_DEF])
                sim = {int(x[0]): x for x in g["rounds"][s]}
                lr = [(int(x["r"]), int(sim[int(x["r"])][2] or 0), int(x["lost"] or 0))
                      for x in g["record"][str(s)]["rounds"] if r0 <= int(x["r"]) <= r1 and int(x["r"]) in sim]
                if not lr:
                    continue
                n_seat += 1
                for r, a, b in lr:
                    tot[r] += abs(a - b)
                fr = next((r for r, a, b in lr if abs(a - b) > big), None)
                if fr is not None:
                    first.setdefault(fr, []).append(f"{g['match_id']}/{s}")
                kind = "only" if dv and all(v[0] in BOT_DEF + ("MonkeyFarmer",) for v in dv) else "half" if tv and bv * 2 >= tv else ""
                mx = max(abs(a - b) for _r, a, b in lr)
                rows.append((kind, mx, f"{g['match_id']}/{s} {rec.get('map')} [{kind}] bot {bv:.0f}/{tv:.0f} max {mx} "
                             + " ".join(f"{r}:{a}/{b}" for r, a, b in lr)
                             + " | " + ",".join(sorted(f"{t}{p1}{p2}" for t, p1, p2 in dv))))
    print(f"seats with a round in {r0}..{r1} played in both: {n_seat}; crashed games: {crash}")
    for r in sorted(first):
        print(f"first round |sim-rec| > {big}: r{r} {len(first[r])} seats: {' '.join(first[r])}")
    print("summed |sim-rec| per round:", " ".join(f"r{r}:{v}" for r, v in tot.items()), "total", sum(tot.values()))
    for kind, _mx, line in sorted(rows, key=lambda x: (x[0] == "", x[0], -x[1])):
        print(line)


def ug_maps():
    """Every map of the dataset's records: its underground spans (``UnknownsConfig`` underground bit and span, both
    sides, every route), and its records."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.unknowns import UnknownsConfig
    unk = UnknownsConfig()
    by = {}
    for mid, rec in sorted(load_records(str(paths.records_dir())).items()):
        by.setdefault(str(rec.get("map")), []).append(mid)
    for mp, ids in sorted(by.items()):
        gd = V._gd_of(_rec(ids[0]))
        sp = {s: sum(len(r.underground) for r in side_routes(gd, mp, s, unk.link_flag_underground_bit,
                                                              underground_span=unk.underground_span).values())
              for s in ("left", "right")}
        print(f"{mp} spans {sp} records {len(ids)} {','.join(ids)}")


def versus(files, only=None, rmax=None):
    """--base files of the same records (``only`` "ID,ID": these) under different settings, the first the
    reference: per file the summed
    |sim - rec| lives lost (rounds both played) over all rounds and rounds 1-6 / 7-12 / 13+, the seats whose summed
    |sim - rec| is lower / equal / higher than in the first file, and the survive and death agreement of all cells.
    Only the records every file played without a crash count. A file "A+B+C" is one setting in parts. ``rmax``
    (--to-round): only rounds and band cells up to it."""
    rmax = rmax or 1 << 30
    def games(f):
        return [g for p in f.split("+") for g in json.loads(Path(p).read_text())["detail"] if not g.get("crash")]
    keep = set.intersection(*({g["match_id"] for g in games(f)} for f in files))
    if only:
        keep &= set(only.split(","))
    print(f"records counted: {len(keep)}")

    def load(f):
        out, cells = {}, []
        for g in games(f):
            if g["match_id"] not in keep:
                continue
            for s in (0, 1):
                sim = {int(x[0]): x for x in g["rounds"][s]}
                out[f"{g['match_id']}/{s}"] = {int(x["r"]): abs(int(sim[int(x["r"])][2] or 0) - int(x["lost"] or 0))
                                              for x in g["record"][str(s)]["rounds"]
                                              if int(x["r"]) in sim and int(x["r"]) <= rmax}
                cells += [c for c in V.seat_cells(g, s) if "censored" not in c and c["rounds"][1] <= rmax]
        return out, cells
    ref, _c = load(files[0])
    for f in files:
        d, cells = load(f)
        tot = lambda lo, hi: sum(v for s in d.values() for r, v in s.items() if lo <= r <= hi)  # noqa: E731
        cmp = [(sum(d[k].values()) > sum(ref[k].values())) - (sum(d[k].values()) < sum(ref[k].values()))
               for k in d if k in ref]
        a = V._agg(cells)
        print(f"{Path(f).name}: all {tot(0, 999)} r1-6 {tot(1, 6)} r7-12 {tot(7, 12)} r13+ {tot(13, 999)} | seats vs "
              f"first: better {cmp.count(-1)} same {cmp.count(0)} worse {cmp.count(1)} | survive "
              f"{a['survive_agreement']} {a['counts']['survive_agree']}/{a['counts']['survive']} death "
              f"{a['death_agreement']} {a['counts']['died_agree']}/{a['counts']['died']}")


def recv_stats():
    """``tick_recv`` - stamp of every recorded SendBloons input of the dataset, by sender slot (0 sends to 1: host to
    guest under ``UnknownsConfig.host_slot`` 0): sends, with ``tick_recv``, stale (<= -``pro.RECV_STALE_TICKS``),
    quartiles of the others."""
    from bloonsim.players.pro import RECV_STALE_TICKS
    from bloonsim.trace.dataset import INPUTS_DIR
    d = paths.records_dir()
    n, by = {0: 0, 1: 0}, {0: [], 1: []}
    for mid in sorted(load_records(str(d))):
        for x in json.loads((d / INPUTS_DIR / f"{mid}.json").read_text())["actions"]:
            if x["type"] == "SendBloons":
                n[int(x["player"])] += 1
                if x.get("tick_recv") is not None:
                    by[int(x["player"])].append(int(x["tick_recv"]) - int(x["tick"]))
    for p, v in by.items():
        ok = sorted(x for x in v if x > -RECV_STALE_TICKS)
        q = [ok[int(len(ok) * f)] for f in (0.1, 0.25, 0.5, 0.75, 0.9)] if ok else []
        print(f"sender {p}: sends {n[p]} with tick_recv {len(v)} stale {len(v) - len(ok)} "
              f"p10/p25/median/p75/p90 {q}")


def one(mid):
    rec = _rec(mid)
    g = V.run_match(rec, "base")
    print("end", g["end"], "lives", g["lives"], "crash", g["crash"], "result", rec.get("result"))
    for s in (0, 1):
        print(f"seat {s}", {k: v for k, v in g["record"][str(s)].items() if k != "rounds"})
        print("  pro", g["pro"][s])
        sim = {int(x[0]): x for x in g["rounds"][s]}
        rr = g["record"][str(s)]["rounds"]
        lb = V._lives_by_round(sim, rr[0]["lives"] if rr else None)
        print("    r | rec lives_end  sim | rec lost sim | rec def  sim def | sim cash income tick | rec cash income "
              "(next round start)")
        rst = (rec.get("round_state") or {}).get(str(s)) or {}
        for x in rr:
            r = int(x["r"])
            a = sim.get(r)
            n = rst.get(str(r + 1)) or {}
            x = {**x, "nc": n.get("cash"), "ni": n.get("income")}
            print(f"  {r:3d} | {x['lives_end']!s:>6} {lb.get(r)!s:>6} | {x['lost']!s:>5} "
                  f"{(a[2] if a else None)!s:>5} | {x['def_value_end']!s:>8} {(a[3] if a else None)!s:>8} | "
                  f"{(a[4] if a else None)!s:>8} {(a[5] if a else None)!s:>6} {(a[6] if a else None)!s:>6} | "
                  f"{x['nc']!s:>8} {x['ni']!s:>6}")


def events(mid, slot, r0, r1, q=60):
    """Seat ``slot``, rounds r0..r1: the record's lives steps beside the sim's leaks (per ``q`` ticks, by bloon type),
    and every rejected action of the game."""
    from collections import Counter
    rec = _rec(mid)
    off = int(rec.get("tick_offset") or 0)
    game = V.RecordGame(rec, "base")
    r = game.r
    i = 0
    leaks, rej, rstart, unk = {}, [], {}, Counter()
    while game.advance(60):
        evs = r.state.events.events
        for e in evs[i:]:
            k = str(getattr(e.kind, "value", e.kind))
            if k == "bloon_leaked" and e.player == slot:
                leaks.setdefault(int(e.tick) // q * q, Counter())[
                    f"{e.data.get('type')}{'' if e.data.get('sent') else '(nat)'}x{e.data.get('rbe')}"] += 1
            elif k == "action_rejected":
                rej.append((int(e.tick), e.player, dict(e.data)))
            elif k in ("unknown_fallback", "unimplemented"):
                unk[f"{k} {dict(e.data)}"] += 1
            elif k == "round_started":
                rstart[int(e.data.get("round", 0))] = int(e.tick)
        i = len(evs)
    print("sim round starts", rstart)
    print("unknowns", dict(unk))
    from bloonsim.players.pro import record_round_starts
    rs = record_round_starts(dict(rec))
    t0, t1 = rs.get(r0, 0), rs.get(r1 + 1, 1 << 60)
    print(f"ticks {t0}..{t1}; rejected actions:")
    for t, p, d in rej:
        print("  rej", t, p, d)
    tl = [(int(a) - off, int(b)) for a, b in (rec.get("lives") or {}).get(str(slot)) or () if b is not None]
    rows = {}
    prev = None
    for t, n in tl:
        if prev is not None and n != prev and t0 <= t <= t1:
            rows.setdefault(t // q * q, [0, None])[0] += prev - n
        prev = n
    for t, c in leaks.items():
        if t0 <= t <= t1:
            rows.setdefault(t, [0, None])[1] = c
    cr = cs = 0
    for t in sorted(rows):
        a, c = rows[t]
        s = sum(int(k.rsplit("x", 1)[1]) * v for k, v in (c or {}).items())
        cr += a
        cs += s
        rd = max((k for k, v in rs.items() if v <= t), default=0)
        print(f"  t {t:6d} r{rd:2d} rec -{a:4d} (sum {cr:4d}) | sim -{s:4d} (sum {cs:4d}) {dict(c) if c else ''}")
    for s in (0, 1):
        print("pro", s, game.players[s].stats())


def watch(mid, slot, t0, t1, step):
    """Seat ``slot``'s field every ``step`` ticks of t0..t1: bloons (type, distance, health), tasks, and each tower's
    weapons (phase, timer, target)."""
    from collections import Counter
    game = V.RecordGame(_rec(mid), "base")
    r = game.r
    while r.tick < t0 and game.advance(min(60, t0 - r.tick)):
        pass
    order = game.gd.bloon_order
    while r.tick <= t1:
        sd = r.state.sides[slot]
        b = sd.bloons
        rows = sorted(((float(b.distance[i]), order[int(b.type_idx[i])], float(b.health[i]), int(b.id[i]),
                        bool(b.sent[i])) for i in range(b.n) if b.alive[i]), reverse=True)
        print(f"t {r.tick} lives {r.state.players[slot].lives} bloons {len(rows)} tasks "
              f"{dict(Counter(type(t).__name__ for t in sd.tasks.values()))}")
        print("   ", " ".join(f"{n}{'' if s else '(n)'}#{i}@{d:.0f}" + (f"h{h:g}" if h != 1 else "")
                              for d, n, h, i, s in rows[:40]))
        for t in sd.towers.values():
            if "Farm" in t.type_name:
                continue
            print(f"    {t.id} {t.type_name} {t.p1}/{t.p2} ({t.x:.0f},{t.y:.0f}) {t.targeting} en {t.enabled} "
                  + " ".join(f"[{w.slot} {w.phase.name} {w.timer:.3f} tg {w.target}]" for w in t.weapons if w))
        stop = r.tick + step
        while r.tick < stop and game.advance(min(V.IMPOSE_EVERY_TICKS, stop - r.tick)):
            pass  # the imposed round start needs a call at least every IMPOSE_EVERY_TICKS
        if r.tick < stop:
            break


def cash(mid, slot):
    """Seat ``slot``'s record-cash sync ((o), ``ProReplayPlayer._set_cash``) beside its banks: every cash change with
    the banks' summed balance, every bank withdrawal and tower sale paid; totals of the raises and cuts."""
    from bloonsim.match.events import EventKind
    game = V.RecordGame(_rec(mid), "base")
    r, pl = game.r, game.players[slot]
    rows = []
    orig = pl._set_cash

    def bank():
        return sum(float(t.bank.balance) for t in r.state.sides[slot].towers.values()
                   if getattr(t, "bank", None) is not None and t.kind == "tower" and not t.flags.get("sold"))

    def set_cash(v):
        c = float(r.state.players[slot].cash)
        if abs(c - v) > 1e-3:
            rows.append((int(r.tick), "sync", round(v - c, 1), round(bank(), 1)))
        orig(v)
    pl._set_cash = set_cash
    i = 0
    while game.advance(60):
        evs = r.state.events.events
        for e in evs[i:]:
            if e.player == slot and e.kind in (EventKind.BANK_WITHDRAWN, EventKind.TOWER_SOLD):
                rows.append((int(e.tick), e.kind.value, round(float(e.data.get("amount") or e.data.get("value") or 0), 1),
                             round(bank(), 1)))
        i = len(evs)
    up = sum(x[2] for x in rows if x[1] == "sync" and x[2] > 0)
    dn = sum(x[2] for x in rows if x[1] == "sync" and x[2] < 0)
    for x in sorted(rows):
        print(*x)
    print(f"sync raises {up:.1f} cuts {dn:.1f}; raises while a bank held a balance "
          f"{sum(x[2] for x in rows if x[1] == 'sync' and x[2] > 0 and x[3] > 0):.1f}")


def trace_diff(mid, path, slot, t0, ignore):
    """Seat ``slot`` of the base game against the trace its record was built from, frame by frame from trace tick
    ``t0``: the first frame that differs and its differences (``ignore``: path globs of ``trace.view``)."""
    from bloonsim.trace.diff import group_ticks, rect_inverse_xform, rect_usable
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.sim_export import SimExporter, sim_frames
    from bloonsim.trace.view import Names, canonical, compare
    rec = _rec(mid)
    off = int(rec.get("tick_offset") or 0)
    game = V.RecordGame(rec, "base")
    r = game.r
    tr = Trace.open(path)
    ex = SimExporter(game.gd)
    sx = rect_inverse_xform(tr.match) if rect_usable(tr.match) else None
    n = 0
    for t, by in group_ticks(tr.frames()):
        target = t - off + 1
        if t < t0 or slot not in by or target < 1:
            continue
        while r.tick < target and game.advance(min(60, target - r.tick)):
            pass
        if r.tick != target:
            print("sim ended at", r.tick)
            break
        sim = sim_frames(ex, r.state, (slot,))[0]
        d = list(compare(canonical(by[slot], Names.of_trace(tr)),
                         canonical(sim, Names(ex.tower_names, ex.power_names, 0, 1), sx), tol=1e-5, ignore=ignore))
        n += 1
        if d:
            print(f"first difference: trace tick {t} (sim tick {r.tick}, offset {off}), {n} frames compared")
            for x in d[:30]:
                print("  ", x)
            return
    print(f"no difference in {n} frames")


def acts(mid, t0, t1, brief=True):
    rec = _rec(mid)
    off = int(rec.get("tick_offset") or 0)
    print("map", rec.get("map"), "players", [(p.get("towers"), p.get("powers_sim") or p.get("powers"))
                                             for p in rec.get("players") or ()])
    board = {0: {}, 1: {}}
    for a in sorted(rec.get("actions") or (), key=lambda a: int(a["tick"])):
        t = int(a["tick"]) - off
        p, k, typ = int(a.get("p", -1)), a.get("tower"), a.get("type")
        if k is not None and p in board:
            if typ == "PlaceTower":
                board[p][int(k)] = [a.get("tower_type"), 0, 0, a.get("x"), a.get("y")]
            elif typ == "UpgradeTower" and int(k) in board[p] and a.get("path") in (0, 1):
                board[p][int(k)][1 + int(a["path"])] += 1
            elif typ == "SellTower":
                board[p].pop(int(k), None)
        if t0 <= t <= t1 and (not brief or typ in ("PlaceTower", "UpgradeTower", "SellTower", "UseAbility",
                                                   "ActivatePower")):
            print(t, {k: v for k, v in a.items() if k not in ("tick", "income_before", "dt", "category")})
        if t > t1:
            break
    for p in (0, 1):
        print("board", p, board[p])
        print("lives", p, [(int(a) - off, b) for a, b in (rec.get("lives") or {}).get(str(p)) or ()
                           if t0 <= int(a) - off <= t1 + 3000])
    print("result", rec.get("result"), "ticks", [int(x) - off for x in rec.get("ticks") or ()],
          "rounds", [(x.get("round"), x.get("start")) for x in rec.get("rounds") or ()][-4:])


ap = argparse.ArgumentParser()
ap.add_argument("--acts", nargs=2, help="T0 T1 with --match: the record's actions in engine ticks")
ap.add_argument("--events", nargs="+", help="SLOT R0 R1 [TICKS PER ROW, default 60] with --match")
ap.add_argument("--watch", nargs=4, help="SLOT T0 T1 STEP with --match: the field's bloons and weapons")
ap.add_argument("--cash", type=int, help="SLOT with --match: the record-cash sync beside the seat's banks")
ap.add_argument("--file")
ap.add_argument("--band", default="11-15")
ap.add_argument("--match")
ap.add_argument("--base")
ap.add_argument("--all", action="store_true", help="with --acts: every action; with --base: every dataset record")
ap.add_argument("--part", help="K/N with --base: the K-th of N slices of the records")
ap.add_argument("--mid", nargs="+", help="--base files: rounds 7-12 lives lost sim/record per seat, bot-tower seats")
ap.add_argument("--seats", help="a --base file: every seat's towers and lives lost sim - record per round")
ap.add_argument("--dataset", help="the records dataset folder (sets paths.PRO_RECORDS_DATASET)")
ap.add_argument("--trace", nargs="+", help="TRACE SLOT [T0 [IGNORE ...]] with --match: the base game against "
                                             "the trace the record was built from, frame by frame")
ap.add_argument("--lag", type=int, help="replayed sends land this many ticks after their stamp (a trace record: 0)")
ap.add_argument("--rtt", help="paths.PRO_SEND_RTT_TICKS for this run: N, or none (every send at its stamp + --lag)")
ap.add_argument("--ids", help="ID,ID,... with --base: these records")
ap.add_argument("--ug-maps", action="store_true", help="the dataset's maps: underground spans and records")
ap.add_argument("--vs", nargs="+", help="--base files of the same records, the first the reference")
ap.add_argument("--unk", nargs="+", help="KEY=VALUE ...: UnknownsConfig fields for this run (str, int, float, bool)")
ap.add_argument("--recv-stats", action="store_true", help="tick_recv - stamp of the dataset's sends by sender slot")
ap.add_argument("--land", help="stamp:C0[,C1] (a send lands at its stamp + C of its sender slot) or recv:C0[,C1] (an "
                               "input with tick_recv at tick_recv + C, the others as today) instead of today's rule")
ap.add_argument("--to-round", type=int, help="R: every game stops 60 ticks after the record's round R+1 start")
a = ap.parse_args()
if a.to_round:
    from bloonsim.players.pro import record_round_starts as _rrs
    _end0 = V.record_end_tick

    def _end(rec):
        e, t = _end0(rec), _rrs(dict(rec)).get(a.to_round + 1)
        return e if t is None else min(t + 60, e if e is not None else 1 << 60)
    V.record_end_tick = _end
if a.land:
    from bloonsim.trace import inputs as TI
    _due0 = TI.due_tick
    _kind, _cs = a.land.split(":")
    _c = [int(x) for x in _cs.split(",")] * 2

    def _due(ta, send_lag=0, send_rtt=None):
        if _kind == "recv" and ta.tick_recv is not None:
            return int(ta.tick_recv) + _c[int(ta.player)]
        if _kind == "stamp" and isinstance(ta.action, TI.A.SendBloons):
            return int(ta.tick) + _c[int(ta.player)]
        return _due0(ta, send_lag, None if _kind == "stamp" else send_rtt)
    TI.due_tick = _due
if a.unk:
    from bloonsim.unknowns import UnknownsConfig
    _init = UnknownsConfig.__init__
    kv = dict(x.split("=", 1) for x in a.unk)

    def _unk_init(self, *args, **kw):
        _init(self, *args, **kw)
        for k, v in kv.items():
            cur = getattr(self, k)
            object.__setattr__(self, k, (v == "True") if isinstance(cur, bool) else type(cur)(v))
    UnknownsConfig.__init__ = _unk_init
if a.rtt is not None:
    paths.PRO_SEND_RTT_TICKS = None if a.rtt == "none" else int(a.rtt)
if a.dataset:
    paths.PRO_RECORDS_DATASET = str(Path(a.dataset).resolve())
if a.lag is not None:
    paths.PRO_SEND_LAG_TICKS = a.lag
if a.seats:
    seats(a.seats)
elif a.mid:
    mid_rounds(a.mid)
elif a.recv_stats:
    recv_stats()
elif a.ug_maps:
    ug_maps()
elif a.vs:
    versus(a.vs, a.ids, a.to_round)
elif a.base:
    base_all(a.base, a.all, a.part, a.ids)
elif a.match and a.acts:
    for m in a.match.split(","):
        print("==", m)
        acts(m, *[int(x) for x in a.acts], brief=not a.all)
elif a.match and a.trace:
    trace_diff(a.match, a.trace[0], int(a.trace[1]), int(a.trace[2]) if len(a.trace) > 2 else 0, a.trace[3:])
elif a.match and a.cash is not None:
    cash(a.match, a.cash)
elif a.match and a.watch:
    watch(a.match, *[int(x) for x in a.watch])
elif a.match and a.events:
    events(a.match, *[int(x) for x in a.events])
elif a.match:
    one(a.match)
else:
    from_file(a.file, a.band)

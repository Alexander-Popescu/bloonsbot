"""Base validity games (both seats replayed) per pool record, with each replayed seat's engine refusals (tick, reason,
input kind), record-cash sync raises / cuts, bank sets and its lasting lives differences against the record, exact
in time (:func:`exact`); and the table of two such files.

  validity_seats.py --run OUT.json [--part K/N] [--ids ID,ID | --ids ladder]   (a stopped part goes on)
  validity_seats.py --table OUT.json[+OUT2.json ...] [--vs BEFORE.json[+...]]
  validity_seats.py --diverge OUT.json[+...]   deaths per record, pass count, first round lives lost differ by > 5
"""
import argparse
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.league import validity as V  # noqa: E402
from bloonsim.league import paths  # noqa: E402
from bloonsim.players import pro as P  # noqa: E402


class _Log(Counter):
    def __init__(self, owner):
        super().__init__()
        self.owner, self.log = owner, []

    def __setitem__(self, k, v):
        if v > self.get(k, 0):
            self.log.append((int(getattr(self.owner, "_tnow", -1)), k))
        super().__setitem__(k, v)


def _patch():
    cls = P.ProReplayPlayer
    o_init, o_stats = cls._init_state, cls.stats

    def init(self, *a, **kw):
        o_init(self, *a, **kw)
        self.refused_by = _Log(self)
        self._x = [0.0, 0.0, 0]

    def stats(self):
        try:
            return _stats(self)
        except Exception:
            import traceback
            traceback.print_exc()
            raise

    def _stats(self):
        st = dict(o_stats(self))
        st["x_refusals"] = list(self.refused_by.log)
        st["x_raise"], st["x_cut"], st["x_syncs"] = round(self._x[0], 1), round(self._x[1], 1), self._x[2]
        st["x_misses"] = [list(m) for m in getattr(self, "core_misses", [])]
        return st
    cls._init_state, cls.stats = init, stats
    if hasattr(cls, "_set_cash"):
        o_set = cls._set_cash

        def set_cash(self, v):
            d = float(v) - float(self._cash_r.state.players[self.player].cash)
            if abs(d) > 1e-3:
                self._x[0 if d > 0 else 1] += d
                self._x[2] += 1
            o_set(self, v)
        cls._set_cash = set_cash
    V._pro_summary = lambda st: st
    G = V.RecordGame
    o_adv = G.advance

    def advance(self, n, **kw):
        """the sim's lives steps per seat from its LIVES_LOST / LIVES_GAINED events (exact ticks); at every chunk end
        the step list is checked against the seat's lives (a mismatch is counted in ``_xbad`` and resynced)."""
        r = self.r
        if not hasattr(self, "_xl"):
            self._xl, self._xi, self._xbad = [[(int(r.tick), int(r.state.players[s].lives))] for s in (0, 1)], 0, 0
            self._xk = [[], []]
            _GAMES[:] = [self]
        ok = o_adv(self, n, **kw)
        evs = r.state.events.events
        for e in evs[self._xi:]:
            k = str(getattr(e.kind, "value", e.kind))
            if k == "bloon_leaked" and e.player in (0, 1):  # (tick, type, rbe, sent)
                self._xk[e.player].append((int(e.tick), e.data.get("type"), e.data.get("rbe"), int(bool(e.data.get("sent")))))
            if k in ("lives_lost", "lives_gained") and e.player in (0, 1):
                tl = self._xl[e.player]
                a = int(e.data.get("amount") or 0)
                tl.append((int(e.tick), max(0, tl[-1][1] + (a if k == "lives_gained" else -a))))
        self._xi = len(evs)
        for s in (0, 1):
            v = int(r.state.players[s].lives)
            if self._xl[s][-1][1] != v:
                self._xbad += 1
                self._xl[s].append((int(r.tick), v))
        return ok
    G.advance = advance


_GAMES = []
WIN = 120  # a difference lasts when sim and record lives differ at both ends of this many ticks


def exact(rec, game, slot, end_tick):
    """Seat ``slot``: sim lives (event steps) against the record's lives timeline at every tick either steps (both
    step functions), inside the game (0..end_tick - WIN). A difference lasts at t when |sim - record| > 0 at t, at
    every tick in (t, t + WIN] where either steps, and at t + WIN. ``first``: first lasting tick, its round and size; ``d``: per round r with round r + 1 started, the
    lasting difference at the record's start tick of round r + 1 (0 when not lasting); ``max``: the largest lasting
    difference (tick, round, size); ``bands``: per round the largest |lasting difference| at any compared tick."""
    from bloonsim.players.pro import record_round_starts
    off = int(rec.get("tick_offset") or 0)
    rst = record_round_starts(dict(rec))
    rtl = sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(slot)) or () if n is not None)
    stl = game._xl[slot]

    from bisect import bisect_right
    keys = {id(rtl): [t for t, _ in rtl], id(stl): [t for t, _ in stl]}

    def at(tl, t):  # the step function's value at t (the last step at or before t)
        i = bisect_right(keys[id(tl)], t)
        return tl[i - 1][1] if i else None

    def raw(t):
        a, b = at(stl, t), at(rtl, t)
        return 0 if a is None or b is None else a - b

    def diff(t):  # the difference at t when it is nonzero at t, at every step tick in (t, t + WIN] and at t + WIN
        v = raw(t)
        if not v or not raw(t + WIN):
            return 0
        return v if all(raw(u) for u in ticks[bisect_right(ticks, t):bisect_right(ticks, t + WIN)]) else 0

    def rnd(t):
        return max((k for k, v in rst.items() if v <= t), default=0)
    hi = int(end_tick) - WIN
    ticks = sorted({t for t, _ in rtl} | {t for t, _ in stl} | set(rst.values()))
    first = mx = None
    per = {}
    for t in ticks:
        if t < 0 or t > hi:
            continue
        v = diff(t)
        if not v:
            continue
        r = rnd(t)
        per[r] = max(per.get(r, 0), abs(v))
        if first is None:
            first = (t, r, v)
        if mx is None or abs(v) > abs(mx[2]):
            mx = (t, r, v)
    d = {r: diff(rst[r + 1]) for r in sorted(rst) if r >= 1 and r + 1 in rst and rst[r + 1] <= hi}
    return {"first": first, "d": d, "max": mx, "per_round": per, "rec_steps": len(rtl), "sim_steps": len(stl)}


def _context(rec, slot, t):
    """powers cast by either seat in the 600 ticks before ``t`` (tick, caster, power) and the seat's tower types
    placed up to ``t``."""
    off = int(rec.get("tick_offset") or 0)
    acts = [(int(a["tick"]) - off, a) for a in rec.get("actions") or ()]
    return {"powers": [(tt, a.get("p"), a.get("power")) for tt, a in acts
                       if a.get("type") == "ActivatePower" and t - 600 <= tt <= t],
            "towers": sorted({str(a.get("tower_type")) for tt, a in acts if a.get("type") == "PlaceTower"
                              and int(a.get("p", -1)) == slot and tt <= t})}


def run(out, part, ids):
    from bloonsim.league.pool import load_pool
    _patch()
    if ids == "ladder":  # the ladder seats' records (tools/humans.py gate's 65)
        from bloonsim.league.pool import ladder_seats
        mids = sorted({str(s["match_id"]) for s in ladder_seats(load_pool())})
    else:
        mids = ids.split(",") if ids else V.pool_records(load_pool())
    if part:
        k, n = (int(x) for x in part.split("/"))
        mids = mids[k::n]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    res = json.loads(Path(out).read_text())["detail"] if Path(out).is_file() else []  # a stopped part goes on
    have = {g["match_id"] for g in res}
    for mid in mids:
        if mid in have:
            continue
        rec = P.load_records(str(paths.records_dataset(mid)))[mid]
        _GAMES[:] = []
        g = V.run_match(rec, "base")
        g["map"] = rec.get("map")
        g["rec_result"] = rec.get("result")
        if _GAMES and not g.get("crash"):
            game = _GAMES[0]
            end = min(int(g["end"]["tick"]), V.record_end_tick(rec) or 1 << 40)
            g["x_exact"] = []
            for s in (0, 1):
                x = exact(rec, game, s, end)
                x["ctx"] = _context(rec, s, x["first"][0]) if x["first"] else None
                g["x_exact"].append(x)
            g["x_sim_lives"], g["x_lives_resync"], g["x_leaks"] = game._xl, game._xbad, game._xk
        print(mid, g["end"], g["lives"], g["wall_s"], "first lasting", [x["first"] for x in g.get("x_exact") or ()],
              "resyncs", g.get("x_lives_resync"), (g["crash"] or "")[-300:], flush=True)
        res.append(g)
        Path(out).write_text(json.dumps({"detail": res}, default=str))


def _load(spec):
    return {g["match_id"]: g for p in spec.split("+") for g in json.loads(Path(p).read_text())["detail"]}


def _seat(g, s):
    """the exact lasting lives differences (:func:`exact`: per round end, first, largest, per round), death status,
    refusals, cash."""
    rec = g["record"][str(s)]
    ex = g["x_exact"][s]
    d = {int(r): int(v) for r, v in ex["d"].items()}
    lives = g.get("lives") or [None, None]
    sim_dead = lives[s] is not None and int(lives[s]) <= 0
    rd = bool(rec.get("died"))
    death = ("sim died r%s, record alive" % g["end"]["round"]) if sim_dead and not rd else (
        "record died r%s, sim alive" % rec.get("death_round")) if rd and not sim_dead and not (
        lives[1 - s] is not None and int(lives[1 - s]) <= 0) else None
    if rd and sim_dead and abs(int(g["end"]["round"]) - int(rec.get("death_round"))) > V.DEATH_ROUNDS:
        death = "died r%s, record r%s" % (g["end"]["round"], rec.get("death_round"))
    pro = (g.get("pro") or [None, None])[s] or {}
    fx = ex["first"]
    first, ftick = (fx[1], fx[0]) if fx else (None, None)
    return {"d": d, "per": {int(r): int(v) for r, v in ex["per_round"].items()}, "fx": fx, "max": ex["max"],
            "ctx": ex.get("ctx"), "death": death, "ref": pro.get("refused", 0), "ref_by": pro.get("refused_by_kind") or {},
            "ref_first": (pro.get("x_refusals") or [None])[0], "drop": pro.get("dropped_by") or {},
            "raise": pro.get("x_raise"), "cut": pro.get("x_cut"), "syncs": pro.get("x_syncs"),
            "cash_set_abs": pro.get("cash_set_abs"), "bank_set": pro.get("bank_set"),
            "bank_set_abs": pro.get("bank_set_abs"), "first": first, "first_tick": ftick,
            "misses": pro.get("x_misses") or []}


def table(spec, vs):
    """Per seat its line; per band (rounds with the next round started): seats compared, median / worst of the
    seat's largest |lasting difference at a round end| in the band, seats with a lasting difference at any compared
    tick of the band; the seats whose first lasting difference is in rounds 1-10 with the powers of the 600 ticks
    before it and the seat's tower types."""
    A = _load(spec)
    B = _load(vs) if vs else {}
    bands = V.bands()
    agg = {b: [] for b, _lo, _hi in bands}
    aggb = {b: [] for b, _lo, _hi in bands}
    anyd = Counter()
    early, deaths = [], []
    nref = ndeath = nrefb = ndeathb = 0
    for mid in sorted(A):
        g = A[mid]
        if g.get("crash"):
            print(f"{mid} CRASH {g['crash'][-300:]}")
            continue
        for s in (0, 1):
            x = _seat(g, s)
            y = _seat(B[mid], s) if mid in B and not B[mid].get("crash") else None
            for b, lo, hi in bands:
                v = [abs(z) for r, z in x["d"].items() if lo <= r <= hi]
                if v:
                    agg[b].append(max(v))
                    anyd[b] += any(z for r, z in x["per"].items() if lo <= r <= hi)
                w = [abs(z) for r, z in y["d"].items() if lo <= r <= hi] if y else []
                if w:
                    aggb[b].append(max(w))
            if x["fx"] and x["fx"][1] <= 10:
                early.append((mid, s, g.get("map"), x["fx"], x["ctx"]))
            nref += x["ref"] > 0
            ndeath += x["death"] is not None
            if x["death"]:
                deaths.append(f"{mid}/{s} {g.get('map')}: {x['death']}")
            if y:
                nrefb += y["ref"] > 0
                ndeathb += y["death"] is not None
            sa = sum(abs(v) for v in x["d"].values())
            sb = sum(abs(v) for v in y["d"].values()) if y else None
            mx = x["max"] or (None, None, 0)
            print(f"{mid}/{s} {g.get('map')} | refused {x['ref']} {x['ref_by']} first {x['ref_first']} | drop "
                  f"{x['drop']} | sum|round-end dl| {sa} (before {sb}) max t{mx[0]} r{mx[1]}:{mx[2]:+d} first "
                  f"{x['fx']} | round ends {' '.join(f'{r}:{v:+d}' for r, v in sorted(x['d'].items()) if v)} | "
                  f"death {x['death']} (before {y['death'] if y else '-'}) | sync +{x['raise']} "
                  f"{x['cut']} n{x['syncs']} banks {x['bank_set']} abs {x['bank_set_abs']}"
                  + (f" | before refused {y['ref']} {y['ref_by']} first {y['ref_first']} first-diff r{y['first']}"
                     if y else ""))
            if x["misses"]:
                print("    misses", x["misses"][:4])
    print(f"lasting = |sim - record| > 0 at t, at every step tick of either in (t, t+{WIN}] and at t+{WIN}; band value per seat = its largest |lasting difference| at a "
          "round end (record's next round start) in the band")
    for b, _lo, _hi in bands:
        v, w = agg[b], aggb[b]
        if v:
            print(f"band {b}: seats {len(v)} median {statistics.median(v)} worst {max(v)} seats with a lasting "
                  f"difference {anyd[b]}" + (f" | before: seats {len(w)} median {statistics.median(w)} worst {max(w)}"
                                             if w else ""))
    print("first lasting difference in rounds 1-10 (tick, round, sim - record) | powers t-600..t (tick, caster, "
          "power) | defender's tower types:")
    for mid, s, mp, fx, ctx in sorted(early, key=lambda e: (e[3][1], e[3][0])):
        print(f"  {mid}/{s} {mp} t{fx[0]} r{fx[1]} {fx[2]:+d} | {(ctx or {}).get('powers')} | "
              f"{(ctx or {}).get('towers')}")
    print(f"seats with a refusal {nref} (before {nrefb}); death mismatches {ndeath} (before {ndeathb}):", deaths)
    print("sim lives resyncs (event steps != seat lives at a chunk end):",
          {m: g.get("x_lives_resync") for m, g in A.items() if g.get("x_lives_resync")})


def top(spec, rmax=10, n=5):
    """The ``n`` seats with the largest |lives difference| at a round end in rounds 1..rmax (one row per seat)."""
    rows = []
    for mid, g in sorted(_load(spec).items()):
        if g.get("crash"):
            continue
        for s in (0, 1):
            d = {r: v for r, v in _seat(g, s)["d"].items() if r <= rmax}
            if d:
                r, v = max(d.items(), key=lambda kv: (abs(kv[1]), -kv[0]))
                rows.append((abs(v), f"{mid}/{s} {g.get('map')} r{r} {v:+d} | " + " ".join(
                    f"{k}:{x:+d}" for k, x in sorted(d.items()) if x)))
    for _v, line in sorted(rows, reverse=True)[:n]:
        print(line)


def _at(tl, t):
    from bisect import bisect_right
    i = bisect_right([x for x, _ in tl], t)
    return tl[i - 1][1] if i else None


def _div_rows(A, tol):
    """per record of ``A`` (``--run`` games): (ok, gap, mid, g, rec, off, first, deaths) as :func:`diverge` prints
    them, and every seat-round's |lives lost sim - record|."""
    from bloonsim.players.pro import record_round_starts
    at, rows, dlost = _at, [], []
    for mid in sorted(A):
        g = A[mid]
        if g.get("crash") or "x_sim_lives" not in g:
            print(f"{mid} CRASH {(g.get('crash') or 'no lives')[-200:]}")
            continue
        rec = P.load_records(str(paths.records_dataset(mid)))[mid]
        off = int(rec.get("tick_offset") or 0)
        rst = record_round_starts(dict(rec))
        rd = [s for s in (0, 1) if g["record"][str(s)].get("died")]
        rdead, rr = (rd[0], int(g["record"][str(rd[0])]["death_round"])) if rd else (None, None)
        sd = [s for s in (0, 1) if g["lives"][s] is not None and int(g["lives"][s]) <= 0]
        sdead, sr = (sd[0], int(g["end"]["round"])) if sd else (None, None)
        ok = rdead == sdead and (rdead is None or abs(sr - rr) <= V.DEATH_ROUNDS)
        end = min(int(g["end"]["tick"]), V.record_end_tick(rec) or 1 << 40)
        rtl = [sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(s)) or () if n is not None)
               for s in (0, 1)]
        stl = [[tuple(x) for x in g["x_sim_lives"][s]] for s in (0, 1)]
        gap, first, rl = 0, None, []
        for r in sorted(rst):
            t0, t1 = rst[r], min(rst.get(r + 1, end), end)
            if t0 >= end:
                break
            for s in (0, 1):
                a0, a1, b0, b1 = at(stl[s], t0), at(stl[s], t1), at(rtl[s], t0), at(rtl[s], t1)
                if None in (a0, a1, b0, b1):
                    continue
                gap = max(gap, abs(a0 - b0))
                ls, lr = a0 - a1, b0 - b1
                dlost.append(abs(ls - lr))
                rl.append((r, s, t0, t1, ls, lr))
                if first is None and abs(ls - lr) > tol:
                    first = (r, s, t0, t1, ls, lr)
        if first:  # the seat's lives gap (sim - record) at the window's end and two rounds later
            r, s, t0, t1 = first[:4]
            t2 = min(rst.get(r + 3, end), end)
            first += ((at(stl[s], t1) - at(rtl[s], t1)), (at(stl[s], t2) - at(rtl[s], t2)))
        rows.append((ok, gap, mid, g, rec, off, first, (rdead, rr, sdead, sr, g["end"]["reason"], g["end"]["round"]),
                     rl))
    return rows, dlost


def _steer(mid, rec):
    """the replayed inputs that steer a tower by hand, per "seat:tower type:input": TowerCommand on a HeliPilot (moves)
    or MonkeyAce (path presses), SetAimPoint (Dartling pointer, Mortar target); the tower of an input is its
    placement ordinal's PlaceTower."""
    from bloonsim.trace.dataset import load_inputs
    from bloonsim.match.actions import PlaceTower, SetAimPoint, TowerCommand
    from bloonsim.trace.inputs import ref_ordinal
    n, placed = Counter(), {0: [], 1: []}
    for ta in sorted(load_inputs(paths.records_dataset(mid), str(mid))[0], key=lambda ta: ta.tick):
        a, p = ta.action, ta.player
        if isinstance(a, PlaceTower):
            placed[p].append(a.tower)
        elif isinstance(a, (SetAimPoint, TowerCommand)):
            k = ref_ordinal(a.tower_id)
            ty = placed[p][k] if k is not None and 0 <= k < len(placed[p]) else "?"
            if isinstance(a, SetAimPoint) or ty in ("HeliPilot", "MonkeyAce"):
                n[f"{p}:{ty}:{type(a).__name__}"] += 1
    return dict(n)


def _split(x, y, tol):
    """the first record round and seat where replay ``x``'s lives lost differ from replay ``y``'s by more than
    ``tol`` (else by any; of the round's two seats the larger difference): (r, s, t0, t1, lost x, lost y, lost
    record)."""
    b = {(r, s): ls for r, s, _t0, _t1, ls, _lr in y[8]}
    for lim in (tol, 0):
        z = [(r, -abs(ls - b[(r, s)]), s, t0, t1, ls, b[(r, s)], lr) for r, s, t0, t1, ls, lr in x[8]
             if (r, s) in b and abs(ls - b[(r, s)]) > lim]
        if z:
            r, _d, s, t0, t1, ls, lb, lr = min(z)
            return r, s, t0, t1, ls, lb, lr
    return None


def _cmp(rows, brows, dl, bdl, tol):
    """``--diverge A --vs B``: per record deaths, PASS / FAIL and the first diverging round in B (before) and A
    (after), the first round where A and B differ, its hand-steered towers; pass totals by steered / not; the records
    that got worse with the round where A and B split."""
    B = {x[2]: x for x in brows}
    f = lambda x: f"r{x[0]} s{x[1]} {x[4]}/{x[5]}" if x else "-"
    d = lambda x: f"{x[7][2]} r{x[7][3]}" if x[7][2] is not None else f"none ({x[7][4]} r{x[7][5]})"
    h = lambda z: f"r{z[0]} s{z[1]} {z[4]}/{z[5]}/{z[6]}" if z else "-"
    print("| record | map | recording dead | before: replay dead | before | before first (round seat lost sim/rec) "
          "| after: replay dead | after | after first | replays split (round seat lost after/before/rec) "
          "| hand-steered (seat:tower inputs) |\n|" + "---|" * 11)
    tot, worse = Counter(), []
    for x in rows:
        y, st = B.get(x[2]), _steer(x[2], x[4])
        rd = f"{x[7][0]} r{x[7][1]}" if x[7][0] is not None else "none"
        print(f"| {x[2]} | {x[4].get('map')} | {rd} | {d(y) if y else '-'} | {('PASS' if y[0] else 'FAIL') if y else '-'}"
              f" | {f(y[6]) if y else '-'} | {d(x)} | {'PASS' if x[0] else 'FAIL'} | {f(x[6])} | "
              f"{h(_split(x, y, tol)) if y else '-'} | {' '.join(f'{k} {v}' for k, v in sorted(st.items())) or 'no'} |")
        tot[(bool(st), x[0])] += 1
        tot[(bool(st), "b", bool(y and y[0]))] += 1
        a, b = x[6], y[6] if y else None
        near = lambda z: z[7][2] == z[7][0] and z[7][0] is not None and abs(z[7][3] - z[7][1])  # death rounds off
        moved = not x[0] and x[7][2:4] != y[7][2:4] and not (near(x) is not False and near(y) is not False and
                                                              near(x) < near(y)) if y else False
        if y and ((y[0] and not x[0]) or moved or (a and (not b or a[0] < b[0] or (
                a[0] == b[0] and a[1] == b[1] and abs(a[4] - a[5]) > abs(b[4] - b[5]) + tol)))):
            worse.append(x)
    print(f"\npass after {sum(x[0] for x in rows)} of {len(rows)}, before {sum(y[0] for y in brows)} of {len(brows)}; "
          f"mean |lives lost sim - record| per seat and round after {statistics.mean(dl):.2f} over {len(dl)}, before "
          f"{statistics.mean(bdl):.2f} over {len(bdl)}")
    for s, name in ((False, "no hand-steered tower"), (True, "a hand-steered tower")):
        n = tot[(s, True)] + tot[(s, False)]
        print(f"records with {name}: after {tot[(s, True)]} of {n} pass, before {tot[(s, 'b', True)]} of {n}")
    print("worse (passed before and fails now, or fails with a replay death that changed and is not closer to the "
          f"record's, or the first diverging round earlier, or the same round and seat with a lives-lost difference "
          f"larger by more than {tol}):", " ".join(x[2] for x in worse) or "none")
    for x in worse:  # the round where the two replays split, on the after replay
        z = _split(x, B[x[2]], tol)
        lost = lambda q, s: {(r, ss): (ls, lr) for r, ss, _a, _b, ls, lr in q[8]}.get((z[0], s), ("-", "-"))
        print(f"\n== worse {x[2]} {x[4].get('map')}: replays split at " + (
            f"round {z[0]} seat {z[1]} ticks {z[2]}..{z[3]}: lives lost after {z[4]}, before {z[5]}, record {z[6]}; "
            f"seat {1 - z[1]} in the round after {lost(x, 1 - z[1])[0]}, before {lost(B[x[2]], 1 - z[1])[0]}, record "
            f"{lost(x, 1 - z[1])[1]}" if z else "no round (same lives lost every round)"))
        if z:
            _detail(x[3], x[4], x[5], z[1], z[2], z[3])
        z0 = _split(x, B[x[2]], 0)
        if z0 and z0[:2] != (z or ())[:2]:
            print(f"   first round with any difference: round {z0[0]} seat {z0[1]} ticks {z0[2]}..{z0[3]}: lives lost "
                  f"after {z0[4]}, before {z0[5]}, record {z0[6]}")
            _detail(x[3], x[4], x[5], z0[1], z0[2], z0[3])
    return [x[2] for x in worse]


def diverge(spec, only=None, ntop=10, tol=5, vs=None):
    """``--run`` files (base games, ``--ids ladder``): per record who died in which round in the record and in the
    replay (pass: the same player dead within ``V.DEATH_ROUNDS`` rounds, or nobody dead in both); for every failing
    record and the ``ntop`` passing ones with the largest |sim - record lives| at a record round start (with ``vs``,
    the before run: the failing and the worse records), the first record round where a seat's lives lost in the round
    differ by more than ``tol``: its tick window, the record's lives lost and leak reports against the sim's leaks by
    type, the seat's record board at the round start (type p1/p2) and its inputs in the round, the opponent's sends in
    it (record ``sends``: set, camo, regen), the powers of both seats in it, and both seats' engine refusals (tick,
    reason:kind) and drops up to the round's end."""
    rows, dlost = _div_rows(_load(spec), tol)
    if vs:
        brows, bdl = _div_rows(_load(vs), tol)
        worse = _cmp(rows, brows, dlost, bdl, tol)
        pick = [x for x in rows if not x[0] or x[2] in worse]
    else:
        for ok, gap, mid, g, rec, off, first, (rdead, rr, sdead, sr, why, er), _rl in rows if only is None else ():
            print(f"{mid} {rec.get('map')} | record dead {rdead} r{rr} | replay dead {sdead} r{sr} (end {why} r{er}) | "
                  f"{'PASS' if ok else 'FAIL'} | max lives gap at a round start {gap}")
        pick = [x for x in rows if not x[0]] + sorted((x for x in rows if x[0]), key=lambda x: -x[1])[:ntop]
        print(f"pass {sum(x[0] for x in rows)} of {len(rows)}; mean |lives lost sim - record| per seat and round "
              f"{statistics.mean(dlost) if dlost else 0:.2f} over {len(dlost)}")
    if only is None:
        print("detailed:", " ".join(f"{x[2]}{'' if x[0] else '(fail)'}" for x in pick))
    for ok, gap, mid, g, rec, off, first, _d, _rl in pick:
        if only is not None and mid not in only:
            continue
        print(f"\n== {mid} {rec.get('map')} {'PASS' if ok else 'FAIL'} gap {gap}")
        if first is None:
            print(f"   no round with |lives lost sim - record| > {tol}")
            continue
        r, s, t0, t1, ls, lr, g1, g2 = first
        print(f"   first: round {r} seat {s} ticks {t0}..{t1} lives lost sim {ls} record {lr}; lives gap sim - record at "
              f"t1 {g1:+d}, two rounds later {g2:+d}")
        _detail(g, rec, off, s, t0, t1)


def _detail(g, rec, off, s, t0, t1):
    """seat ``s``'s record leak reports and sim leaks in ticks t0..t1, its record board at t0 and inputs in the window,
    the opponent's sends, both seats' powers, refusals and drops."""
    o = 1 - s
    lk = [x for x in (rec.get("leak_reports") or {}).get(str(s)) or () if t0 <= int(x[0]) - off <= t1]
    print(f"   record leak reports (tick, leaks, rbe): {[(int(x[0]) - off, x[1], x[2]) for x in lk][:12]} sum "
          f"leaks {sum(x[1] for x in lk)} rbe {sum(x[2] for x in lk)}"
          + ("" if "leak_reports" in rec else " (record has no leak_reports)"))
    sl = Counter()
    for t, typ, rbe, sent in g["x_leaks"][s]:
        if t0 <= t <= t1:
            sl[(typ, "sent" if sent else "round")] += 1
    print(f"   sim leaks (type, origin): count {dict(sl)}")
    board, ins = {}, []
    for a in sorted(rec.get("actions") or (), key=lambda a: int(a["tick"])):
        t = int(a["tick"]) - off
        if int(a.get("p", -1)) != s or t > t1:
            continue
        k, typ = a.get("tower"), a.get("type")
        if t >= t0 and typ not in ("SendBloons", "CollectIds", "CollectAt", "HoverCollect", "SetCursor"):
            ins.append((t, typ, a.get("tower_type") or (board.get(int(k), ["?"])[0] if k is not None else None),
                        a.get("path"), a.get("power")))
        if t >= t0:
            continue
        if typ == "PlaceTower":
            board[int(k)] = [a.get("tower_type"), 0, 0]
        elif typ == "UpgradeTower" and k is not None and int(k) in board and a.get("path") in (0, 1):
            board[int(k)][1 + int(a["path"])] += 1
        elif typ == "SellTower" and k is not None:
            board.pop(int(k), None)
    print(f"   record board at the round start: {sorted(f'{v[0]} {v[1]}/{v[2]}' for v in board.values())}")
    print(f"   record inputs of the seat in the round (tick, type, tower, path, power): {ins[:14]}")
    snd = Counter((x.get("bloonset"), bool(x.get("camo")), bool(x.get("regen"))) for x in rec.get("sends") or ()
                  if int(x.get("p", -1)) == o and t0 - 300 <= int(x["tick"]) - off <= t1)
    print(f"   opponent sends t0-300..t1 (set, camo, regen): {dict(snd)}")
    print(f"   powers in the round (tick, caster, power): "
          f"{[(int(a['tick']) - off, a.get('p'), a.get('power')) for a in rec.get('actions') or () if a.get('type') == 'ActivatePower' and t0 - 300 <= int(a['tick']) - off <= t1]}")
    for q in (s, o):
        st = (g.get("pro") or [None, None])[q] or {}
        ref = [tuple(x) for x in st.get("x_refusals") or () if int(x[0]) <= t1]
        print(f"   seat {q}{' (defender)' if q == s else ''} refusals to t1: {ref[:10]} | all refused "
              f"{st.get('refused_by_kind')} dropped {st.get('dropped_by')} misses {(st.get('x_misses') or [])[:3]}")


def _step(tl, t):
    v = None
    for tt, n in tl:
        if tt <= t:
            v = n
        else:
            break
    return v


def first(mid, slot, rnd, win=120):
    """Seat ``slot`` of ``mid``'s base game: the record's lives samples against the sim's lives (LIVES_LOST /
    LIVES_GAINED events) per tick; the first tick they part (from the game start, and from round ``rnd``'s start),
    the lives steps of both and the sim's leaks around it, then the seat's towers there (sim, with their placement
    ordinal) beside the record's board and its other inputs."""
    from bloonsim.players.pro import record_round_starts
    rec = P.load_records(str(paths.records_dataset(mid)))[mid]
    off = int(rec.get("tick_offset") or 0)
    rst = record_round_starts(dict(rec))
    end = rst.get(int(rnd) + 1, 1 << 40)
    game = V.RecordGame(rec, "base")
    r = game.r
    lives0 = int(r.state.players[slot].lives)
    rtl = [(int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(slot)) or () if n is not None]
    stl, leaks, rej, built, i, cur = [(0, lives0)], [], [], [], 0, lives0
    while r.tick <= end + 60 and game.advance(60):
        evs = r.state.events.events
        for e in evs[i:]:
            k = str(getattr(e.kind, "value", e.kind))
            if e.player != slot:
                continue
            if k in ("lives_lost", "lives_gained"):
                cur += (-1 if k == "lives_lost" else 1) * int(e.data.get("amount") or 0)
                stl.append((int(e.tick), cur))
            elif k == "bloon_leaked":
                leaks.append((int(e.tick), e.data.get("type"), "sent" if e.data.get("sent") else "round",
                              e.data.get("rbe"), {kk: vv for kk, vv in e.data.items()
                                                  if kk not in ("type", "sent", "rbe")}))
            elif k == "action_rejected":
                rej.append((int(e.tick), dict(e.data)))
            elif k in ("tower_placed", "tower_upgraded", "tower_sold", "power_activated", "power_used"):
                built.append((int(e.tick), k, {kk: vv for kk, vv in e.data.items() if kk in (
                    "tower_id", "type", "path", "tier", "power", "tower")}))
        i = len(evs)
    ticks = sorted({t for t, _ in rtl} | {t for t, _ in stl})

    def part(t0):
        """The first tick at or after t0 where the sim's lives are none of the record's within ``J`` ticks and the
        record's none of the sim's (a leak stamped up to J ticks apart in both is not a part)."""
        J = 12

        def near(tl, t):
            return {_step(tl, t - J)} | {n for tt, n in tl if t - J <= tt <= t + J}
        for t in ticks:
            if t < t0 or t > end:
                continue
            a, b = _step(stl, t), _step(rtl, t)
            if a is not None and b is not None and a not in near(rtl, t) and b not in near(stl, t):
                return t
        return None

    def rnd_of(t):
        return max((k for k, v in rst.items() if v <= t), default=0)
    print(f"{mid}/{slot} map {rec.get('map')} offset {off} record round starts (engine) "
          f"{ {k: v for k, v in sorted(rst.items()) if k <= rnd + 1} }")
    print("rejected (engine) this seat:", rej[:6])
    T = None
    for label, t0 in (("from the start", 0), (f"from round {rnd}", rst.get(int(rnd), 0))):
        t = part(t0)
        print(f"== first part {label}: tick {t} (round {rnd_of(t) if t is not None else None})")
        if t is None:
            continue
        T = t  # the board is shown at the round's part
        rs = [(tt, n) for tt, n in rtl if t - 300 <= tt <= t + 300]
        ss = [(tt, n) for tt, n in stl if t - 300 <= tt <= t + 300]
        print("   record steps", rs)
        print("   sim steps   ", ss)
        print(f"   at +{win}: sim {_step(stl, t + win)} record {_step(rtl, t + win)}; next round start "
              f"{rst.get(rnd_of(t) + 1)}")
        print("   sim leaks t-60..t+60:", [x for x in leaks if t - 60 <= x[0] <= t + 60])
    if T is None:
        return
    # the board at T
    game = V.RecordGame(rec, "base")
    r = game.r
    while r.tick < T and game.advance(min(60, T - r.tick)):
        pass
    pl = game.players[slot]
    inv = {v: k for k, v in pl._placed.items() if v is not None}
    print(f"-- sim towers at tick {r.tick} (lives {r.state.players[slot].lives}):")
    for tw in sorted(r.state.sides[slot].towers.values(), key=lambda x: x.id):
        if tw.kind != "tower":
            continue
        print(f"   ord {inv.get(tw.id)} id {tw.id} {tw.type_name} {tw.p1}/{tw.p2} ({tw.x:.0f},{tw.y:.0f}) "
              f"{tw.targeting}")
    board, other = {}, []
    for a in sorted(rec.get("actions") or (), key=lambda a: int(a["tick"])):
        t = int(a["tick"]) - off
        if int(a.get("p", -1)) != slot or t > T:
            continue
        k, typ = a.get("tower"), a.get("type")
        if typ == "PlaceTower":
            board[int(k)] = [a.get("tower_type"), 0, 0, a.get("x"), a.get("y"), None]
        elif typ == "UpgradeTower" and k is not None and int(k) in board and a.get("path") in (0, 1):
            board[int(k)][1 + int(a["path"])] += 1
        elif typ == "SellTower" and k is not None:
            board.pop(int(k), None)
        elif typ == "SetTargeting" and k is not None and int(k) in board:
            board[int(k)][5] = {kk: vv for kk, vv in a.items() if kk not in ("tick", "p", "tower", "type")}
        if typ not in ("SendBloons", "CollectIds", "CollectAt", "HoverCollect", "SetCursor") and t >= T - 1500:
            other.append((t, {kk: vv for kk, vv in a.items() if kk in ("type", "tower", "tower_type", "path", "power",
                                                                         "targeting", "ability")}))
    print("-- record board at that tick (ordinal: type p1 p2 x y last SetTargeting):")
    for k, v in sorted(board.items()):
        print(f"   ord {k} {v}")
    print("-- record's tower / power inputs of this seat T-1500..T:", other[-12:])
    print("-- sim's tower / power events of this seat T-1500..T:", [x for x in built if T - 1500 <= x[0] <= T][-12:])
    st = pl.stats()
    print("-- replayed seat: dropped", st.get("dropped_by"), "refused", st.get("refused_by_kind"), "misses",
          [m for m in pl.core_misses if m[0] <= T])


def rush(mid, slot, t0, t1, towers=False):
    """Defender ``slot`` of ``mid``'s base game, engine ticks t0..t1: the sender's recorded SendBloons inputs and
    the record's ``sends`` rows, the sim's send events, every sent bloon that appears on the defender's field at the
    track start (distance < 5: first tick, type, speed seen), its leak tick or the tick it was gone (popped), and the
    record's lives steps; per send group the spawn ticks, spacing and count."""
    from collections import defaultdict
    rec = P.load_records(str(paths.records_dataset(mid)))[mid]
    off = int(rec.get("tick_offset") or 0)
    snd = 1 - int(slot)
    print("record SendBloons of the sender:")
    for a in rec.get("actions") or ():
        t = int(a["tick"]) - off
        if a.get("type") == "SendBloons" and int(a.get("p", -1)) == snd and t0 - 400 <= t <= t1:
            print("  ", t, {k: v for k, v in a.items() if k not in ("income_before", "dt", "category", "p")})
    for k in ("sends",):
        rows = rec.get(k)
        if isinstance(rows, dict):
            rows = rows.get(str(snd)) or rows.get(str(slot))
        print(f"record {k} rows in the window:", [x for x in rows or () if isinstance(x, (list, tuple)) and x
                                                and t0 - 400 <= int(x[0]) - off <= t1][:30] if rows else None)
    game = V.RecordGame(rec, "base")
    r = game.r
    while r.tick < t0 - 400 and game.advance(min(60, t0 - 400 - r.tick)):
        pass
    seen, gone, leak, i = {}, {}, {}, len(r.state.events.events)
    every, slives, wtrail, lastd = {}, [], defaultdict(list), {}
    from bloonsim.engine.paths import route_length_lut, side_routes
    from bloonsim.unknowns import UnknownsConfig
    u, sd0 = UnknownsConfig(), r.state.sides[slot]
    lut = route_length_lut(side_routes(game.gd, sd0.map_name, sd0.map_side, u.link_flag_underground_bit,
                                       underground_span=u.underground_span))
    sends = []
    order = game.gd.bloon_order
    from bloonsim.engine.tasks.powers_sabotage import functionally_enabled
    off_ticks = []
    # per defender tower in [t0, t1]: shots (weapon shot-count steps), projectiles (new projectile tasks it owns),
    # pops (stats pops_by_tower), and per bloon: ticks within a weapon's range, shots fired with it as the target,
    # and (``towers``) ticks a weapon had it as its target
    from bloonsim.engine import weapons as W
    from bloonsim.engine.towers import spec as tower_spec
    tw_shots, tw_proj, tw_pops0, in_rng, aimed = Counter(), Counter(), {}, defaultdict(Counter), defaultdict(Counter)
    prev_shots, seen_proj, aimed_type, shot_ticks = {}, set(), defaultdict(Counter), defaultdict(list)
    shot_log, rng_ticks, dist_at, proj_log, proj_path = [], defaultdict(set), {}, {}, defaultdict(list)
    aim_ticks = defaultdict(Counter)
    while r.tick <= t1 and game.advance(1):
        sd = r.state.sides[slot]
        if r.tick >= t0:
            pops = (sd.stats or {}).get("pops_by_tower", {})
            bb = sd.bloons
            for tw in sd.towers.values():
                if tw.kind != "tower":
                    continue
                tw_pops0.setdefault(tw.id, pops.get(tw.id, 0))
                rt = tower_spec(game.gd, tw, None)
                for w in tw.weapons:
                    if w is None:
                        continue
                    key = (tw.id, w.slot)
                    n, p0 = int(w.shots_this_round), prev_shots.get(key)
                    fired = 0 if p0 is None else (n - p0 if n >= p0 else n)
                    prev_shots[key] = n
                    if towers and w.target is not None:
                        aim_ticks[int(w.target)][key] += 1
                    if fired:
                        tw_shots[key] += fired
                        shot_ticks[key].append(int(r.tick))
                        if w.target is not None:
                            aimed[int(w.target)][key] += fired
                            jr = bb.row_of(int(w.target))
                            if jr is not None and jr >= 0:
                                shot_log.append((int(r.tick), key, int(w.target), order[int(bb.type_idx[jr])],
                                                 round(float(bb.distance[jr]), 1), int(bb.route[jr])))
                            aimed_type[key][order[int(bb.type_idx[jr])] if jr is not None and jr >= 0 else "?"] += fired
                        else:
                            aimed_type[key]["none"] += fired
                    ws = rt.weapons[w.slot] if w.slot < len(rt.weapons) else None
                    if ws is None:
                        continue
                    rng = float(W.weapon_range(tw, ws))
                    for j in range(bb.n):
                        if bb.alive[j] and (float(bb.x[j]) - tw.x) ** 2 + (float(bb.y[j]) - tw.y) ** 2 <= rng * rng:
                            in_rng[int(bb.id[j])][key] += 1
                            rng_ticks[int(bb.id[j])].add((int(r.tick), key))
                            dist_at[(int(bb.id[j]), int(r.tick))] = (round(float(bb.distance[j]), 1), int(bb.route[j]))
            for tk in list(sd.tasks.values()) + list(sd.pending_tasks):
                if getattr(tk, "kind", None) == "projectile" and tk.id not in seen_proj:
                    seen_proj.add(tk.id)
                    tw_proj[int(tk.owner_tower)] += 1
                if getattr(tk, "kind", None) == "projectile":  # per projectile: first / last tick, slot, path
                    pl_ = proj_log.setdefault(tk.id, [int(r.tick), tk.task_ref[1] if len(tk.task_ref) > 1 else None,
                                                     tk.target_bloon, round(tk.x, 1), round(tk.y, 1), None, None, None])
                    pl_[5:8] = [int(r.tick), (round(tk.x, 1), round(tk.y, 1)), tk.pierce_left]
                    jr = bb.row_of(int(tk.target_bloon)) if tk.target_bloon is not None else None
                    proj_path[tk.id].append((int(r.tick), round(tk.x, 1), round(tk.y, 1), tk.pierce_left,
                                             (round(float(bb.x[jr]), 1), round(float(bb.y[jr]), 1))
                                             if jr is not None and jr >= 0 else None))
        if any(tw.kind == "tower" and not functionally_enabled(tw) for tw in sd.towers.values()):
            off_ticks.append(int(r.tick))
        for tw in sd.towers.values():  # a tower's weapons (slot, phase, timer) its first 30 ticks
            if tw.kind == "tower" and 0 <= r.tick - tw.placed_tick <= 30:
                wtrail[(tw.id, tw.type_name, tw.placed_tick)].append(
                    (int(r.tick), [(w.slot, int(w.phase), round(float(w.timer), 3)) for w in tw.weapons if w][:2]))
        b = sd.bloons
        alive = set()
        for j in range(b.n):
            if not b.alive[j]:
                continue
            bid = int(b.id[j])
            alive.add(bid)
            if bid not in seen and bool(b.sent[j]):
                seen[bid] = (int(r.tick), order[int(b.type_idx[j])], round(float(b.distance[j]), 1))
            if bid not in every:
                every[bid] = (int(r.tick), order[int(b.type_idx[j])], round(float(b.distance[j]), 1),
                              "sent" if b.sent[j] else "round")
            lastd[bid] = (int(r.tick), round(float(b.distance[j]), 3), int(b.route[j]), bool(b.popped[j]))
        for bid in list(every):
            if bid not in alive and bid not in gone:
                gone[bid] = int(r.tick)
        evs = r.state.events.events
        for e in evs[i:]:
            k = str(getattr(e.kind, "value", e.kind))
            if k in ("lives_lost", "lives_gained") and e.player == slot:
                slives.append((int(e.tick), (1 if k == "lives_gained" else -1) * int(e.data.get("amount") or 0),
                               {kk: vv for kk, vv in e.data.items() if kk != "amount"}))
            if k == "bloon_leaked" and e.player == slot:
                leak[int(e.data.get("id"))] = (int(e.tick), e.data.get("type"), e.data.get("rbe"))
            elif k == "round_started":
                sends.append((int(e.tick), k, e.player, dict(e.data)))
            elif k in ("send_queued", "send_started", "send_purchased"):
                sends.append((int(e.tick), k, e.player, {kk: vv for kk, vv in e.data.items()
                                                       if not isinstance(vv, (list, dict))}))
        i = len(evs)
    for p in (0, 1):
        q = [(t, d.get("posted_tick"), d.get("bloonset")) for t, k, pp, d in sends if k == "send_queued" and pp == p]
        st = [t for t, k, pp, _d in sends if k == "send_started" and pp == p]
        print(f"sim send_queued on player {p} (queued, posted, set; transit = queued - posted):",
              [(t, pt, s, t - int(pt)) for t, pt, s in q if pt is not None][:30])
        print(f"sim send_started on player {p}:", st[:40], "gaps", [b - a for a, b in zip(st, st[1:])][:40])
    print("sim round_started (tick, player, data):", [(t, pp, d) for t, k, pp, d in sends if k == "round_started"])
    print("record powers of both seats in the window:",
          [(int(a["tick"]) - off, a.get("p"), a.get("power"), a.get("x"), a.get("y")) for a in rec.get("actions") or ()
           if a.get("type") == "ActivatePower" and t0 - 1200 <= int(a["tick"]) - off <= t1])
    print("defender towers not functionally enabled (stun / knock-out): ticks",
          (off_ticks[0], off_ticks[-1], len(off_ticks)) if off_ticks else None)
    roots = {bid: v for bid, v in seen.items() if v[2] < 5}
    grp = defaultdict(list)
    for bid, (t, typ, _d) in sorted(roots.items(), key=lambda kv: kv[1][0]):
        grp[typ].append((t, bid))
    print("sim sent bloons entering the defender's track (distance < 5 when first seen), by type:")
    for typ, xs in grp.items():
        ts = [t for t, _ in xs]
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        lk = [leak[bid][0] - t for t, bid in xs if bid in leak]
        print(f"   {typ}: n {len(ts)} first {ts[0]} last {ts[-1]} gaps {gaps[:40]}")
        print(f"      leaked whole {len(lk)} (spawn->leak ticks {sorted(lk)[:3]}..{sorted(lk)[-3:] if lk else ''}); "
              f"gone (popped) {sum(1 for _t, bid in xs if bid in gone and bid not in leak)}")
    kids = {bid: v for bid, v in seen.items() if v[2] >= 5}
    lk = defaultdict(int)
    for bid, (t, typ, rbe) in leak.items():
        lk[(typ, "root" if bid in roots else "child" if bid in kids else "other")] += 1
    print("sim leaks in the window by type / origin:", dict(lk), "lives", sum(v[2] or 0 for v in leak.values()))
    rtl = [(int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(slot)) or () if n is not None]
    rs = [(t, n) for t, n in rtl if t0 - 400 <= t <= t1]
    print("record lives steps:", rs, "lost", (rs[0][1] - rs[-1][1]) if rs else 0)
    print("sim lives changes (tick, amount, data):", slives)
    from bloonsim.players.pro import record_round_starts
    print("record round starts (engine, match):", {k: v for k, v in sorted(record_round_starts(dict(rec)).items())
                                                   if k <= 8}, "per seat round_state ticks (r, tick):",
          {s: [(x["r"], x["tick"]) for x in V.recorded_rounds(rec, s)][:8] for s in (0, 1)},
          "sim map side of the defender:", sd0.map_side)
    for k, v in wtrail.items():
        print(f"sim tower {k} (id, type, placed tick) weapons (slot, phase 0 windup / 1 cooldown / 2 idle, timer):",
              [x for j, x in enumerate(v) if j == 0 or x[1] != v[j - 1][1] or j < 3])
    print("every bloon entering the defender's track (distance < 5 when first seen): tick type origin -> leaked "
          "(tick, rbe) / gone tick:")
    for bid, (t, typ, d, o) in sorted(every.items(), key=lambda kv: kv[1][0]):
        if d < 5:
            ld = lastd.get(bid)
            print(f"   {t} {typ} {o} id {bid} -> " + (f"leaked {leak[bid][0]} rbe {leak[bid][2]}" if bid in leak
                                                      else f"gone {gone.get(bid)}") +
                  (f" | last alive tick {ld[0]} distance {ld[1]} route {ld[2]} length {float(lut[ld[2]]):.3f} popped "
                   f"flag {ld[3]}" if ld else ""))
    print("sim leaks of bloons first seen past the track start:",
          [(v[0], v[1], v[2], every.get(bid, (None,) * 4)[3]) for bid, v in sorted(leak.items(), key=lambda kv: kv[1][0])
           if bid not in every or every[bid][2] >= 5])
    sd = r.state.sides[slot]
    pops = (sd.stats or {}).get("pops_by_tower", {})
    print(f"defender towers t{t0}..t{t1} (id type p1/p2 x,y targeting | shots per weapon slot, projectiles, pops):")
    for tw in sorted(sd.towers.values(), key=lambda x: x.id):
        if tw.kind != "tower":
            continue
        sh = {k[1]: v for k, v in tw_shots.items() if k[0] == tw.id}
        print(f"   {tw.id} {tw.type_name} {tw.p1}/{tw.p2} ({tw.x:.1f},{tw.y:.1f}) {tw.targeting} | shots {sh} "
              f"projectiles {tw_proj.get(tw.id, 0)} pops {pops.get(tw.id, 0) - tw_pops0.get(tw.id, 0)} | shot targets "
              f"{ {k[1]: dict(v) for k, v in aimed_type.items() if k[0] == tw.id} } | shot ticks "
              f"{ {k[1]: v for k, v in shot_ticks.items() if k[0] == tw.id} }")
    print("projectiles (id: first tick, weapon slot, target, x0, y0, last tick, last x,y, pierce left):")
    for pid, v in sorted(proj_log.items()):
        print(f"   {pid}: {v}")
        if v[2] is not None and v[2] in leak:  # aimed at a bloon that leaked: its path (tick, x, y, pierce, target xy)
            print(f"      path {proj_path[pid]}")
    print("leaked bloons in the window: id type leak tick | ticks inside each weapon's range {(tower, slot): n} | "
          "shots fired with it as the target {(tower, slot): n}" + (" | ticks each weapon had it as its target "
                                                                    "{(tower, slot): n}:" if towers else ":"))
    for bid, v in sorted(leak.items(), key=lambda kv: kv[1][0]):
        if v[0] >= t0:
            print(f"   {bid} {v[1]} t{v[0]} | in range {dict(in_rng.get(bid, {}))} | aimed {dict(aimed.get(bid, {}))}"
                  + (f" | aim ticks {dict(aim_ticks.get(bid, {}))}" if towers else ""))
            ts = rng_ticks.get(bid, set())
            for t, key, tid, typ, d, rt in shot_log:
                if tid == bid:
                    print(f"      t{t} {key} shot AT this bloon: distance {d} route {rt}")
                elif (t, key) in ts:  # a shot of a weapon whose range held this bloon at that tick
                    print(f"      t{t} {key} shot at {tid} {typ} distance {d} route {rt}; this bloon distance, route "
                          f"{dist_at.get((bid, t))}")


def window(mid, slot, t0, t1):
    """Defender ``slot`` of ``mid``'s base game, ticks t0..t1, in a few lines: lives lost (record, sim), the ticks
    its towers are not functionally enabled, pops per tower (type, tier) and per power tower, the chains and
    FireOverTime tasks started on its field."""
    from bloonsim.engine.tasks.powers_sabotage import functionally_enabled
    rec = P.load_records(str(paths.records_dataset(mid)))[mid]
    off = int(rec.get("tick_offset") or 0)
    game = V.RecordGame(rec, "base")
    r = game.r
    while r.tick < t0 and game.advance(min(60, t0 - r.tick)):
        pass
    sd = r.state.sides[slot]
    l0, p0 = int(r.state.players[slot].lives), dict((sd.stats or {}).get("pops_by_tower", {}))
    off_t, kinds, seen, lit, first_hit = [], Counter(), set(), {}, {}
    names, slv = {}, []
    while r.tick <= t1 and game.advance(1):
        sd = r.state.sides[slot]
        if not slv or slv[-1][1] != int(r.state.players[slot].lives):
            slv.append((int(r.tick), int(r.state.players[slot].lives)))
        for tw in sd.towers.values():
            names[tw.id] = f"{tw.type_name} {tw.p1}/{tw.p2}"
            if tw.kind == "tower" and not functionally_enabled(tw) and (not off_t or off_t[-1] != r.tick):
                off_t.append(int(r.tick))
        for tk in list(sd.tasks.values()):
            k = getattr(tk, "kind", None)
            if k in ("chain", "fireovertime") and tk.id not in seen:
                seen.add(tk.id)
                kinds[k] += 1
            if k == "chain":  # bloons struck per chain (its largest lit list), owner tower
                lit[tk.id] = (int(tk.owner_tower), max(len(tk.lit), lit.get(tk.id, (0, 0))[1]))
                if tk.id not in first_hit and tk.lit:  # the first bloon's distance; the field's leading distance
                    bb = sd.bloons
                    jr = bb.row_of(int(tk.lit[0]))
                    lead = max((float(bb.distance[j]) for j in range(bb.n) if bb.alive[j]), default=0.0)
                    first_hit[tk.id] = (int(r.tick), round(float(bb.distance[jr]), 1) if jr is not None and jr >= 0
                                        else None, round(lead, 1), round(tk.origin[0], 1), round(tk.origin[1], 1))
    sd = r.state.sides[slot]
    pops = (sd.stats or {}).get("pops_by_tower", {})
    pw = set((sd.stats or {}).get("power_towers", []))
    d = {f"{names.get(k, 'power' if k in pw else '?')} #{k}": v - p0.get(k, 0) for k, v in pops.items()
         if v - p0.get(k, 0)}
    rtl = [(int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(slot)) or () if n is not None]
    print(f"{mid}/{slot} t{t0}..t{t1}: lives lost record {(_step(rtl, t0) or 0) - (_step(rtl, t1) or 0)} sim "
          f"{l0 - int(r.state.players[slot].lives)}; towers off ticks "
          f"{(off_t[0], off_t[-1], len(off_t)) if off_t else None}; chains / fireovertime {dict(kinds)}")
    print("   pops by tower:", d)
    print("   chains (owner tower, bloons struck):", sorted(lit.values()))
    print("   chains (tick, first bloon's distance, leading distance, origin):", sorted(first_hit.values()))
    print("   record powers:", [(int(a["tick"]) - off, a.get("p"), a.get("power"), a.get("x"), a.get("y"),
                                 a.get("tick_recv")) for a in rec.get("actions") or ()
                                if a.get("type") == "ActivatePower" and t0 - 600 <= int(a["tick"]) - off <= t1])
    print("   record lives steps:", [x for x in rtl if t0 <= x[0] <= t1])
    print("   sim lives:", slv)


def ping(mid, t0, t1):
    """Per client of ``mid``'s replay file: its GT ``ping_ms`` (median, min, max over the match, and the values
    whose stamp lies in [t0, t1]) and its relay - game offset there in ticks."""
    from bloonsim.replay import format as F
    from bloonsim.replay.parser import load_replay
    rep = load_replay(paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay",
                      with_actions=False)
    for c in (0, 1):
        gts = [m for m in rep.messages if m.kind == "net_tick" and m.net_tick is not None and m.client == c]
        ps = [int(m.net_tick.ping_ms) for m in gts if m.net_tick.ping_ms is not None]
        win = [(int(m.tick), m.net_tick.ping_ms, round((m.time - float(m.net_tick.game_time)) / F.DT, 1))
               for m in gts if t0 <= int(m.tick) <= t1]
        print(f"{mid} client {c}: GTs {len(gts)} ping_ms median {statistics.median(ps) if ps else None} min "
              f"{min(ps, default=None)} max {max(ps, default=None)}; in t{t0}..t{t1} (stamp, ping, offset ticks): "
              f"{win[:12]}")


def _pings(mid, c, off):
    """client ``c``'s GT (record tick - ``off``, ping_ms) from ``mid``'s replay file, in stamp order."""
    from bloonsim.replay.parser import load_replay
    rep = load_replay(paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay",
                      with_actions=False)
    return [(int(m.tick) - off, float(m.net_tick.ping_ms)) for m in rep.messages
            if m.kind == "net_tick" and m.net_tick is not None and m.client == c and m.net_tick.ping_ms is not None]


def resid(spec, rtt=7, iso=25, win=45):
    """``--run`` files made with transit ``tick_recv + rtt``: per isolated sim leak of a sent bloon (no other sim
    leak of that field within ``iso`` ticks) the nearest isolated record lives step (drop > 0, no other within
    ``iso``) within ``win`` ticks: residual = record tick - sim tick, beside the defender's GT ping (ticks) at the
    leak. Then for arrival = tick_recv + a + k * ping the shifted residuals ``resid - (a + k * ping - rtt)``: median,
    quartiles, MAD per (a, k); and the per-record median residual + rtt regressed on the record's median ping."""
    from bisect import bisect_right
    from bloonsim.replay import format as F
    A = _load(spec)
    rows, per = [], {}
    for mid in sorted(A):
        g = A[mid]
        if g.get("crash") or "x_leaks" not in g:
            continue
        rec = P.load_records(str(paths.records_dataset(mid)))[mid]
        off = int(rec.get("tick_offset") or 0)
        for s in (0, 1):
            pg = _pings(mid, s, off)
            pk = [t for t, _ in pg]
            lk = sorted(int(t) for t, _typ, _rbe, sent in g["x_leaks"][s] if sent)
            allk = sorted(int(x[0]) for x in g["x_leaks"][s])
            rtl = sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(s)) or () if n is not None)
            steps = [rtl[i][0] for i in range(1, len(rtl)) if rtl[i][1] < rtl[i - 1][1]]
            for t in lk:
                j = bisect_right(allk, t)
                if sum(1 for u in allk[max(0, j - 5):j + 5] if abs(u - t) <= iso) > 1:
                    continue
                near = [u for u in steps if abs(u - t) <= win]
                if len(near) != 1 or sum(1 for u in steps if abs(u - near[0]) <= iso) > 1:
                    continue
                i = bisect_right(pk, t) - 1
                p = pg[max(i, 0)][1] / 1000.0 / F.DT if pg else 0.0
                rows.append((near[0] - t, p))
                per.setdefault(mid + f"/{s}", []).append((near[0] - t, p))
    print(f"samples {len(rows)} from {len(per)} seats (run transit tick_recv + {rtt})")

    def stats(v):
        v = sorted(v)
        q = statistics.quantiles(v, n=4)
        med = statistics.median(v)
        return med, q[0], q[2], statistics.median(abs(x - med) for x in v)
    print("a k | median q1 q3 MAD of the residual")
    best = None
    for k in (0.0, 0.25, 0.5, 0.75, 1.0):
        for a in range(0, 9):
            m, q1, q3, mad = stats([r - (a + k * p - rtt) for r, p in rows])
            print(f"{a} {k} | {m:.1f} {q1:.1f} {q3:.1f} {mad:.2f}")
            key = (abs(m), mad)
            if best is None or key < best[0]:
                best = (key, a, k)
    print("best (|median|, MAD):", best)
    xs = [(statistics.median(p for _r, p in v), statistics.median(r for r, _p in v) + rtt) for v in per.values()
          if len(v) >= 3]
    if len(xs) > 2:
        mx, my = statistics.mean(x for x, _ in xs), statistics.mean(y for _, y in xs)
        sxx = sum((x - mx) ** 2 for x, _ in xs)
        k = sum((x - mx) * (y - my) for x, y in xs) / sxx if sxx else 0.0
        print(f"per-seat regression over {len(xs)} seats (>= 3 samples): offset = {my - k * mx:.2f} + {k:.3f} x ping "
              f"ticks (mean ping {mx:.1f}, mean offset {my:.1f})")


def commands(mid, slot):
    """The record's TowerCommand / SetTargeting inputs of seat ``slot`` (engine tick, payload), and per kind the count."""
    rec = P.load_records(str(paths.records_dataset(mid)))[mid]
    off = int(rec.get("tick_offset") or 0)
    n = Counter()
    for a in rec.get("actions") or ():
        if a.get("type") in ("TowerCommand", "SetTargeting", "PlaceTower") and int(a.get("p", -1)) == int(slot):
            n[(a["type"], a.get("command"))] += 1
            print("  ", int(a["tick"]) - off, {k: v for k, v in a.items()
                                                if k not in ("tick", "p", "income_before", "dt", "category")})
    print("counts:", dict(n))


def tower(name, seqs):
    """The sim's resolved weapons (``data.upgrades.resolve_tower``) of tower ``name`` per upgrade sequence ("p1/p2"
    pairs, path 1 bought first): per active slot the weapon fields and each task's parameters."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.data.upgrades import resolve_tower
    gd = load_game_data()
    for s in seqs.split(","):
        p1, p2 = (int(x) for x in s.split("/"))
        rt = resolve_tower(gd, name, (0,) * p1 + (1,) * p2)
        print(f"== {name} {p1}/{p2} camo {rt.can_target_camo} active {rt.active_slots}")
        for i, w in enumerate(rt.weapons):
            if w is None or (i < len(rt.active_slots) and not rt.active_slots[i]):
                continue
            print(f"   slot {i}", {k: v for k, v in w.params.items() if not isinstance(v, (list, dict))})
            for tk in w.walk():
                print(f"      {tk.type}", {k: v for k, v in tk.params.items() if k not in ("Tasks", "SpriteFile")})


def trace_bloons(path, nshow=60):
    """A live ``.btrace``: per field and bloon type, the track distance a bloon moves per tick between consecutive
    frames (same id, same path, no status other than Camo / Regen, not popped), split by origin (sent: a new bloon at
    distance < 5 in a tick the field's sent queue lost a bloon; round: other new bloons at distance < 5; child: first
    seen further in), beside the sim's ``base_speed * speed_multiplier * DT``; the sent entries (tick, type,
    distance) with their gaps, and the sent waves seen (type, count, interval)."""
    import statistics as S
    from collections import defaultdict
    from bloonsim.constants import BLOON_TYPE_FLAGS, DT, STATUS_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    name = {v: k for k, v in BLOON_TYPE_FLAGS.items()}
    keep = STATUS_FLAGS.get("Camo", 0) | STATUS_FLAGS.get("Regen", 0)
    from bloonsim.engine.bloons import bloon_speed
    from bloonsim.trace.setup import trace_setup
    tr = Trace.open(path)
    st = trace_setup(tr, load_game_data(), fit_map=False)
    gd = load_game_data(None, st.mode, st.ruleset) if st.mode and st.ruleset else load_game_data()
    print("setup", st.map_name, st.mode, st.ruleset, "rules speed_modifier", gd.rules.speed_modifier,
          "difficulty ramp", gd.rules.difficulty_bloon_speed_round, gd.rules.difficulty_bloon_speed_increase_per_round)
    rnd = defaultdict(set)
    prev, origin, qprev = {}, {}, {}
    sp = defaultdict(list)
    entries = defaultdict(list)
    waves = defaultdict(dict)
    every = set()
    for fr in tr.frames():
        s = fr.slot
        every.add(fr.frame.get("recorded_every"))
        q = sum(int(w["count"]) for w in fr.waves if w["queue"] == 0)
        for w in fr.waves:
            if w["queue"] == 0:
                waves[s].setdefault(w["id"], (fr.tick, name.get(w["bloon_type"], w["bloon_type"]), w["count"],
                                              round(w["raw_interval"], 4), round(w["interval"], 4),
                                              round(w["duration"], 4)))
        sent_now = qprev.get(s) is not None and q < qprev[s]
        qprev[s] = q
        cur = {}
        for b in fr.bloons:
            if b["removed"]:
                continue
            bid, typ = b["id"], name.get(b["type"], b["type"])
            cur[bid] = (fr.tick, float(b["distance"]), typ, b["path_index"], int(b["status_mask"]) & ~keep,
                        bool(b["flags"][4]))
            if (s, bid) not in origin:
                o = ("sent" if sent_now else "round") if float(b["distance"]) < 5 else "child"
                origin[(s, bid)] = o
                if o == "sent":
                    entries[s].append((fr.tick, typ, round(float(b["distance"]), 2)))
            p = prev.get(s, {}).get(bid)
            if p and fr.tick - p[0] == 1 and p[3] == b["path_index"] and not p[4] and not cur[bid][4] \
                    and not p[5] and p[2] == typ:
                sp[(typ, origin[(s, bid)])].append(float(b["distance"]) - p[1])
                rnd[(typ, origin[(s, bid)])].add(int((fr.round or {}).get("round") or 0))
        prev[s] = cur
    print("recorded_every", every)
    print("type origin | n  median  mean (track distance per tick) | data base*mult*DT | engine bloon_speed*DT "
          "(round of the samples) | ratio real/engine")
    for (typ, o), v in sorted(sp.items()):
        bd = gd.bloons.get(typ)
        raw = float(bd.base_speed) * float(bd.speed_multiplier) * DT if bd else float("nan")
        rs = sorted(rnd[(typ, o)])
        eng = float(bloon_speed(gd, typ, rs[len(rs) // 2])) * DT if bd and rs else float("nan")
        med = S.median(v)
        print(f"  {typ:8s} {o:6s} | {len(v):6d} {med:.4f} {S.mean(v):.4f} | {raw:.4f} | {eng:.4f} (r{rs[:1]}..{rs[-1:]})"
              f" | {med / eng:.4f}")
    for s in sorted(entries):
        e = entries[s]
        print(f"slot {s} sent entries: {len(e)}; first {nshow}:", e[:nshow])
        print(f"   gaps:", [b[0] - a[0] for a, b in zip(e, e[1:])][:nshow])
        print(f"   sent waves (first tick, type, count, raw_interval, interval, duration):",
              list(waves[s].values())[:20])


ap = argparse.ArgumentParser()
ap.add_argument("--trace-bloons", help="a live .btrace: real bloon speeds by type and origin, sent spacing")
ap.add_argument("--skip-power", help="POWER: the replayed seats' recorded inputs of this power are not played")
ap.add_argument("--tower", nargs=2, help="NAME P1/P2,P1/P2: the sim's resolved weapons per tier")
ap.add_argument("--rush", nargs=4, help="MID SLOT T0 T1: the sent bloons on the defender's track against the record")
ap.add_argument("--towers", action="store_true", help="with --rush: per sim-leaked bloon also the ticks each "
                "weapon had it as its target")
ap.add_argument("--window", nargs=4, help="MID SLOT T0 T1: lives lost, stun ticks, pops per tower, chains (short)")
ap.add_argument("--ping", nargs=3, help="MID T0 T1: each client's GT ping_ms over the match and in the window")
ap.add_argument("--resid", help="--run files (+) made at transit tick_recv + --rtt (default 7): the arrival fit")
ap.add_argument("--commands", nargs=2, help="MID SLOT: the record's TowerCommand / SetTargeting / PlaceTower inputs")
ap.add_argument("--top", help="--run files: the five seats with the largest round-end lives difference in rounds 1-10")
ap.add_argument("--first", nargs=3, help="MID SLOT ROUND: the first tick the seat's sim lives leave the record's")
ap.add_argument("--diverge", help="--run files (+): per record the deaths, pass count, first lives divergence")
ap.add_argument("--run")
ap.add_argument("--part")
ap.add_argument("--ids")
ap.add_argument("--table")
ap.add_argument("--vs", help="with --table / --diverge: the before run's files (+)")
ap.add_argument("--nobanks", action="store_true", help="the record-cash sync leaves the banks alone (before c466f2da)")
ap.add_argument("--out", help="FILE: the printout goes to this file")
ap.add_argument("--rtt", type=int, help="N: league.paths.PRO_SEND_RTT_TICKS for this run")
a = ap.parse_args()
if a.out:
    sys.stdout = open(a.out, "w", buffering=1)
if a.rtt is not None:
    paths.PRO_SEND_RTT_TICKS = a.rtt
if a.skip_power:
    _o_reset = P.ProReplayPlayer.reset

    def _reset(self, info):
        _o_reset(self, info)
        self._powers = frozenset(p for p in self._powers if p != a.skip_power)  # its inputs are dropped ("power")
    P.ProReplayPlayer.reset = _reset
if a.nobanks:
    P.ProReplayPlayer._set_banks = lambda self, t: None
if a.trace_bloons:
    trace_bloons(a.trace_bloons)
elif a.tower:
    tower(*a.tower)
elif a.rush:
    rush(a.rush[0], int(a.rush[1]), int(a.rush[2]), int(a.rush[3]), towers=a.towers)
elif a.window:
    window(a.window[0], int(a.window[1]), int(a.window[2]), int(a.window[3]))
elif a.ping:
    ping(a.ping[0], int(a.ping[1]), int(a.ping[2]))
elif a.resid:
    resid(a.resid, 7 if a.rtt is None else a.rtt)
elif a.commands:
    commands(a.commands[0], int(a.commands[1]))
elif a.top:
    top(a.top)
elif a.diverge:
    diverge(a.diverge, a.ids.split(",") if a.ids else None, vs=a.vs)  # --ids: the detailed records printed
elif a.first:
    first(a.first[0], int(a.first[1]), int(a.first[2]))
elif a.run:
    run(a.run, a.part, a.ids)
else:
    table(a.table, a.vs)

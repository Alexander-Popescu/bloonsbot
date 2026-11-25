"""When the game cleared a field, against the simulation: the host's round messages and both cash curves.

    clear_facts.py DUEKUCB [DUEKAPK ...] [--rounds 6] [--cash S:T0-T1 ...]
    clear_facts.py --waves R

Per record (``paths.PRO_RECORDS_DATASET``, its ``.btdbreplay``): every ``HostStartingARound`` message (tick, sending
client, round, ``host_time``: the start time it schedules, x 60 = the start tick; minus the message tick = the delay,
which names the clause: 270 host clear, 240 guest message, 120 both done with the host last, else the fail-safe),
every ``OpponentRoundComplete`` (tick, client, round), the record's round starts. Then the record replayed as
``probe_round_clock.py`` does (``validity.RecordGame`` "base", no imposed round starts): per round the simulated
round_completed tick per field and start. ``--cash S:T0-T1``: seat S's cash in [T0, T1] every 30 ticks, the record's
``series`` cash (the last sample at or before the tick) beside the simulation's cash and pops. ``--waves R``: round
R's natural waves in the arena's game data (count, first and last spawn tick).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def at(series, t):
    v = None
    for row in series:
        if int(row[0]) > t:
            break
        v = row
    return v


def probe(mid_prefix, rounds, cash):
    from bloonsim.league import paths
    from bloonsim.league.validity import RecordGame
    from bloonsim.players.pro import load_records, record_round_starts
    from bloonsim.replay import format as F
    from bloonsim.replay.parser import load_replay

    recs = load_records(str(paths.records_dir()))
    mid = next(m for m in sorted(recs) if m.startswith(mid_prefix))
    rec = recs[mid]
    off = int(rec.get("tick_offset") or 0)
    rst = record_round_starts(dict(rec))
    rep = load_replay(paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay",
                      with_actions=False)
    print(f"# {mid} {rec.get('map')} tick_offset {off}; record round starts "
          f"{ {k: v for k, v in rst.items() if k <= rounds + 1} }; record fields {sorted(rec)}", flush=True)
    names = {270: "host clear +4.5", 240: "guest msg +4.0", 120: "both, host last +2.0"}
    for m in rep.events(F.EventType.HostStartingARound, F.EventType.OpponentRoundComplete):
        if m.event is None or not m.event.ok:
            continue
        f = m.event.fields
        r = int(f.get("round", -1))
        if r > rounds + 1:
            continue
        t = int(m.tick) - off
        if m.event_type == int(F.EventType.HostStartingARound):
            st = round(float(f["host_time"]) * 60) - off
            d = st - t
            print(f"  HostStartingARound c{m.client} t{t} round {r} start {st} delay {d} "
                  f"({names.get(d, names.get(d - 1, names.get(d + 1, 'other')))}); recorded start {rst.get(r)}",
                  flush=True)
        else:
            print(f"  OpponentRoundComplete c{m.client} t{t} round {r}", flush=True)
    g = RecordGame(rec, "base")
    r = g.r
    want = []
    for c in cash:
        s, w = c.split(":")
        a, b = (int(v) for v in w.split("-"))
        want.append((int(s), a, b))
    rows = {k: [] for k in range(len(want))}
    last = max([rst.get(rounds + 1, 0)] + [b for _s, _a, b in want])
    while int(r.tick) <= last and g.advance(1, edits=False):
        t = int(r.tick)
        for k, (s, a, b) in enumerate(want):
            if a <= t <= b and (t - a) % 30 == 0:
                st = r.state
                rc = at(rec["series"][str(s)], t + off)
                rows[k].append((t, None if rc is None else round(float(rc[1])), round(float(st.players[s].cash)),
                                int(st.sides[s].stats.get("pops", 0))))
    ms = r.state
    done, starts = {}, {}
    for e in ms.events.events:
        k = str(getattr(e.kind, "value", e.kind))
        if k == "round_completed":
            done.setdefault(int(e.data["round"]), {})[int(e.side)] = int(e.tick)
        elif k == "round_started":
            starts[int(e.data["round"])] = int(e.tick)
    for k in range(1, rounds + 1):
        print(f"  sim r{k}: start {starts.get(k)} completed {done.get(k)}", flush=True)
    for k, (s, a, b) in enumerate(want):
        p0 = rows[k][0][3] if rows[k] else 0
        print(f"  seat {s} cash t{a}-{b} (tick: record / sim cash, sim pops since t{a}):", flush=True)
        print("   " + " ".join(f"{t}:{rc}/{sc},{p - p0}" for t, rc, sc, p in rows[k]), flush=True)


def waves(r):
    """Round ``r``'s natural waves in the arena's game data: bloon, count, first and last spawn tick from the round
    start (``spawning.wave_timing``: bloon k of n at start + k x duration / n)."""
    from bloonsim.engine.spawning import spawn_window, wave_timing

    from ladder_lib.search import arena

    gd = arena()[0]
    rnd = gd.rounds[r]
    print(f"round {r} waves (spawn window {spawn_window(rnd, gd.rules) * 60:.0f} ticks):", flush=True)
    for w in rnd.waves:
        s, d = wave_timing(w, gd.rules)
        n = int(w.count)
        print(f"  {n} x {w.bloon}: first {(s + d / n) * 60:.0f}, last {(s + d) * 60:.0f}", flush=True)


NOT_DEFENCE = ("BananaFarm", "MonkeyBank", "MonkeyFarmer")
HOST_DELAYS = ((262, 280), (110, 130))  # host clear +4.5 s, both done with the host last +2.0 s


def rec_clears(rep, off, rst):
    """{(slot, round): the recorded clear tick into the round}: slot 0 (host) = the first HostStartingARound of
    round r+1 with a host-clear delay (``HOST_DELAYS``); slot 1 (guest) = its OpponentRoundComplete of round r."""
    from bloonsim.replay import format as F

    out = {}
    for m in rep.events(F.EventType.HostStartingARound, F.EventType.OpponentRoundComplete):
        if m.event is None or not m.event.ok:
            continue
        f, t = m.event.fields, int(m.tick) - off
        if m.event_type == int(F.EventType.HostStartingARound) and m.client == 0:
            r = int(f["round"]) - 1
            d = round(float(f["host_time"]) * 60) - off - t
            if r in rst and any(a <= d <= b for a, b in HOST_DELAYS):
                out.setdefault((0, r), t - rst[r])
        elif m.event_type == int(F.EventType.OpponentRoundComplete) and m.client == 1:
            r = int(f["round"])
            if r in rst:
                out.setdefault((1, r), t - rst[r])
    return out


def board(rec, s, t):
    """Seat ``s``'s towers after its actions before ``t``: [type, p1, p2, x, y]."""
    b = {}
    for a in sorted(rec.get("actions") or (), key=lambda a: int(a["tick"])):
        if int(a["tick"]) >= t:
            break
        if int(a.get("p", -1)) != s or a.get("tower") is None:
            continue
        k, typ = int(a["tower"]), a.get("type")
        if typ == "PlaceTower":
            b[k] = [a.get("tower_type"), 0, 0, round(float(a["x"])), round(float(a["y"]))]
        elif typ == "UpgradeTower" and k in b and a.get("path") in (0, 1):
            b[k][1 + int(a["path"])] += 1
        elif typ == "SellTower":
            b.pop(k, None)
    return list(b.values())


def lost(tl, a, b):
    prev, n = None, 0
    for t, v in tl:
        if v is None:
            continue
        if t <= a:
            prev = v
        elif t < b:
            if prev is not None and v < prev:
                n += prev - v
            prev = v
    return n


def left_on(st, gd, s):
    """The round's own bloons (not sent, natural or children) alive on field ``s``: [type, distance, camo, regrow,
    top-level natural (the ones that hold the clear)]."""
    from bloonsim.engine.bloons import tables

    b, order = st.sides[s].bloons, tables(gd).order
    return [[order[int(b.type_idx[i])], round(float(b.distance[i])), bool(b.camo[i]), bool(b.regrow[i]),
             bool(b.natural[i])] for i in range(int(b.n)) if b.alive[i] and not b.sent[i]]


def field_rounds(rec, lo=1, hi=4, only=None):
    """Every field-round ``lo``..``hi`` of ``rec`` whose next round has a recorded start (module docstring of
    ``--all``) as dicts; ``rec`` None: the record never reports that field clear."""
    from bloonsim.league import paths
    from bloonsim.league.validity import RecordGame
    from bloonsim.players.pro import record_round_starts
    from bloonsim.replay.parser import load_replay

    mid = rec["match_id"]
    off = int(rec.get("tick_offset") or 0)
    rst = record_round_starts(dict(rec))
    rp = paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay"
    if not rp.exists():
        return []
    rc = rec_clears(load_replay(rp, with_actions=False), off, rst)
    want = [(s, r) for s in (0, 1) for r in range(lo, hi + 1)
            if r in rst and r + 1 in rst and (only is None or (mid, s, r) in only)]
    if not want:
        return []
    g = RecordGame(rec, "base")
    r = g.r
    held = {}  # (slot, round) -> what the field holds one tick before the recorded next start
    stops = sorted({rst[k + 1] - 1 for _s, k in want})
    for t in stops:
        while int(r.tick) < t and g.advance(min(30, t - int(r.tick)), edits=True):
            pass
        if int(r.tick) < t:
            break
        st = r.state
        for s, k in want:
            if rst[k + 1] - 1 == t:
                held[(s, k)] = left_on(st, g.gd, s)
    done, starts, leak = {}, {}, {0: [], 1: []}
    for e in r.state.events.events:
        k = str(getattr(e.kind, "value", e.kind))
        if k == "round_completed":
            done.setdefault((int(e.side), int(e.data["round"])), int(e.tick))
        elif k == "round_started":
            starts.setdefault(int(e.data["round"]), int(e.tick))
        elif k == "bloon_leaked":
            leak[int(e.side)].append((int(e.tick), int(e.data.get("rbe") or 0)))
    out = []
    for s, k in want:
        if k not in starts or (s, k) not in held:
            continue
        a, b = rst[k], rst[k + 1]
        # None: the simulated field had not cleared when the next round started (the record's start, imposed)
        sim = done[(s, k)] - starts[k] if (s, k) in done and done[(s, k)] < starts.get(k + 1, 1 << 40) else None
        rk = rc.get((s, k))
        sends = [x for x in rec.get("actions") or () if x.get("type") == "SendBloons" and int(x.get("p", -1)) == 1 - s
                 and a - 300 <= int(x["tick"]) - off < b]
        tl = [(int(t) - off, v) for t, v in (rec.get("lives") or {}).get(str(s)) or ()]
        out.append({"mid": mid, "map": rec.get("map"), "slot": s, "round": k, "rec": rk, "sim": sim,
                    "towers": board(rec, s, a + off + (rk if rk is not None else b - a)), "sent": len(sends),
                    "lost_rec": lost(tl, a, b), "lost_sim": sum(n for t, n in leak[s] if a <= t < b),
                    "held": held[(s, k)] if sim is None else []})
    return out


def table(files):
    import json
    import statistics as S
    from collections import defaultdict

    every = [json.loads(line) for f in files for line in Path(f).read_text().splitlines() if line.strip()]
    if any(x["round"] > 4 for x in every):
        return bands(every)
    allrows = [x for x in every if x["rec"] is not None]
    rows = [x for x in allrows if x["sim"] is not None]
    cen = [x for x in allrows if x["sim"] is None]
    print(f"recorded clear, simulated field not clear by the (imposed) next round start: {len(cen)} of {len(allrows)}; "
          "by round " + str({k: sum(x["round"] == k for x in cen) for k in range(1, 5)}) + "; with sent bloons "
          f"{sum(x['sent'] > 0 for x in cen)}: " + ", ".join(f"{x['mid']}/{x['slot']}/r{x['round']} rec {x['rec']}"
                                                            for x in cen[:40]))

    late = [x for x in allrows if x["sim"] is None or x["sim"] - x["rec"] > 30]
    types = sorted({t[0] for x in allrows for t in x["towers"]})
    share = sorted(((sum(any(t[0] == ty for t in x["towers"]) for x in late) / max(1, len(late)),
                     sum(any(t[0] == ty for t in x["towers"]) for x in allrows) / len(allrows), ty) for ty in types),
                   reverse=True)
    print(f"late (not clear or sim - rec > 30): {len(late)}; tower type on the field, share of late against share of "
          "all: " + ", ".join(f"{ty} {a:.0%}/{b:.0%}" for a, b, ty in share[:12]))

    def q(xs):
        xs = sorted(xs)
        return (f"n {len(xs)}, median {S.median(xs):+.0f}, p10 {xs[len(xs) // 10]:+.0f}, p90 {xs[(9 * len(xs)) // 10]:+.0f}, "
                f"|d|<=10: {sum(abs(x) <= 10 for x in xs)}" if xs else "n 0")

    d = lambda x: x["sim"] - x["rec"]  # noqa: E731
    print(f"## sim - rec clear ticks ({len({x['mid'] for x in rows})} records)\n\nall: {q([d(x) for x in rows])}")
    for k in sorted({x["round"] for x in rows}):
        print(f"round {k}: {q([d(x) for x in rows if x['round'] == k])}")
    for lab, f in (("sent bloons", lambda x: x["sent"] > 0), ("no sent bloons", lambda x: x["sent"] == 0)):
        print(f"{lab}: {q([d(x) for x in rows if f(x)])}")
    by = defaultdict(list)
    for x in allrows:
        de = [t for t in x["towers"] if t[0] not in NOT_DEFENCE]
        if x["sent"] == 0 and len(de) == 1:
            by[f"{de[0][0]} {de[0][1]}/{de[0][2]}"].append(x)
    print("\none defence tower, no sent bloons (not clear: the simulated field had not cleared by the next start):")
    for k, xs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        ds = sorted(d(x) for x in xs if x["sim"] is not None)
        nc = [x for x in xs if x["sim"] is None]
        print(f"  {k}: n {len(ds)}" + (f", median {S.median(ds):+.0f}, range {ds[0]:+d}..{ds[-1]:+d}" if ds else "")
              + f"; not clear {len(nc)}" + (": " + ", ".join(f"{x['mid']}/{x['slot']}/r{x['round']} rec {x['rec']}"
                                                              for x in nc) if nc else ""))


BANDS = ((5, 8), (9, 12), (13, 16), (17, 20))
BOT = {"MonkeyApprentice": "Apprentice", "Bloonchipper": "Chipper"}
MOABS = ("MOAB", "BFB", "ZOMG", "DDT")


def kind_left(held):
    """What a field still holds, by its hardest bloon: MOAB-class, ceramic, camo, lead, regrow, plain."""
    ts = {h[0] for h in held}
    if ts & set(MOABS):
        return "MOAB-class"
    if "Ceramic" in ts:
        return "ceramic"
    if any(h[2] for h in held):
        return "camo"
    if "Lead" in ts:
        return "lead"
    if any(h[3] for h in held):
        return "regrow"
    return "plain"


def bands(rows):
    """Rounds 5-20 (``--all --rounds 5-20``): the band tables, the bot-tower tables, the late cases of the first
    band whose not-cleared share passes 15 %."""
    import statistics as S
    from collections import Counter, defaultdict

    from bloonsim.league.reference import tower_value

    from ladder_lib.search import arena

    gd = arena()[0]
    band = lambda r: next((f"{a}-{b}" for a, b in BANDS if a <= r <= b), None)  # noqa: E731

    def line(xs):
        both = sorted(x["sim"] - x["rec"] for x in xs if x["rec"] is not None and x["sim"] is not None)
        rc = [x for x in xs if x["rec"] is not None]
        nc = sum(x["sim"] is None for x in rc)
        rn = [x for x in xs if x["rec"] is None]
        rev = sum(x["sim"] is not None for x in rn)
        st = (f"{len(both)} | {S.median(both):+.0f} | {both[len(both) // 10]:+d} / {both[(9 * len(both)) // 10]:+d} | "
              f"{sum(abs(v) <= 10 for v in both) / len(both):.0%} | {sum(abs(v) <= 30 for v in both) / len(both):.0%}"
              if both else "0 | - | - | - | -")
        return f"{st} | {nc} of {len(rc)} ({nc / max(1, len(rc)):.0%}) | {rev} of {len(rn)}"

    head = ("| band | sent | n both | median sim-rec | p10 / p90 | within 10 | within 30 | sim not clear by the next start "
            "| sim clears, record never |\n|---|---|---|---|---|---|---|---|---|")
    split = (("all", lambda x: True), ("sent", lambda x: x["sent"] > 0), ("no sent", lambda x: x["sent"] == 0))
    print(f"## Rounds 5-20 ({len({x['mid'] for x in rows})} records, {len(rows)} field-rounds)\n\n{head}")
    for a, b in BANDS:
        for lab, f in split:
            xs = [x for x in rows if a <= x["round"] <= b and f(x)]
            print(f"| {a}-{b} | {lab} | {line(xs)} |")

    def bot_share(x):
        de = [t for t in x["towers"] if t[0] not in NOT_DEFENCE]
        tot = sum(tower_value(gd, t[0], t[1], t[2]) for t in de)
        return sum(tower_value(gd, t[0], t[1], t[2]) for t in de if t[0] in BOT) / tot if tot else 0.0

    bot = [x for x in rows if bot_share(x) >= 0.5]
    print(f"\n## Fields whose defence value is at least half Apprentice and Chipper ({len(bot)} field-rounds)\n\n"
          f"{head}")
    for a, b in BANDS:
        print(f"| {a}-{b} | all | {line([x for x in bot if a <= x['round'] <= b])} |")
    grp = defaultdict(list)
    for x in bot:
        for t in x["towers"]:
            if t[0] in BOT:
                for k in {f"{BOT[t[0]]} {t[1]}/x", f"{BOT[t[0]]} x/{t[2]}"}:
                    if x not in grp[k]:
                        grp[k].append(x)
    print("\n| tier group (rounds 5-20) | n both | median sim-rec | p10 / p90 | within 10 | within 30 | sim not clear "
          "| sim clears, record never |\n|---|---|---|---|---|---|---|---|")
    for k, xs in sorted(grp.items()):
        if len(xs) >= 5:
            print(f"| {k} | {line(xs)} |")
    first = next(((a, b) for a, b in BANDS
                  if (lambda rc: rc and sum(x["sim"] is None for x in rc) / len(rc) > 0.15)(
                      [x for x in rows if a <= x["round"] <= b and x["rec"] is not None])), None)
    a, b = first if first is not None and "--first-band" in sys.argv else (BANDS[0][0], BANDS[-1][1])
    late = [x for x in rows if a <= x["round"] <= b and x["rec"] is not None and x["sim"] is None]
    print(f"\nfirst band over 15 % not cleared: {first}\n\n## Not cleared by the recorded next start, rounds {a}-{b} "
          f"({len(late)} cases; --first-band: only that band's)\n\nby what the simulated field still "
          "holds at the recorded next start: " + ", ".join(f"{k} {v}" for k, v in Counter(
              kind_left(x["held"]) for x in late).most_common()))
    print("\n| record | field | round | sent | towers | held at the recorded start (type x n; distance range; camo, "
          "regrow) | kind |\n|---|---|---|---|---|---|---|")
    for x in sorted(late, key=lambda x: -len(x["held"]))[:10]:
        h = x["held"]
        ds = [v[1] for v in h]
        tw = ", ".join(f"{t[0]} {t[1]}/{t[2]}" for t in x["towers"] if t[0] not in NOT_DEFENCE)
        print(f"| {x['mid']} | {x['slot']} | {x['round']} | {x['sent']} | {tw} | "
              + ", ".join(f"{k} x{v}" for k, v in Counter(v[0] for v in h).most_common())
              + (f"; {min(ds)}-{max(ds)} px; camo {sum(v[2] for v in h)}, regrow {sum(v[3] for v in h)}" if h else "")
              + ("; top-level: " + ", ".join(f"{k} x{v}" for k, v in Counter(v[0] for v in h if v[4]).most_common())
                 if h and len(h[0]) > 4 else "")
              + f" | {kind_left(h)} |")


def patch(var):
    """A temporary override for this run only: range=F, cool=F, speed=F (x factor on MonkeyApprentice weapons and
    their projectiles), pierce=N (+N NumPersists), radius=R (+R px on every projectile without a ``Radius``)."""
    k, v = var.split("=")
    if k == "radius":  # + R px on every Radius-less projectile, both engines
        from bloonsim.engine import projectiles as PJ
        from bloonsim.fast import static as ST

        for mod in (PJ, ST):
            f0 = mod._default_radius
            mod._default_radius = (lambda f: lambda *a, **kw: f(*a, **kw) + float(v))(f0)
        return
    from bloonsim.data.gamedata import GameData

    res, seen = GameData.resolved, set()

    def walk(tasks):
        for t in tasks:
            if t.type == "Projectile":
                if k == "pierce" and "NumPersists" in t.params:
                    t.params["NumPersists"] = t.params["NumPersists"] + int(v)
                mv = t.params.get("Movement")
                if k == "speed" and isinstance(mv, dict) and "Speed" in mv:
                    mv["Speed"] = mv["Speed"] * float(v)
            walk(t.children)

    def resolved(self, typ, *a, **kw):
        rt = res(self, typ, *a, **kw)
        if typ == "MonkeyApprentice" and id(rt) not in seen:
            seen.add(id(rt))
            for w in rt.weapons:
                if w is None:
                    continue
                if k == "range" and "TargetRange" in w.params:
                    w.params["TargetRange"] = w.params["TargetRange"] * float(v)
                if k == "cool" and "CooldownTime" in w.params:
                    w.params["CooldownTime"] = w.params["CooldownTime"] * float(v)
                walk(w.tasks)
        return rt
    GameData.resolved = resolved


def main(argv):
    import json

    if "--waves" in argv:
        waves(int(argv[argv.index("--waves") + 1]))
        return
    if "--table" in argv:
        table(argv[argv.index("--table") + 1:])
        return
    if "--all" in argv:
        from bloonsim.league import paths
        from bloonsim.players.pro import load_records

        part, n = (int(x) for x in argv[argv.index("--all") + 1].split("/"))
        out = Path(argv[argv.index("--out") + 1])
        only = None
        if "--only" in argv:
            only = {(m, int(s), int(r)) for m, s, r in
                    (x.split(":") for x in argv[argv.index("--only") + 1].split(","))}
        if "--var" in argv:
            patch(argv[argv.index("--var") + 1])
        import time

        lo, hi = (int(x) for x in (argv[argv.index("--rounds") + 1] if "--rounds" in argv else "1-4").split("-"))
        stop = time.time() + 60 * float(argv[argv.index("--minutes") + 1]) if "--minutes" in argv else None
        recs = load_records(str(paths.records_dir()))
        mids = [m for i, m in enumerate(sorted(recs)) if i % n == part]
        if only is not None:
            mids = [m for m in mids if any(m == o[0] for o in only)]
        with out.open("w") as f:
            for m in mids:
                if stop is not None and time.time() > stop:
                    print(f"time limit: stopped before {m}", flush=True)
                    break
                try:
                    rows = field_rounds(recs[m], lo, hi, only=only)
                except Exception as e:  # noqa: BLE001 - a record that does not replay is a line
                    print(f"{m}: {type(e).__name__}: {e}", flush=True)
                    continue
                for x in rows:
                    f.write(json.dumps(x) + "\n")
                print(f"{m}: {len(rows)} field-rounds", flush=True)
        return
    rounds, cash, mids = 6, [], []
    i = 0
    while i < len(argv):
        if argv[i] == "--rounds":
            rounds = int(argv[i + 1])
            i += 2
        elif argv[i] == "--cash":
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                cash.append(argv[i])
                i += 1
        else:
            mids.append(argv[i])
            i += 1
    for m in mids:
        probe(m, rounds, cash)


if __name__ == "__main__":
    main(sys.argv[1:])

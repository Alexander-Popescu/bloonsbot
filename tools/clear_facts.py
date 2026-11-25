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


def field_rounds(rec, rounds=4, only=None):
    """Every field-round 1..``rounds`` of ``rec`` (module docstring of ``--all``) as dicts."""
    from bloonsim.league import paths
    from bloonsim.league.validity import RecordGame
    from bloonsim.players.pro import record_round_starts
    from bloonsim.replay.parser import load_replay

    mid = rec["match_id"]
    off = int(rec.get("tick_offset") or 0)
    rst = record_round_starts(dict(rec))
    rp = paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay"
    if not rp.exists() or rounds + 1 not in rst:
        return []
    rc = rec_clears(load_replay(rp, with_actions=False), off, rst)
    want = [(s, r) for s in (0, 1) for r in range(1, rounds + 1)
            if (s, r) in rc and (only is None or (mid, s, r) in only)]
    if not want:
        return []
    g = RecordGame(rec, "base")
    r = g.r
    end = rst[max(x[1] for x in want) + 1]
    while int(r.tick) < end and g.advance(30, edits=True):
        pass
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
        if k not in starts:
            continue
        a, b = rst[k], rst[k + 1]
        # None: the simulated field had not cleared when the next round started (the record's start, imposed)
        sim = done[(s, k)] - starts[k] if (s, k) in done and done[(s, k)] < starts.get(k + 1, 1 << 40) else None
        sends = [x for x in rec.get("actions") or () if x.get("type") == "SendBloons" and int(x.get("p", -1)) == 1 - s
                 and a - 300 <= int(x["tick"]) - off < a + max(sim or 0, rc[(s, k)])]
        tl = [(int(t) - off, v) for t, v in (rec.get("lives") or {}).get(str(s)) or ()]
        out.append({"mid": mid, "map": rec.get("map"), "slot": s, "round": k, "rec": rc[(s, k)], "sim": sim,
                    "towers": board(rec, s, a + off + rc[(s, k)]), "sent": len(sends),
                    "lost_rec": lost(tl, a, b), "lost_sim": sum(n for t, n in leak[s] if a <= t < b)})
    return out


def table(files):
    import json
    import statistics as S
    from collections import defaultdict

    allrows = [json.loads(line) for f in files for line in Path(f).read_text().splitlines() if line.strip()]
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
        recs = load_records(str(paths.records_dir()))
        mids = [m for i, m in enumerate(sorted(recs)) if i % n == part]
        if only is not None:
            mids = [m for m in mids if any(m == o[0] for o in only)]
        with out.open("w") as f:
            for m in mids:
                try:
                    rows = field_rounds(recs[m], only=only)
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

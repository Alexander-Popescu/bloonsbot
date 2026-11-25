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


def main(argv):
    if "--waves" in argv:
        waves(int(argv[argv.index("--waves") + 1]))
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

"""Probe: a record replayed with both seats' recorded inputs on their recorded ticks (``validity.RecordGame`` "base")
and NO imposed round starts (``advance(edits=False)``): the engine's round starts against the record's, per round, with
each field's clear and the host's scheduling (sim: ``round_completed`` / ``round_scheduled`` events; record: the
``host_schedule`` messages, every ``HostStartingARound`` the host sent).

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/probe_round_clock.py DUEKAPK [DUEFPWG ...] [--rounds 6]
        [--impose] [--rtt N] [--sample R] [--watch SLOT,T0,T1] [--actions] [--dataset DIR]

Also printed: the guest field's own clear in the record (its ``OpponentRoundComplete`` stamp in the replay file),
each seat's refused / dropped inputs, the leak ticks against the record's lives. ``--impose``: the record's round
starts imposed (the base game as ``validity.RecordGame`` plays it); ``--rtt N``: ``paths.PRO_SEND_RTT_TICKS`` = N;
``--sample R``: every 30 ticks of round R the natural bloons per field; ``--watch``: every 10 ticks of [T0, T1] the
natural and sent bloons of SLOT with its towers' targets; ``--actions``: the record's actions to the last round.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def probe(mid_prefix: str, rounds: int) -> None:
    from bloonsim.league import paths
    from bloonsim.league.validity import RecordGame
    from bloonsim.players.pro import load_records, record_round_starts

    if "--rtt" in sys.argv:  # the send transit after tick_recv (league.paths.PRO_SEND_RTT_TICKS), for this probe only
        paths.PRO_SEND_RTT_TICKS = int(sys.argv[sys.argv.index("--rtt") + 1])
    if "--dataset" in sys.argv:  # the records dataset folder (paths.PRO_RECORDS_DATASET), for this probe only
        paths.PRO_RECORDS_DATASET = str(Path(sys.argv[sys.argv.index("--dataset") + 1]).resolve())
    ds = paths.records_dir()
    recs = load_records(str(ds))
    mid = next(m for m in sorted(recs) if m.startswith(mid_prefix))
    rec = recs[mid]
    off = int(rec.get("tick_offset") or 0)
    rst = record_round_starts(dict(rec))
    g = RecordGame(rec, "base")
    r = g.r
    starts: dict[int, int] = {}
    samp = int(sys.argv[sys.argv.index("--sample") + 1]) if "--sample" in sys.argv else None
    watch = (tuple(int(x) for x in sys.argv[sys.argv.index("--watch") + 1].split(","))
             if "--watch" in sys.argv else None)
    imp = "--impose" in sys.argv
    while int(r.round) <= rounds and g.advance(1, edits=imp and int(r.tick) % 60 == 0):
        starts.setdefault(int(r.round), int(r.tick))
        if watch is not None and watch[1] <= int(r.tick) <= watch[2] and int(r.tick) % 10 == 0:
            st = r.state
            sd = st.sides[watch[0]]
            b, n = sd.bloons, int(sd.bloons.n)
            nat = [(int(b.id[i]), int(b.type_idx[i]), round(float(b.distance[i])), round(float(b.x[i])),
                    round(float(b.y[i])), "ug" if b.underground[i] else "", int(b.route[i]),
                    sorted(b.statuses.get(int(b.id[i]), {}))) for i in range(n) if b.alive[i] and b.natural[i]]
            tw = [(t.type_name[:6], t.targeting, [(int(w.phase), w.target) for w in t.weapons if w is not None])
                  for _k, t in sorted(sd.towers.items())]
            sent = [(int(b.id[i]), int(b.type_idx[i]), round(float(b.distance[i])), round(float(b.x[i])),
                     round(float(b.y[i])), int(b.route[i])) for i in range(n) if b.alive[i] and b.sent[i]]
            print(f"   w t{int(r.tick)} nat {nat} towers {tw} sent {sorted(sent, key=lambda x: -x[2])[:6]}",
                  flush=True)
        if samp is not None and int(r.round) == samp and int(r.tick) % 30 == 0:
            st = r.state
            row = []
            for s in (0, 1):
                b, n = st.sides[s].bloons, int(st.sides[s].bloons.n)
                nat = [(st.gd_names[int(b.type_idx[i])] if hasattr(st, "gd_names") else int(b.type_idx[i]),
                        round(float(b.distance[i]))) for i in range(n) if b.alive[i] and b.natural[i]]
                fin = all(w.finished for w in st.sides[s].spawner.natural_waves)
                nsent = sum(1 for i in range(n) if b.alive[i] and b.sent[i])
                row.append(f"s{s} nat {st.sides[s].round.natural_alive} fin {fin} sent_alive {nsent} "
                           f"nat (type, dist) {sorted(nat, key=lambda x: x[1])[:4]}")
            print(f"   t{int(r.tick)}: " + " | ".join(row), flush=True)
    ms = r.state
    done: dict[int, dict[int, int]] = {}
    sched: dict[int, list[str]] = {}
    for e in ms.events.events:
        k = str(getattr(e.kind, "value", e.kind))
        if k == "round_started":
            starts[int(e.data["round"])] = int(e.tick)  # the tick the start ran in (the loop's r.tick is one later)
        elif k == "round_completed":
            done.setdefault(int(e.data["round"]), {})[int(e.side)] = int(e.tick)
        elif k == "round_scheduled":
            sched.setdefault(int(e.data["round"]), []).append(f"{int(e.tick)}:{e.data.get('reason')}"
                                                             f"+{round(float(e.data.get('delay') or 0) * 60)}")
    leaks: dict[int, list[str]] = {0: [], 1: []}
    for e in ms.events.events:
        if str(getattr(e.kind, "value", e.kind)) == "bloon_leaked" and not e.data.get("sent"):
            leaks[int(e.side)].append(f"{int(e.tick)}:{e.data.get('type')}")
    lost: dict[int, list[tuple[int, int]]] = {0: [], 1: []}
    for e in ms.events.events:
        if str(getattr(e.kind, "value", e.kind)) == "bloon_leaked":
            lost[int(e.side)].append((int(e.tick), int(e.data.get("rbe") or 0)))
    for s in (0, 1):
        tot, ln = 0, []
        for t, n in lost[s]:
            tot += n
            ln.append((t, 150 - tot))
        print(f"  slot {s} sim lives {ln[:40]} end lives {int(ms.players[s].lives)} cash {float(ms.players[s].cash):.0f}",
              flush=True)
    for s in (0, 1):
        st = g.players[s].stats()
        rec_lives = [(int(t) - off, n) for t, n in ((rec.get("lives") or {}).get(str(s)) or ())
                     if int(t) - off <= int(r.tick)]
        print(f"  slot {s}: refused {st.get('refused_by_kind')} dropped {st.get('dropped_by')} | sim natural leaks "
              f"{leaks[s][:40]} | rec lives {rec_lives[:30]}", flush=True)
    if "--actions" in sys.argv:
        end = rst.get(rounds + 1, 10 ** 9)
        for a in rec.get("actions") or ():
            if int(a["tick"]) - off < end:
                print("   act", {k: v for k, v in a.items() if k not in ("cash_before", "income_before")}, flush=True)
    rsched: dict[int, list[str]] = {}
    for row in rec.get("host_schedule") or ():
        rsched.setdefault(int(row[1]), []).append(f"{int(row[0]) - off}:c{int(row[2])}")
    gclear: dict[int, int] = {}
    try:  # the guest field's own clear: its OpponentRoundComplete (event 14) stamp in the replay file
        from bloonsim.replay import format as F
        from bloonsim.replay.parser import load_replay

        rep = load_replay(paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay",
                          with_actions=False)
        for m in rep.events(F.EventType.OpponentRoundComplete):
            if m.event is not None and m.event.ok and m.client == 1:
                gclear.setdefault(int(m.event.fields["round"]), int(m.tick) - off)
    except Exception as exc:  # noqa: BLE001 - a probe: say why there is no stamp
        print(f"  no replay stamps: {exc!r}", flush=True)
    print(f"{mid} map {rec.get('map')} tick_offset {off} host_slot {ms.config.unknowns.host_slot} "
          f"rec guest clears (event 14) {dict(sorted(gclear.items()))}", flush=True)
    for k in range(1, rounds + 1):
        s, t = starts.get(k), rst.get(k)
        ln_s = None if s is None or starts.get(k + 1) is None else starts[k + 1] - s
        ln_r = None if t is None or rst.get(k + 1) is None else rst[k + 1] - t
        print(f"  r{k}: sim start {s} rec start {t} diff {None if s is None or t is None else s - t} | "
              f"length sim {ln_s} rec {ln_r} | sim clears {done.get(k)} | sim sched(r{k + 1}) {sched.get(k + 1)} | "
              f"rec sched(r{k + 1}) {rsched.get(k + 1)}", flush=True)


def main(argv: list[str]) -> None:
    rounds = 6
    if "--rounds" in argv:
        i = argv.index("--rounds")
        rounds = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    for opt in ("--sample", "--watch", "--rtt", "--dataset"):
        if opt in argv:
            i = argv.index(opt)
            argv = argv[:i] + argv[i + 2:]
    for m in argv:
        if not m.startswith("--"):
            probe(m, rounds)


if __name__ == "__main__":
    main(sys.argv[1:])

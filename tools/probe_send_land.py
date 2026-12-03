"""Probe: the recorded sends of a record (rounds 1-R) that arrive in the receiver's EMPTY sent queue (only their landing
tick moves bloons: a send behind another starts on the head's last spawn), with the record's facts that bound that
tick, beside the simulator's base game (record round starts imposed) with sends landing at ``tick_recv`` + ``--rtt``.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/probe_send_land.py DUEKAPK [...] [--rounds 6] [--rtt N]
        [--cash T0,T1]

Per burst head: sender, bloonset, the sender's stamp, the sim's queue tick (= tick_recv + rtt), the chain length behind
it; per field: the sim's leaks (tick, type, rbe, S = sent) beside the record's event-9 lives steps; ``--cash``: the
receiver's GT cash samples in [T0, T1] beside the sim's cash at the same ticks.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
SHIFT: tuple[int, int, int] | None = None


def probe(mid_prefix: str, rounds: int, rtt: int, cash: tuple[int, int] | None, lag: int | None) -> None:
    from bloonsim.league import paths
    from bloonsim.league.validity import RecordGame
    from bloonsim.players.pro import load_records, record_round_starts

    if lag is None:
        paths.PRO_SEND_RTT_TICKS = rtt
    else:  # land = the sender's stamp + lag (tick_recv ignored)
        paths.PRO_SEND_RTT_TICKS, paths.PRO_SEND_LAG_TICKS = None, lag
    recs = load_records(str(paths.records_dir()))
    mid = next(m for m in sorted(recs) if m.startswith(mid_prefix))
    rec = recs[mid]
    off = int(rec.get("tick_offset") or 0)
    rst = record_round_starts(dict(rec))
    end = rst.get(rounds + 1, 10 ** 9)
    want = {}
    if cash is not None:
        for s in (0, 1):
            for row in (rec.get("series") or {}).get(str(s), []):
                t = int(row[0]) - off
                if cash[0] <= t <= cash[1]:
                    want.setdefault(t, []).append((s, row[1]))
    got = []
    g = RecordGame(rec, "base")
    if SHIFT is not None:  # --shift SLOT,TICK,N: that seat's recorded input of tick TICK is played N ticks later
        for it in g.players[SHIFT[0]]._todo:
            if int(it.tick) == SHIFT[1]:
                it.tick = int(it.tick) + SHIFT[2]
                print("  shifted", it.action, "to", it.tick)
    r = g.r
    while int(r.tick) < end and g.advance(1, edits=int(r.tick) % 60 == 0):
        for s, rc in want.get(int(r.tick), ()):
            got.append((int(r.tick), s, rc, round(float(r.state.players[s].cash), 1)))
    print(f"{mid} map {rec.get('map')} rtt {rtt} lag {lag} round starts {dict(sorted(rst.items()))}")
    ev = r.state.events.events
    done: dict[int, dict[int, int]] = {}
    for e in ev:
        if str(getattr(e.kind, "value", e.kind)) == "round_completed":
            done.setdefault(int(e.data["round"]), {})[int(e.side)] = int(e.tick)
    rs: dict[int, list[int]] = {}
    for row in rec.get("host_schedule") or ():
        rs.setdefault(int(row[1]), []).append(int(row[0]) - off)
    for k in range(1, rounds + 1):
        print(f"  r{k} sim clears {done.get(k)} rec host schedules r{k + 1} {rs.get(k + 1)}")
    heads, chain = [], {}
    started = {(int(e.side), int(e.tick)) for e in ev if str(getattr(e.kind, "value", e.kind)) == "send_started"
               and int(e.data["starts_tick"]) == int(e.tick)}
    for e in ev:
        if str(getattr(e.kind, "value", e.kind)) != "send_queued":
            continue
        key = (int(e.side), int(e.tick))
        if key in started:
            heads.append((int(e.side), int(e.data["posted_tick"]), int(e.tick), e.data["bloonset"]))
            chain[heads[-1]] = 0
        elif heads:
            last = max((h for h in heads if h[0] == int(e.side)), key=lambda h: h[2], default=None)
            if last is not None:
                chain[last] += 1
    for h in heads:
        print(f"  head field {h[0]} {h[3]} sender stamp {h[1]} queued {h[2]} (q - stamp {h[2] - h[1]}) "
              f"behind it {chain[h]}")
    for s in (0, 1):
        lk = [(int(e.tick), e.data.get("type"), int(e.data.get("rbe") or 0), "S" if e.data.get("sent") else "n")
              for e in ev if str(getattr(e.kind, "value", e.kind)) == "bloon_leaked" and int(e.side) == s]
        rl = [(int(t) - off, n) for t, n in ((rec.get("lives") or {}).get(str(s)) or ()) if int(t) - off < end]
        print(f"  field {s} sim leaks {lk[:30]}\n  field {s} rec lives {rl[:30]}")
    for row in got:
        print(f"   cash t{row[0]} slot {row[1]} rec {row[2]} sim {row[3]} sim-rec {round(row[3] - float(row[2]), 1)}")


def clocks(mid: str, client: int, t0: int, t1: int) -> None:
    """``--clocks MID CLIENT T0 T1``: client's GT messages (relay time, game tick, relay - game offset in ticks) and
    every other message of either client with its stamp, between ticks T0 and T1 of that client's clock."""
    from bloonsim.league import paths
    from bloonsim.replay import format as F
    from bloonsim.replay.parser import load_replay

    rep = load_replay(paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay",
                      with_actions=False)
    for m in rep.messages:
        if not t0 <= int(m.tick) <= t1:
            continue
        if m.kind == "net_tick" and m.net_tick is not None:
            if m.client == client:
                g = float(m.net_tick.game_time)
                print(f"  GT c{m.client} relay {m.time:.4f} game {g / F.DT:.2f} offset {(m.time - g) / F.DT:.2f} "
                      f"stamp {m.tick}")
        else:
            ev = getattr(getattr(m, "event", None), "type", None)
            print(f"  msg c{m.client} {m.kind} {ev} relay {m.time:.4f} stamp {m.tick}")


def stampdiff(old: str, new: str) -> None:
    """``--stampdiff OLD_DS NEW_DS``: per record, the actions' ``tick`` / ``tick_recv`` and the event-9 lives stamps that
    differ between two extractions; the count moved by more than 3 ticks and the ten largest."""
    from bloonsim.players.pro import load_records
    a, b = load_records(old), load_records(new)
    moved, n = [], 0
    for mid in sorted(set(a) & set(b)):
        ra, rb = a[mid], b[mid]
        for x, y in zip(ra.get("actions") or (), rb.get("actions") or ()):
            n += 1
            for k in ("tick", "tick_recv"):
                if x.get(k) is not None and y.get(k) is not None and int(x[k]) != int(y[k]):
                    moved.append((abs(int(y[k]) - int(x[k])), mid, f"{x.get('type')} p{x.get('p')} {k}", int(x[k]),
                                  int(y[k])))
        for s in ("0", "1"):
            for x, y in zip((ra.get("lives") or {}).get(s) or (), (rb.get("lives") or {}).get(s) or ()):
                n += 1
                if int(x[0]) != int(y[0]):
                    moved.append((abs(int(y[0]) - int(x[0])), mid, f"lives p{s} {y[1]}", int(x[0]), int(y[0])))
    big = sorted(moved, reverse=True)
    print(f"stamps compared {n}; moved {len(moved)}; moved by more than 3 ticks {sum(1 for m in moved if m[0] > 3)}")
    for m in big[:10]:
        print("  ", m)


def better(fa: str, fb: str) -> None:
    """``--better A.json B.json`` (two ``sim_late_probe --base`` files): per seat the summed |sim - rec| lives lost over
    rounds 1-6 in A and in B; counts of seats better / same / worse in B."""
    import json

    def e6(path: str) -> dict[str, int]:
        out = {}
        for g in json.loads(Path(path).read_text())["detail"]:
            for s in (0, 1):
                sim = {int(x[0]): x for x in g["rounds"][s]}
                out[f"{g['match_id']}/{s}"] = sum(abs(int(sim[int(x["r"])][2] or 0) - int(x["lost"] or 0))
                                                  for x in g["record"][str(s)]["rounds"]
                                                  if int(x["r"]) in sim and int(x["r"]) <= 6)
        return out
    a, b = e6(fa), e6(fb)
    keys = sorted(set(a) & set(b))
    bt = [k for k in keys if b[k] < a[k]]
    wr = [k for k in keys if b[k] > a[k]]
    print(f"seats {len(keys)}: better {len(bt)} same {len(keys) - len(bt) - len(wr)} worse {len(wr)}; "
          f"sum {sum(a[k] for k in keys)} -> {sum(b[k] for k in keys)}")
    print("  better:", " ".join(f"{k} {a[k]}->{b[k]}" for k in bt))
    print("  worse:", " ".join(f"{k} {a[k]}->{b[k]}" for k in wr))


def main(argv: list[str]) -> None:
    if "--better" in argv:
        i = argv.index("--better")
        better(argv[i + 1], argv[i + 2])
        return
    if "--stampdiff" in argv:
        i = argv.index("--stampdiff")
        stampdiff(argv[i + 1], argv[i + 2])
        return
    if "--clocks" in argv:
        i = argv.index("--clocks")
        clocks(argv[i + 1], int(argv[i + 2]), int(argv[i + 3]), int(argv[i + 4]))
        return
    rounds, rtt, cash, lag = 6, 0, None, None
    global SHIFT
    scan = None
    if "--dataset" in argv:  # the records dataset folder (paths.PRO_RECORDS_DATASET)
        from bloonsim.league import paths
        i = argv.index("--dataset")
        paths.PRO_RECORDS_DATASET = str(Path(argv[i + 1]).resolve())
        argv = argv[:i] + argv[i + 2:]
    if "--shift" in argv:
        i = argv.index("--shift")
        SHIFT = tuple(int(x) for x in argv[i + 1].split(","))
        argv = argv[:i] + argv[i + 2:]
    if "--scan" in argv:  # --scan A,B: every rtt (with --lag: every lag) from A to B
        i = argv.index("--scan")
        scan = tuple(int(x) for x in argv[i + 1].split(","))
        argv = argv[:i] + argv[i + 2:]
    for opt in ("--rounds", "--rtt", "--cash", "--lag"):
        if opt in argv:
            i = argv.index(opt)
            v = argv[i + 1]
            argv = argv[:i] + argv[i + 2:]
            if opt == "--rounds":
                rounds = int(v)
            elif opt == "--rtt":
                rtt = int(v)
            elif opt == "--lag":
                lag = int(v)
            else:
                cash = tuple(int(x) for x in v.split(","))
    for m in argv:
        for v in range(scan[0], scan[1] + 1) if scan else (None,):
            if SHIFT is not None and v is not None:  # --scan with --shift: every shift N from A to B
                SHIFT = (SHIFT[0], SHIFT[1], v)
                probe(m, rounds, rtt, cash, lag)
                continue
            probe(m, rounds, rtt if v is None or lag is not None else v, cash,
                  lag if v is None or lag is None else v)


if __name__ == "__main__":
    main(sys.argv[1:])

"""A record's lives timeline and round starts around a tick (round 5 item 1: the DUAATBU r3 life).

    tools/probe_record_lives.py <match_id> <slot> <tick> [<window ticks>] [<dataset dir>]

Prints the record's round starts (engine ticks), the lives events of the slot within the window (engine ticks =
trace tick minus ``tick_offset``), and the record's death / end facts.
"""

from __future__ import annotations

import sys


def main(argv: list[str]) -> int:
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records, record_round_starts

    mid, slot, tick = argv[0], int(argv[1]), int(argv[2])
    win = int(argv[3]) if len(argv) > 3 else 200
    ds = argv[4] if len(argv) > 4 else None
    rec = load_records(str(paths.records_dataset(ds, mid)))[mid]
    off = int(rec.get("tick_offset") or 0)
    print(f"{mid} slot {slot} tick_offset {off} dataset {paths.records_dataset(ds, mid)}")
    print("round starts:", {k: v for k, v in sorted(record_round_starts(rec).items()) if abs(v - tick) <= 3 * win})
    lv = [(int(t) - off, n) for t, n in ((rec.get("lives") or {}).get(str(slot)) or ())]
    print("lives events in window:", [x for x in lv if abs(x[0] - tick) <= win])
    prev = [x for x in lv if x[0] < tick - win]
    print("last lives before the window:", prev[-1] if prev else None)
    for k in ("lives_events", "life_events"):
        if rec.get(k):
            print(k, "present")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

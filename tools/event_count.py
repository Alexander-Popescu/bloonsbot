"""Replay events of given types in the pro records (``paths.records_dir()``, each record's ``.btdbreplay``): per
record with any, the count and the parsed fields of the first few; then the totals.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/event_count.py [--types 50] [--show 3]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records
    from bloonsim.replay import format as F
    from bloonsim.replay.parser import load_replay

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--types", nargs="*", type=int, default=[int(F.EventType.OpponentSentCardBloonWave)])
    ap.add_argument("--show", type=int, default=3)
    a = ap.parse_args(argv)
    types = [F.EventType(t) for t in a.types]
    recs = load_records(str(paths.records_dir()))
    total, with_any, missing = 0, 0, 0
    for mid in sorted(recs):
        f = paths.main_checkout() / "game_data" / "traces" / "replays" / f"{mid}.btdbreplay"
        if not f.is_file():
            missing += 1
            continue
        ms = list(load_replay(f, with_actions=False).events(*types))
        if ms:
            with_any += 1
            total += len(ms)
            shown = [f"{m.time:.1f}s c{m.client} {m.event.fields if m.event is not None else None}" for m in ms[:a.show]]
            print(f"{mid} {recs[mid].get('map')}: {len(ms)}; " + "; ".join(shown), flush=True)
    print(f"{len(recs)} records ({missing} without a replay file); {with_any} with events {[t.name for t in types]}; "
          f"{total} events")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

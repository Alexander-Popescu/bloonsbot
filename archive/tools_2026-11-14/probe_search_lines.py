"""Round 6 item 4: the search's lines (``game_data/league/ladder/<version>/search_lines.json``, SEARCH_V2 §16) as
options, offline. For each line of the file whose seat is in the pool: the seat's match is set up as a league game
sets it up (``league.game.match_config``), played with no input to the line's round, and the options the reader makes
on that state are printed (``options._search_line_options``, then ``options.generate`` with the stored sources on:
the rows that name ``stored:search_lines``); then the line's first step is applied and the reader runs again (the
start holds: the rest of the line is one option).

    python tools/probe_search_lines.py [--file PATH] [--key SUBSTRING]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import options as O
    from bloonsim.fast import Rollout
    from bloonsim.fast.rollout import StopWhen
    from bloonsim.league import game as G
    from bloonsim.league import pool as P
    from bloonsim.league.paths import main_checkout
    from bloonsim.match.actions import PlaceTower
    from bloonsim.match.match import new_state

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--file", default=str(main_checkout() / "game_data" / "league" / "ladder"
                                          / "enact-fix-f76536a-44136fa3" / "search_lines.json"))
    ap.add_argument("--key", default="")
    a = ap.parse_args(argv)
    O.SEARCH_LINES_FILES = (a.file,)
    doc = json.loads(Path(a.file).read_text(encoding="utf-8"))
    pool = P.load_pool()
    n_ok = 0
    for key, e in sorted((doc.get("lines") or {}).items()):
        if a.key and a.key not in key:
            continue
        try:
            fx = dict(P.fixture(pool, str(e["seat"])))
        except KeyError:
            print(f"{key}: seat {e['seat']} not in the pool (skipped)")
            continue
        seat = fx["seat_row"]
        gd = load_game_data(None, str(seat["mode"]), str(seat["ruleset"]))
        cfg, game = G.match_config(fx, gd)
        me = int(game["bot_slot"])
        ms = new_state(cfg, gd)
        r = Rollout(ms, gd, copy=False, require_native=False)
        rnd = int(e["round"])
        r.step(30000, stop=StopWhen(round_reached=rnd))
        st = r.state
        sd = st.sides[me]
        lo = tuple(cfg.loadouts[me].towers)
        cash = float(st.players[me].cash)
        print(f"\n{key}: our slot {me} side {sd.map_side} map {sd.map_name} round {int(st.round.current)} tick "
              f"{int(st.tick)} cash {cash:.0f} loadout {lo}; line steps {e.get('steps')}")
        notes: list[str] = []
        opts = O._search_line_options(st, me, gd, lo, cash, cash + 2000.0, notes)
        for o in opts:
            print(f"  option {o.key}: {o.label}; funding {o.funding} cost {o.cost:.0f} first {o.first} steps "
                  f"{len(o.steps)}")
        if notes:
            print(f"  notes: {notes}")
        gen = [o for o in O.generate(st, me, gd, lo, cash=cash, limit=cash + 2000.0, stored=True)
               if o.source == "stored:search_lines"]
        print(f"  generate(stored=True): {len(gen)} stored:search_lines rows")
        n_ok += int(bool(opts))
        first = (e.get("steps") or [None])[0]
        if first and first[0] == "place" and str(first[1]) in lo:
            sa = r.submit(me, PlaceTower(str(first[1]), float(first[5]), float(first[6])))
            r.step(30)
            ok = [x for x in r.state.action_results if int(x.seq) == int(sa.seq)]
            st2 = r.state
            print(f"  after its first step ({first[1]} at {first[5]},{first[6]}: accepted "
                  f"{bool(ok and ok[0].accepted)}):")
            for o in O._search_line_options(st2, me, gd, lo, float(st2.players[me].cash),
                                            float(st2.players[me].cash) + 2000.0, []):
                print(f"  option {o.key}: {o.label}; funding {o.funding} cost {o.cost:.0f} steps {len(o.steps)}")
    print(f"\nlines with options: {n_ok}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Time the defended fork of the plan search's rush test A on boards with a Bloonchipper against a grouped blue rush.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" archive/slow_fork/slow_fork.py [--budget 2975]
        [--send BlueGroup1] [--spot X Y] [--profile]

snowy_castle left, the line: a farm at (20,20) at r1+420, its 1/0 at r2+840, a second farm in round 3, a Bloonchipper
at r3+1380 at each of the search's Chipper spots (``--spot``: that one). On each board the fork of ``Game.test``: the
sends of ``--send`` the budget pays, the bot defending as live with the line as its plan
(``react.run``). A line a board: the forks and seconds, and the fork's end (lives lost, ticks, cash, towers, state
hash); ``--profile``: the 25 functions with most cumulative time. It imports ``steps_of`` and calls ``Game.apply``
and ``Game.test``, which ``tools/ladder_lib/search.py`` no longer has: it does not run against the current search.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def main() -> int:
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.maps_ai.placement import legal
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.sends import quote
    from bloonsim.match.snapshot import clone_state

    from ladder_lib.params import LadderParams
    from ladder_lib.search import HIM, ME, Game, steps_of

    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=float, default=2975.0)
    ap.add_argument("--send", default="BlueGroup1")
    ap.add_argument("--cash", type=float, default=0.0, help="our cash at the fork's start")
    ap.add_argument("--spot", type=float, nargs=2, default=None, help="the line's Chipper spot")
    ap.add_argument("--profile", action="store_true")
    a = ap.parse_args()
    g = Game("snowy_castle", "left", 1, LadderParams())
    line, base = (), g.root.clone()
    for st in ((1, 420, "place", "BananaFarm", 20.0, 20.0, None), (2, 840, "upgrade", "BananaFarm", 20.0, 20.0, 0),
               (3, 600, "place", "BananaFarm", None, None, None)):
        if st[4] is None:
            sd = base.state.sides[ME]
            st = st[:4] + next((float(x), float(y)) for x, y, _w in g.src.spot_table()["BananaFarm"]
                               if legal(sd, g.gd, "BananaFarm", x, y)) + (None,)
        ok = g.apply(base, st)
        print(f"step {st}: {'played' if ok else g.why}", flush=True)
        line += (st,) * ok
    for x, y in [a.spot] if a.spot else [(x, y) for x, y, _w in g.src.spot_table().get("Bloonchipper", ())]:
        st, c = (3, 1380, "place", "Bloonchipper", float(x), float(y), None), base.clone()
        if not g.apply(c, st):
            print(f"Chipper at {x},{y}: {g.why}", flush=True)
            continue
        ms = clone_state(c.state)
        ms.players[HIM].cash, ms.players[ME].cash = a.budget, a.cash
        n = int(a.budget // float(quote(ms, g.gd, HIM, a.send, False, False).cost))
        words, stream = f"{n}x {a.send}", [SendBloons(a.send) for _ in range(n)]
        kw = dict(stream=stream, by=HIM, ticks=R.RUSH_TICKS, towers=g.towers, steps=steps_of(line + (st,)))
        t0, n0 = time.perf_counter(), R.FORKS[0]
        if a.profile:
            import cProfile
            import pstats

            pr = cProfile.Profile()
            lost, _his, ticks, r, _at = pr.runcall(R.run, ms, ME, g.gd, **kw)
            pstats.Stats(pr).sort_stats("cumulative").print_stats(25)
        else:
            lost, _his, ticks, r, _at = R.run(ms, ME, g.gd, **kw)
        s = r.state
        towers = [f"{P.NAMES.get(t.type_name, t.type_name)} {tuple(t.upgrade_seq).count(0)}/{tuple(t.upgrade_seq).count(1)}"
                  f" at {float(t.x):.0f},{float(t.y):.0f}" for _i, t in sorted(s.sides[ME].towers.items())]
        print(f"Chipper at {x},{y}, tick {int(c.tick)}, {words}: {R.FORKS[0] - n0} forks, "
              f"{time.perf_counter() - t0:.1f} s; end: {lost} lives lost, {ticks} ticks, cash {float(r.cash(ME)):.2f}, "
              f"{towers}, hash {r.state_hash():016x}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

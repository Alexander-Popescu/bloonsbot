"""One think of ``react.defend`` on a saved ladder state: our lives and cash set, a stream of his sends at us issued
and stepped for a while first; prints the position, every row and the answer taken.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/react_probe.py <state.bin> <our slot>
        [--lives 60] [--cash 100] [--sends 10] [--what RedGroup1] [--ticks 120]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.fast.rollout import Rollout
    from bloonsim.fork.pool import loads
    from bloonsim.league.game import BOT_TOWERS
    from bloonsim.match.actions import SendBloons

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("state")
    ap.add_argument("me", type=int)
    ap.add_argument("--lives", type=int, default=None, help="our lives (default: as in the state)")
    ap.add_argument("--cash", type=float, default=None, help="our cash (default: as in the state)")
    ap.add_argument("--trace", action="store_true", help="per plan-step answer: our results in its fork, towers at its end")
    ap.add_argument("--sends", type=int, default=10)
    ap.add_argument("--what", default="RedGroup1")
    ap.add_argument("--ticks", type=int, default=120)
    a = ap.parse_args(argv)
    gd = load_game_data()
    me, him = a.me, 1 - a.me
    ms = loads(Path(a.state).read_bytes(), gd)
    ms.players[him].cash = float(ms.players[him].cash) + 100_000.0
    r, n0 = Rollout(ms, gd, copy=False, require_native=False), len(ms.action_results)
    for i in range(a.sends):  # one every 20 ticks: the queue takes them
        r.submit(him, SendBloons(a.what), int(r.tick) + 20 * i)
    r.step(a.ticks)
    st = r.state
    print("his sends refused:", sum(not x.accepted for x in st.action_results[n0:] if int(x.player) == him))
    if a.lives is not None:
        st.players[me].lives = a.lives
    if a.cash is not None:
        st.players[me].cash = a.cash
    sd = st.sides[me]
    steps = P.load(str(sd.map_name), str(sd.map_side))
    towers = lambda s: [f"{t.type_name} {tuple(t.upgrade_seq).count(0)}/{tuple(t.upgrade_seq).count(1)} at "  # noqa: E731
                        f"{float(t.x):.0f},{float(t.y):.0f}" for t in s.sides[me].towers.values()
                        if getattr(t, "kind", "tower") == "tower"]
    print(f"t{int(r.tick)} r{int(st.round.current or 0)} {sd.map_name} {sd.map_side}: lives {st.players[me].lives}, "
          f"cash {float(st.players[me].cash):.0f}, towers {towers(st)}, bloons on our track {int(sd.bloons.alive.sum())}")
    if a.trace:
        n1 = len(st.action_results)
        for x in [None] + [x for x in R.answers(st, me, gd, BOT_TOWERS, steps, set()) if x.group == 0]:
            acts = () if x is None else x.actions
            lost, _h, n, f, _at, _th = R.run(st, me, gd, ours=acts, steps=steps, sold=set())
            res = [(int(y.tick), type(y.action).__name__, str(getattr(y.reason, "value", y.reason)))
                   for y in f.state.action_results[n1:] if int(y.player) == me]
            print(f"  fork {'base' if x is None else x.label} {[repr(y) for y in acts]}: lost {lost} in {n} ticks; "
                  f"our results {res}; towers at its end {towers(f.state)}")
    rows: list = []
    ans = R.defend(st, me, gd, [t for t in BOT_TOWERS], steps, set(), rows)
    for x in rows:
        print("  " + R.row_words(x))
    print("taken:", None if ans is None else (ans.label, [repr(x) for x in ans.actions]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""``line_probe``'s plan ``--plan`` valued in this process with every think of its value games printed: the game (the
index of his schedule sent: 0, 1 the rounds before, then stream / rush / rush late), tick, lives, cash, every row of
``react.defend`` and the answer taken. ``--game`` prints that game's thinks only; ``--rows N``: only thinks with at
least N rows.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/think_probe.py --plan P2 --game 3
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def main() -> int:
    from bloonsim.decision_core import react as R
    from bloonsim.decision_core.plan import Plan, Step

    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="snowy_castle")
    ap.add_argument("--side", default="left")
    ap.add_argument("--plan", default="P2")
    ap.add_argument("--game", type=int, default=None)
    ap.add_argument("--rows", type=int, default=1)
    ap.add_argument("--split", type=int, nargs="*", default=[])
    a = ap.parse_args()
    g = S.Game(a.map, a.side, 1, LadderParams())
    g.setup()
    farm, app, at = "BananaFarm", "MonkeyApprentice", (170.0, 160.0)
    eco = (Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
           Step("upgrade", farm, (20.0, 20.0), 0, 2), Step("eco", what=g.eco_set, income=270.0))
    plan = {"P1": Plan(eco), "P2": Plan(eco, (Step("buy", app, at, round=2),)),
            "P3": Plan(eco, (Step("buy", app, at),)),
            "P4": Plan(eco, (Step("buy", app, at, round=2), Step("upgrade", app, at, 1, 1)))}[a.plan]
    cur = [-1]
    send, defend = S.Game.send, R.defend

    def send2(self, r, acts):
        cur[0] += 1
        print(f"== game {cur[0]} from t{int(r.tick)} lives {int(r.lives(S.ME))}: his schedule "
              f"{[(o, type(x).__name__ + ' ' + str(getattr(x, 'bloonset', getattr(x, 'power', '')))) for o, x in acts][:6]}"
              f"{' ...' if len(acts) > 6 else ''} ({len(acts)})", flush=True)
        return send(self, r, acts)

    def defend2(state, me, gd, *args, **kw):
        rows = args[3] if len(args) > 3 else kw["rows"]
        n = len(rows)
        ans = defend(state, me, gd, *args, **kw)
        new = rows[n:]
        if (a.game is None or cur[0] == a.game) and len(new) >= a.rows:
            pl = state.players[int(me)]
            if int(state.tick) in a.split:  # the base fork's loss to the round's end and in every 200 ticks
                from bloonsim.decision_core import plan as P
                from bloonsim.economy.ledger import round_ticks

                rnd, into = P.clock(state)
                left = round_ticks(gd, rnd) - into
                cuts = sorted({left, *range(200, R.HOLD_TICKS + 1, 200)})
                print(f"  split t{int(state.tick)} r{rnd} ({left} ticks left in it): " + ", ".join(
                    f"{c} ticks {R.run(state, me, gd, steps=args[1], sold=args[2], ticks=c, money=False)[0]}"
                    for c in cuts), flush=True)
            print(f"  t{int(state.tick)} lives {int(pl.lives)} cash {float(pl.cash):.0f}: "
                  + " | ".join(R.row_words(x) for x in new) + f" => {None if ans is None else ans.label}", flush=True)
        return ans

    S.Game.send, R.defend = send2, defend2
    v = g.value(plan)
    print(f"({a.plan}) {v[0]:.0f}; past the bar in r{v[2]}")
    for x in v[1]:
        print(f"    {x['name']} {x['rush']}: {x['lost']} lost, {x['past']} past, scored {x['scored']}, lives at round "
              f"ends {x['lives']}, round ticks {x['rounds']}, bought {x['bought']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The plan search's value (``ladder_lib.search``, :meth:`Game.value`) of four fixed plans on one map side, round 1
(the horizon: round 3's end): (P2) [farm at (20,20), farm 1/0, farm 2/0, eco to 270] [Apprentice at (170,160) by
round 2]; (os11) [farm at (20,20), farm 1/0, farm 2/0, farm at (120,153), eco to 260] [Apprentice at (182,148) by
round 3]; (os9) [farm at (120,153), farm at (220,300), farm at (20,20), farm 1/0, eco to 260] []; (P2e) os11's
economy with its Apprentice by round 2. Each printed with its three games.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/line_probe.py --map M --side S
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))


def main() -> int:
    from bloonsim.decision_core.plan import Plan, Step

    from ladder_lib import search as S
    from ladder_lib.params import LadderParams

    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="snowy_castle")
    ap.add_argument("--side", default="left")
    a = ap.parse_args()
    g = S.Game(a.map, a.side, 1, LadderParams())
    g.setup()
    farm, app, at = "BananaFarm", "MonkeyApprentice", (170.0, 160.0)
    eco = (Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
           Step("upgrade", farm, (20.0, 20.0), 0, 2), Step("eco", what=g.eco_set, income=270.0))
    win = (*eco[:3], Step("buy", farm, (120.13, 153.1)), Step("eco", what=g.eco_set, income=260.0))
    plans = {"P2": Plan(eco, (Step("buy", app, at, round=2),)),
             "os11": Plan(win, (Step("buy", app, (182.0, 148.0), round=3),)),
             "os9": Plan((Step("buy", farm, (120.13, 153.1)), Step("buy", farm, (220.0, 300.0)),
                          Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
                          Step("eco", what=g.eco_set, income=260.0))),
             "P2e": Plan(win, (Step("buy", app, (182.0, 148.0), round=2),))}
    with S.pool(g) as ex:
        for (name, p), v in zip(plans.items(), ex.map(S._value, plans.values())):
            print(f"({name}) {v[0]:.0f} {S.words(p)}; {v[2]} s, {v[3]} forks", flush=True)
            for x in v[1]:
                print(f"    {x['name']} {x['rush']}: {x['lost']} lost, scored {x['scored']}, "
                      f"eco {x['eco']}, {x['terms']}, round ticks {x['rounds']}, lives at round ends {x['lives']},his {x['his']}, bought {x['bought']}",
                      flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""The plan search's value (``ladder_lib.search``, :meth:`Game.value`) of fixed plans on one map side, round 1
(the horizon: round 3's end): (P2) [farm at (20,20), farm 1/0, farm 2/0, eco to 270] [Apprentice at (170,160) by
round 2]; (P2e) [farm at (20,20), farm 1/0, farm 2/0, farm at (120,153), eco to 260] [Apprentice at (182,148) by
round 2]; (os11) that with the Apprentice by round 3; (os12) [farm at (20,20), farm 1/0, farm 2/0, farm 3/0]
[Apprentice at (182,148) by round 3]; each of those also with its Apprentice at (161,171); (os9) [farm at
(120,153), farm at (220,300), farm at (20,20), farm 1/0, eco to 260] []. Each printed with its three games.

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
    t3 = (*eco[:3], Step("upgrade", farm, (20.0, 20.0), 0, 3))
    plans = {}
    for name, e, spot, rnd in (("P2", eco, at, 2), ("P2e", win, (182.0, 148.0), 2), ("os11", win, (182.0, 148.0), 3),
                               ("os12", t3, (182.0, 148.0), 3)):
        plans[name] = Plan(e, (Step("buy", app, spot, round=rnd),))
        plans[name + " at 161,171"] = Plan(e, (Step("buy", app, (161.1, 170.9), round=rnd),))
    plans["os9"] = Plan((Step("buy", farm, (120.13, 153.1)), Step("buy", farm, (220.0, 300.0)),
                         Step("buy", farm, (20.0, 20.0)), Step("upgrade", farm, (20.0, 20.0), 0, 1),
                         Step("eco", what=g.eco_set, income=260.0)))
    with S.pool(g) as ex:
        for (name, p), v in zip(plans.items(), ex.map(S._value, plans.values())):
            print(f"({name}) {v[0]:.0f} {S.words(p)}; {v[2]} s, {v[3]} forks", flush=True)
            for x in v[1]:
                print(f"    {x['name']} {x['rush']}: {x['lost']} lost, lives at round ends {x['lives']}, eco mean "
                      f"{x['eco']} (first {x['eco_first']}, last {x['eco_last']}), {x['terms']}, bought {x['bought']}",
                      flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

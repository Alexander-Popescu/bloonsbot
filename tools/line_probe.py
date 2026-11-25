"""The plan search's value (``ladder_lib.search``, :meth:`Game.value`) of five fixed plans on one map side, round 1:
(a) the empty plan; (b) economy [farm, farm 1/0], defence [Apprentice at (170,160) by round 1, Apprentice 0/1,
Apprentice 1/1]; (c) the same with the Apprentice without a round; (d) economy [farm, farm 1/0, second farm],
defence as (c); (e) economy [eco to +40 income], defence as (c). Each printed with its three games.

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
    farm = S.children(g, S.EMPTY, None)[0].economy[0]
    f10 = Step("upgrade", farm.tower, farm.spot, 0, 1)
    app, at = "MonkeyApprentice", (170.0, 160.0)
    ups = (Step("upgrade", app, at, 1, 1), Step("upgrade", app, at, 0, 1))
    dfc = (Step("buy", app, at), *ups)
    farm2 = S.children(g, Plan((farm, f10), dfc), None)[0].economy[2]
    plans = {"a": S.EMPTY, "b": Plan((farm, f10), (Step("buy", app, at, round=1), *ups)),
             "c": Plan((farm, f10), dfc), "d": Plan((farm, f10, farm2), dfc),
             "e": Plan((Step("eco", what=g.eco_set[0], income=g.income0 + 40),), dfc)}
    with S.pool(g) as ex:
        for (name, p), v in zip(plans.items(), ex.map(S._value, plans.values())):
            print(f"({name}) {v[0]:.0f} {S.words(p)}; past the bar in r{v[2]}; {v[3]} s, {v[4]} forks", flush=True)
            for x in v[1]:
                print(f"    {x['name']} {x['rush']}: {x['lost']} lost, {x['past']} past, scored {x['scored']}, "
                      f"eco {x['eco']}, {x['terms']}, round ticks {x['rounds']}, lives at round ends {x['lives']},his {x['his']}, bought {x['bought']}",
                      flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
